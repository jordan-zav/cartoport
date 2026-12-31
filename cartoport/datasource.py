"""Build local data paths from ArcGIS workspace and dataset metadata."""

import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from .models import DataSourceInfo, FeatureLayer, Layer

RASTER_SUFFIXES = frozenset(
    {
        ".tif",
        ".tiff",
        ".img",
        ".jp2",
        ".asc",
        ".bil",
        ".vrt",
        ".png",
        ".jpg",
        ".jpeg",
        ".dem",
        ".grd",
        ".nc",
        ".sid",
        ".ecw",
        ".adf",
    }
)


VECTOR_SUFFIXES = frozenset({".shp", ".gpkg", ".geojson", ".json"})


def local_source(layer: Layer) -> tuple[str, str]:
    """Return the local file or geodatabase path and its optional table name."""
    source = layer.datasource or DataSourceInfo()
    workspace = source.workspace or source.connection_string
    if match := re.search(
        r"(?:^|;)\s*(?:database|workspace)\s*=\s*([^;]+)", workspace, re.IGNORECASE
    ):
        workspace = match[1]
    elif "=" in workspace:
        return "", ""
    workspace = workspace.replace("\\", "/").rstrip("/")
    dataset = source.dataset.replace("\\", "/")
    if (
        not dataset
        or PurePosixPath(workspace).suffix.lower() in RASTER_SUFFIXES | VECTOR_SUFFIXES
    ):
        return workspace, ""
    if PureWindowsPath(dataset).drive or dataset.startswith("/"):
        path = dataset
    else:
        if (
            isinstance(layer, FeatureLayer)
            and not PurePosixPath(dataset).suffix
            and "shapefile" in source.type.lower()
        ):
            dataset += ".shp"
        path = f"{workspace}/{dataset}" if workspace else dataset
    parts = PurePosixPath(path).parts
    for index, part in enumerate(parts):
        if part.lower().endswith(".gdb"):
            database = PurePosixPath(*parts[: index + 1]).as_posix()
            return database, parts[-1] if index + 1 < len(parts) else ""
    return path, ""


def absolute_source(path: str, base_dir: Path | str | None) -> str:
    """Resolve a relative local source against the input document directory."""
    if (
        path
        and base_dir is not None
        and not (PureWindowsPath(path).drive or path.startswith("/"))
    ):
        return (Path(base_dir) / path).resolve().as_posix()
    return path
