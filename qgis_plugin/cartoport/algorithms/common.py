"""Shared helpers for CartoPort Processing algorithms."""

from __future__ import annotations

import json
from pathlib import Path

from qgis.core import QgsProcessingException, QgsProcessingParameterFile

from ..cartoport import (
    GroupLayer,
    LyrError,
    to_geostyler,
    to_geostyler_layers,
    to_json,
    to_qgs,
    to_qml,
    to_qml_layers,
    to_sld,
)
from ..cartoport.cli import _read_document
from ..cartoport.exporters.qgs import _write_qgz_xml

PROJECT_FORMATS = ("qgs", "qgz")
FORMAT_OPTIONS = ("qml", "geostyler", "sld", "json", *PROJECT_FORMATS)
FORMAT_LABELS = (
    "QGIS Named Style (.qml)",
    "GeoStyler JSON (.geostyler.json)",
    "OGC SLD (.sld)",
    "Normalized JSON (.json)",
    "QGIS Project (.qgs)",
    "Compressed QGIS Project (.qgz)",
)
SLD_VERSIONS = ("1.0.0", "1.1.0")
FILE_BEHAVIOR = getattr(
    QgsProcessingParameterFile, "Behavior", QgsProcessingParameterFile
)


def is_grouped(document) -> bool:
    """Return True if document contains multiple root layers or a GroupLayer."""
    return len(document.layers) != 1 or isinstance(document.layer, GroupLayer)


def dump_json(value) -> str:
    """Serialize a Python structure to formatted UTF-8 JSON."""
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def load_style_document(
    path: Path, *, lenient: bool = False, extract_dir: Path | None = None
):
    """Read a supported style document, wrapping errors as QgsProcessingException."""
    if not path.is_file():
        raise QgsProcessingException(f"Style file not found: {path}")
    try:
        return _read_document(path, strict=not lenient, extract_dir=extract_dir)
    except (LyrError, OSError) as exc:
        raise QgsProcessingException(
            f"Failed to read style '{path.name}': {exc}"
        ) from exc


def export_document(
    document,
    format_name: str,
    sld_version: str = "1.0.0",
    *,
    source: Path | None = None,
) -> str:
    """Export a LayerDocument to the requested text format."""
    if format_name in PROJECT_FORMATS:
        return to_qgs(
            document,
            base_dir=source.resolve().parent if source else None,
            title=source.stem if source else "",
        )
    if format_name == "json":
        return to_json(document)
    if format_name == "qml":
        return (
            dump_json(to_qml_layers(document))
            if is_grouped(document)
            else to_qml(document)
        )
    if format_name == "geostyler":
        return (
            dump_json(to_geostyler_layers(document))
            if is_grouped(document)
            else to_geostyler(document)
        )
    if format_name == "sld":
        return to_sld(document, version=sld_version)
    raise QgsProcessingException(f"Unsupported output format: {format_name}")


def write_text(destination: Path, content: str, *, overwrite: bool = True) -> None:
    """Write UTF-8 text to destination, creating parent directories."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open(
        "w" if overwrite else "x", encoding="utf-8", newline="\n"
    ) as handle:
        handle.write(content)


def write_output(destination, content, format_name, *, overwrite=True):
    if format_name == "qgz":
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_qgz_xml(destination, content, overwrite=overwrite)
    else:
        write_text(destination, content, overwrite=overwrite)


def resolve_child_qml(document, child_layer: str = "") -> tuple[str, str]:
    """Select a single QML style from a LayerDocument, supporting GroupLayer paths."""
    styles = to_qml_layers(document)
    if not styles:
        raise QgsProcessingException("No renderable layers found in style document")

    if not child_layer:
        if len(styles) == 1:
            name, qml = next(iter(styles.items()))
            return name, qml
        available = ", ".join(styles.keys())
        raise QgsProcessingException(
            f"Style contains {len(styles)} layers; specify CHILD_LAYER. Available: {available}"
        )

    if child_layer in styles:
        return child_layer, styles[child_layer]

    matches = [
        (name, qml)
        for name, qml in styles.items()
        if name.endswith(f"/{child_layer}") or name.rsplit("/", 1)[-1] == child_layer
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(name for name, _ in matches)
        raise QgsProcessingException(
            f"Ambiguous CHILD_LAYER '{child_layer}'; matches: {names}"
        )
    available = ", ".join(styles.keys())
    raise QgsProcessingException(
        f"CHILD_LAYER '{child_layer}' not found. Available: {available}"
    )
