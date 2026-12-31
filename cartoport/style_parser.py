"""Read ArcMap symbol libraries stored in Microsoft Jet 4 databases."""

from dataclasses import replace
from pathlib import Path

from . import models as m
from .exceptions import LyrError, LyrFormatError
from .lyr_parser import COLOR, LINE, MARKER, _decode_style_object
from .mdb import MdbReader

_TABLES = {
    "Fill Symbols": (
        "symbol",
        "fill",
        ("fill", "multifill", "line_fill", "marker_fill", "gradient_fill"),
    ),
    "Line Symbols": ("symbol", "line", LINE),
    "Marker Symbols": ("symbol", "marker", MARKER),
    "Color Ramps": ("color_ramp", "", ("algorithmic", "multipart")),
    "Colors": ("color", "", COLOR),
    "Text Symbols": ("text_symbol", "", ("text_options",)),
}


def parse_style(source: Path | str | bytes, *, strict: bool = True) -> m.StyleLibrary:
    """Read an ArcMap style path or bytes, preserving names, categories and tags.

    Layout tables are reported as skipped. Lenient mode also reports unsupported
    or malformed object streams and continues with the remaining items.
    """
    database = MdbReader(source)
    name = "style" if isinstance(source, bytes) else Path(source).stem
    items, warnings, skipped = [], [], []
    for table in database.table_names():
        if table.startswith("MSys") or table == "Classes":
            continue
        spec = _TABLES.get(table)
        if spec is None:
            skipped.append(table)
            warnings.append(f"{table}: skipped unsupported style table")
            continue
        item_type, geometry, expected = spec
        for row in database.read_table(table):
            item_name = row.get("Name") or ""
            key = str(row.get("ID", ""))
            context = f"{table}[{key}] {item_name}"
            blob = row.get("Object")
            try:
                if any(
                    row.get(field) is not None and not isinstance(row[field], str)
                    for field in ("Name", "Category", "Tags")
                ):
                    raise LyrFormatError("Invalid style item metadata")
                if not isinstance(blob, bytes) or not blob:
                    raise LyrFormatError("Missing style object")
                value = _decode_style_object(blob, *expected)
                if geometry:
                    value = m.Symbol(geometry, (value,))
                if isinstance(value, m.ColorRamp):
                    value = replace(value, name=item_name)
                tags = tuple(
                    tag
                    for part in (row.get("Tags") or "").split(";")
                    if (tag := part.strip())
                )
                items.append(
                    m.StyleItem(
                        item_name,
                        row.get("Category") or "",
                        tags,
                        key,
                        table,
                        item_type,
                        value,
                    )
                )
            except LyrError as exc:
                if strict:
                    raise type(exc)(
                        str(exc),
                        stream_name="STYLE",
                        feature=context,
                        offset=exc.offset,
                        clsid=exc.clsid,
                        version=exc.version,
                    ) from exc
                skipped.append(item_name or context)
                warnings.append(f"{context}: {exc}")
    return m.StyleLibrary(name, tuple(items), {}, tuple(warnings), tuple(skipped))
