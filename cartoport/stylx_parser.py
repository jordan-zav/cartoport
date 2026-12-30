"""Read ArcGIS Pro SQLite style libraries without resolving external resources."""

import json
import random
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from . import models as m
from .exceptions import LyrError, LyrFormatError
from .lyrx_parser import COLOR_MODELS, GEOMETRIES, CimReader, _number

_LAYOUT_TYPES = frozenset(
    {
        "CIMMeasuredGrid",
        "CIMMarkerNorthArrow",
        "CIMScaleLine",
        "CIMGraticule",
        "CIMStandardLabelPlacementProperties",
        "CIMMaplexLabelPlacementProperties",
    }
)
_RAMP_TYPES = frozenset(
    {
        "CIMLinearContinuousColorRamp",
        "CIMAlgorithmicColorRamp",
        "CIMMultipartColorRamp",
        "CIMRandomHSVColorRamp",
        "CIMFixedColorRamp",
    }
)


class _StyleReader(CimReader):
    def ramp(self, node):
        kind = node["type"]
        if kind == "CIMFixedColorRamp":
            colors = tuple(self.color(color) for color in node["colors"])
        elif kind == "CIMRandomHSVColorRamp":
            # Sample the configured ranges reproducibly for a portable palette.
            ranges = []
            for channel, limit in (("H", 360), ("S", 100), ("V", 100), ("Alpha", 100)):
                low = _number(
                    node.get(f"min{channel}", 100 if channel == "Alpha" else 0)
                )
                high = _number(node.get(f"max{channel}", limit))
                if not 0 <= low <= high <= limit:
                    raise self.error(f"Invalid random ramp range for {channel}", kind)
                ranges.append((low, high))
            rng = random.Random(0)
            colors = []
            for _ in range(16):
                h, s, v, alpha = (rng.uniform(*bounds) for bounds in ranges)
                colors.append(m.Color("HSV", (h, s, v), alpha / 100))
        else:
            return super().ramp(node)
        if not colors:
            raise self.error("Empty fixed ramp", kind)
        stops = tuple(
            m.ColorStop(i / len(colors), color) for i, color in enumerate(colors)
        )
        return m.PaletteColorRamp((*stops, m.ColorStop(1, colors[-1])))

    def value(self, node, kind):
        if kind in COLOR_MODELS:
            return "color", self.color(node)
        if kind in _RAMP_TYPES:
            return "color_ramp", self.ramp(node)
        if kind in GEOMETRIES:
            return "symbol", self.symbol(node)
        if kind == "CIMTextSymbol":
            glyph = node.get("symbol")
            layers = self.symbol(glyph).layers if glyph else ()
            halo = node.get("haloSymbol")
            return "text_symbol", m.TextSymbol(
                "text",
                layers,
                node.get("fontFamilyName", ""),
                node.get("fontStyleName", ""),
                _number(node.get("height", 10)),
                self.symbol(halo).layers if halo else (),
                _number(node.get("haloSize", 0)),
            )
        return "unsupported", self.unknown_role(kind, "style item")


def _read_style(path, name, strict):
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            classes = dict(db.execute("SELECT ID, NAME FROM CLASSES"))
            metadata = dict(db.execute("SELECT key, value FROM meta"))
            metadata["binary_count"] = db.execute(
                "SELECT COUNT(*) FROM BINARIES"
            ).fetchone()[0]
            rows = db.execute(
                "SELECT ID, CLASS, NAME, CATEGORY, TAGS, KEY, CONTENT FROM ITEMS ORDER BY ID"
            )
            reader = _StyleReader(strict, metadata.get("cim_version"))
            items = []
            skipped = []
            for row_id, class_id, item_name, category, tags, key, content in rows:
                item_name = item_name or ""
                context = f"ITEMS[{row_id}] {item_name}"
                try:
                    if isinstance(content, bytes):
                        content = content.decode("utf-8-sig")
                    node = json.loads(
                        content.rstrip("\x00").removeprefix("\ufeff"),
                        parse_constant=_number,
                        parse_float=_number,
                    )
                    kind = node["type"]
                    if not isinstance(kind, str) or not kind:
                        raise ValueError("Invalid CIM item type")
                    if kind in _LAYOUT_TYPES:
                        skipped.append(item_name)
                        reader.warnings.append(f"{context}: skipped {kind}")
                        continue
                    reader.check_types(node)
                    item_type, value = reader.value(node, kind)
                    if value is None:
                        skipped.append(item_name)
                        continue
                    if isinstance(value, m.ColorRamp):
                        value = replace(value, name=item_name)
                    items.append(
                        m.StyleItem(
                            item_name,
                            category or "",
                            tuple(
                                tag
                                for part in (tags or "").split(";")
                                if (tag := part.strip())
                            ),
                            key or "",
                            classes.get(class_id, ""),
                            item_type,
                            value,
                        )
                    )
                except LyrError as exc:
                    if strict:
                        raise type(exc)(
                            str(exc), stream_name="STYLX", feature=context
                        ) from exc
                    skipped.append(item_name)
                    reader.warnings.append(f"{context}: {exc}")
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    IndexError,
                    RecursionError,
                    OverflowError,
                ) as exc:
                    if strict:
                        raise LyrFormatError(
                            f"Malformed style item: {exc}",
                            stream_name="STYLX",
                            feature=context,
                        ) from exc
                    skipped.append(item_name)
                    reader.warnings.append(f"{context}: malformed style item: {exc}")
            return m.StyleLibrary(
                name, tuple(items), metadata, tuple(reader.warnings), tuple(skipped)
            )
    except sqlite3.Error as exc:
        raise LyrFormatError(
            f"Invalid STYLX database: {exc}", stream_name="STYLX"
        ) from exc


def parse_stylx(source: Path | str | bytes, *, strict: bool = True) -> m.StyleLibrary:
    """Read a SQLite style file or its bytes, preserving item metadata.

    Layout and label-placement items are reported as skipped in either mode.
    Lenient mode also reports malformed or unsupported items and continues.
    """
    if isinstance(source, bytes):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "style.stylx"
            path.write_bytes(source)
            return _read_style(path, path.stem, strict)
    path = Path(source)
    return _read_style(path, path.stem, strict)
