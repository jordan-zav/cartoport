"""ArcGIS Pro map documents and ZIP project containers with embedded CIM JSON."""

import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from . import models as m
from .exceptions import LyrError, LyrFormatError, UnsupportedLyrFeatureError
from .lyrx_parser import CimReader, _number

_MAX_ENTRY_BYTES = 32 * 1024**2
_MAX_TOTAL_BYTES = 256 * 1024**2
_MAX_MEMBERS = 10_000


def _json_map(data):
    return json.loads(
        data.decode("utf-8-sig"), parse_constant=_number, parse_float=_number
    )


def _read_map(root, strict):
    reader = CimReader(strict, None)
    try:
        kind = root.get("type")
        if kind not in ("CIMMapDocument", "CIMMap"):
            raise reader.error(
                "Expected CIMMapDocument or CIMMap", "type", unsupported=True
            )
        definition = root.get("mapDefinition", root)
        reader.version = root.get("version", "3.0.0" if kind == "CIMMap" else None)
        layer_document = {
            "type": "CIMLayerDocument",
            "layerDefinitions": root.get("layerDefinitions", []),
            "layers": definition.get("layers", root.get("layers", [])),
            "build": root.get("build"),
        }
        for key in ("layerDefinitions", "layers"):
            if not isinstance(layer_document[key], list):
                raise TypeError(f"{key} must be an array")
        document = reader.document(layer_document)
        return replace(document, source_format="mapx"), definition
    except LyrError:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        OverflowError,
        StopIteration,
        RecursionError,
    ) as exc:
        raise reader.error(f"Malformed map document: {exc}", "CIM map") from exc


def parse_mapx(source: Path | str | bytes, *, strict: bool = True) -> m.LayerDocument:
    """Read a CIM map's layers in map order, without opening its data sources."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        root = _json_map(data)
    except (ValueError, RecursionError) as exc:
        raise LyrFormatError("Invalid CIM map JSON", stream_name="MAPX") from exc
    return _read_map(root, strict)[0]


def _map_members(archive):
    members = archive.infolist()
    if len(members) > _MAX_MEMBERS:
        raise LyrFormatError("Too many ZIP entries", stream_name="APRX")
    seen = set()
    total = 0
    for member in members:
        name = member.orig_filename
        path = PurePosixPath(name.replace("\\", "/"))
        if (
            "\x00" in name
            or path.is_absolute()
            or PureWindowsPath(name).drive
            or ".." in path.parts
        ):
            raise LyrFormatError(
                "Unsafe ZIP entry path", stream_name="APRX", feature=name
            )
        if member.is_dir() or path.suffix.lower() not in (".json", ".mapx"):
            continue
        total += member.file_size
        if member.file_size > _MAX_ENTRY_BYTES or total > _MAX_TOTAL_BYTES:
            raise LyrFormatError(
                "Embedded map data exceeds ZIP size limit",
                stream_name="APRX",
                feature=name,
            )
        if path in seen:
            raise LyrFormatError(
                "Duplicate ZIP member", stream_name="APRX", feature=name
            )
        seen.add(path)
        yield member, path


def parse_aprx(source: Path | str | bytes, *, strict: bool = True) -> m.LayerDocument:
    """Read a ZIP project with embedded .mapx or CIM map JSON members.

    Each embedded map is returned as a group. The archive is read in place and
    no member is extracted. Lenient mode may skip invalid map documents.
    """
    container = BytesIO(source) if isinstance(source, bytes) else Path(source)
    groups = []
    warnings = []
    version = build = None
    try:
        with ZipFile(container) as archive:
            # Validate paths and declared sizes before reading any map data.
            for member, path in tuple(_map_members(archive)):
                with archive.open(member) as stream:
                    data = stream.read(_MAX_ENTRY_BYTES + 1)
                if len(data) > _MAX_ENTRY_BYTES:
                    raise LyrFormatError(
                        "Embedded map exceeds ZIP size limit",
                        stream_name="APRX",
                        feature=path.as_posix(),
                    )
                try:
                    root = _json_map(data)
                except (ValueError, RecursionError) as exc:
                    if path.suffix.lower() == ".mapx":
                        if strict:
                            raise LyrFormatError(
                                "Invalid embedded map JSON",
                                stream_name="APRX",
                                feature=path.as_posix(),
                            ) from exc
                        warnings.append(f"{path}: invalid embedded map JSON")
                    continue
                if path.suffix.lower() == ".json" and (
                    not isinstance(root, dict)
                    or root.get("type") not in ("CIMMapDocument", "CIMMap")
                ):
                    continue
                try:
                    document, definition = _read_map(root, strict)
                except LyrError as exc:
                    if strict:
                        raise type(exc)(
                            str(exc), stream_name="APRX", feature=path.as_posix()
                        ) from exc
                    warnings.append(f"{path}: {exc}")
                    continue
                if not groups:
                    version, build = document.version, document.build
                groups.append(
                    m.GroupLayer(
                        definition.get("name") or root.get("name") or path.stem,
                        uri=definition.get("uRI", ""),
                        layers=document.layers,
                    )
                )
                warnings.extend(f"{path}: {warning}" for warning in document.warnings)
    except (BadZipFile, EOFError, RuntimeError, NotImplementedError, ZlibError) as exc:
        raise LyrFormatError(f"Invalid ZIP project: {exc}", stream_name="APRX") from exc
    if not groups:
        details = f": {'; '.join(warnings)}" if warnings else ""
        raise UnsupportedLyrFeatureError(
            f"No readable CIM map JSON in project{details}", stream_name="APRX"
        )
    return m.LayerDocument(tuple(groups), "aprx", version, build, tuple(warnings))
