"""Read ArcGIS packages with validated, regular-file-only extraction."""

from __future__ import annotations

import shutil
import stat
import subprocess
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import BadZipFile, ZipFile, is_zipfile
from zlib import error as ZlibError

from . import models as m
from .datasource import RASTER_SUFFIXES, VECTOR_SUFFIXES, local_source
from .exceptions import LyrFormatError, UnsupportedLyrFeatureError
from .parser import read_layer

PACKAGE_SUFFIXES = frozenset({".lpk", ".mpk", ".lpkx", ".mpkx", ".ppkx"})
_DOCUMENTS = (".aprx", ".mapx", ".mxd", ".lyrx", ".lyr")
_SEVEN_ZIP = bytes.fromhex("377abcaf271c")


@dataclass(frozen=True)
class _Entry:
    name: str
    directory: bool
    size: int
    link: bool = False


def _error(message: str, feature: str | None = None) -> LyrFormatError:
    return LyrFormatError(message, stream_name="package", feature=feature)


def _members(entries):
    paths = {}
    spellings = {}
    for entry in entries:
        name = entry.name.replace("\\", "/").removesuffix("/")
        parts = name.split("/")
        if entry.link or any(
            part in {"", ".", ".."}
            or part.endswith((" ", "."))
            or PureWindowsPath(part).is_reserved()
            or any(ord(ch) < 32 or ch in '<>:"|?*' for ch in part)
            for part in parts
        ):
            raise _error("Unsafe archive entry", entry.name)
        path = PurePosixPath(*parts)
        for current in (path, *tuple(path.parents)[:-1]):
            key = current.as_posix().casefold()
            if spellings.setdefault(key, current) != current:
                raise _error("Conflicting archive entry spelling", entry.name)
        if path in paths:
            raise _error("Duplicate archive entry", entry.name)
        paths[path] = entry
    for path, entry in paths.items():
        if any(
            parent in paths and not paths[parent].directory for parent in path.parents
        ):
            raise _error("Archive entry has a file as its parent", entry.name)
    return paths


def _seven_zip_entries(executable, source):
    result = subprocess.run(
        [executable, "l", "-ba", "-slt", "-sccUTF-8", "--", str(source)],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise _error("Cannot list 7-Zip package")
    listing = result.stdout.decode("utf-8").replace("\r\n", "\n").strip("\n")
    for record in listing.split("\n\n") if listing else ():
        fields = {}
        for line in record.splitlines():
            key, separator, value = line.partition(" = ")
            if not separator or key in fields:
                raise _error("Invalid 7-Zip entry metadata")
            fields[key] = value
        name = fields.get("Path")
        size = fields.get("Size")
        if not name or not size or not size.isascii() or not size.isdecimal():
            raise _error("Invalid 7-Zip entry metadata")
        attributes = fields.get("Attributes", "").split()
        directory = fields.get("Folder") == "+" or bool(
            attributes and attributes[0].startswith("D")
        )
        link = bool(
            {"Symbolic Link", "Hard Link", "Alternate Stream"} & fields.keys()
            or any(value.startswith("lrwx") for value in attributes)
            or any("L" in value for value in attributes if value.isupper())
        )
        yield _Entry(name, directory, int(size), link)


def _directory_status(path):
    """Check that an existing extraction directory is a real directory."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise _error("Unsafe extraction directory", str(path))
    return True


def _publish(staged, root):
    if not _directory_status(root):
        staged.rename(root)
        return

    with ExitStack() as rollback:

        def merge(source, destination):
            if source.is_dir():
                if not _directory_status(destination):
                    destination.mkdir()
                    rollback.callback(destination.rmdir)
                for child in source.iterdir():
                    merge(child, destination / child.name)
            else:
                with source.open("rb") as src, destination.open("xb") as dst:
                    rollback.callback(destination.unlink)
                    shutil.copyfileobj(src, dst)

        merge(staged, root)
        rollback.pop_all()


def _version_rank(path: PurePosixPath) -> int:
    head = path.parts[0].lower() if len(path.parts) > 1 else ""
    if head.startswith("v") and head[1:].isdigit():
        return -int(head[1:])
    return 0


def _open_package(source, strict, extract_dir, entries, copy_member):
    paths = _members(entries)
    documents = [
        path
        for path, entry in paths.items()
        if not entry.directory
        and path.suffix.lower() in _DOCUMENTS
        and not any(part.lower().endswith(".gdb") for part in path.parts[:-1])
    ]
    if not documents:
        raise UnsupportedLyrFeatureError(
            "No embedded layer, map, or project document", stream_name="package"
        )
    document_path = min(
        documents,
        key=lambda path: (
            _DOCUMENTS.index(path.suffix.lower()),
            path.stem.casefold() != source.stem.casefold(),
            len(path.parts),
            _version_rank(path),
            path.as_posix().casefold(),
        ),
    )
    with tempfile.TemporaryDirectory(prefix="cartoport-package-") as temporary:
        embedded = Path(temporary) / document_path.name
        copy_member(paths[document_path], embedded)
        document = read_layer(embedded, strict=strict)
    if extract_dir is None:
        return document

    destination = Path(extract_dir)
    _directory_status(destination)
    root = destination.resolve()
    root.parent.mkdir(parents=True, exist_ok=True)
    # Stage next to the destination so publication is a same-filesystem rename.
    with tempfile.TemporaryDirectory(
        prefix=".cartoport-package-", dir=root.parent
    ) as temporary:
        staged = Path(temporary) / "data"
        staged.mkdir()
        for path, entry in paths.items():
            target = staged.joinpath(*path.parts)
            if entry.directory:
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_member(entry, target)
        _publish(staged, root)
    return replace(
        document,
        layers=tuple(_relink(document.layers, paths, document_path, root)),
    )


def _relink(layers, paths, document_path, root):
    candidates = {}
    for path, entry in paths.items():
        for parent in (path, *path.parents) if entry.directory else path.parents:
            if parent.suffix.lower() == ".gdb":
                candidates.setdefault(parent.name.casefold(), set()).add(parent)
        if (
            not entry.directory
            and path.suffix.lower() in RASTER_SUFFIXES | VECTOR_SUFFIXES
        ):
            candidates.setdefault(path.name.casefold(), set()).add(path)
        if not entry.directory and path.suffix.lower() == ".adf":
            candidates.setdefault(path.parent.name.casefold(), set()).add(path.parent)

    def suffix_match(left, right):
        count = 0
        for a, b in zip(reversed(left), reversed(right)):
            if a != b:
                break
            count += 1
        return count

    def visit(layer):
        if isinstance(layer, m.GroupLayer):
            return replace(layer, layers=tuple(map(visit, layer.layers)))
        path, table = local_source(layer)
        if not path or layer.datasource is None:
            return layer
        parts = PurePosixPath(path.casefold()).parts
        options = candidates.get(parts[-1], set())
        if not options and isinstance(layer, m.FeatureLayer) and not table:
            options = candidates.get(parts[-1] + ".shp", set())
        if not options:
            return layer

        def score(candidate):
            return (
                suffix_match(parts, candidate.as_posix().casefold().split("/")),
                len(candidate.parent.parts)
                + len(document_path.parent.parts)
                - 2
                * _common_prefix(candidate.parent.parts, document_path.parent.parts),
            )

        ranked = sorted(
            options, key=lambda candidate: (-score(candidate)[0], score(candidate)[1])
        )
        if len(ranked) > 1 and score(ranked[0]) == score(ranked[1]):
            return layer
        workspace = root.joinpath(*ranked[0].parts).as_posix()
        return replace(
            layer,
            datasource=replace(
                layer.datasource,
                workspace=workspace,
                dataset=table,
                connection_string="",
            ),
        )

    return map(visit, layers)


def _common_prefix(left, right):
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return index
    return min(len(left), len(right))


def parse_package(
    source: Path | str,
    *,
    extract_dir: Path | str | None = None,
    strict: bool = True,
) -> m.LayerDocument:
    """Read an embedded map, project or layer from an ArcGIS package.

    ZIP packages need only the standard library. 7-Zip packages require 7z on
    PATH. Supply extract_dir to keep the data and relink matching local sources.
    Existing files are protected from overwriting. Strictness is passed to the embedded document reader.
    """
    path = Path(source).resolve()
    if path.suffix.lower() not in PACKAGE_SUFFIXES:
        raise UnsupportedLyrFeatureError(
            "Unsupported ArcGIS package suffix",
            stream_name="package",
            feature=path.suffix,
        )
    with path.open("rb") as handle:
        signature = handle.read(len(_SEVEN_ZIP))
    try:
        if signature == _SEVEN_ZIP:
            executable = shutil.which("7z")
            if executable is None:
                raise UnsupportedLyrFeatureError(
                    "7-Zip package requires the 7z executable on PATH",
                    stream_name="package",
                )

            def copy_seven_zip(entry, target):
                with target.open("xb") as handle:
                    result = subprocess.run(
                        [
                            executable,
                            "x",
                            "-so",
                            "-spd",
                            "-y",
                            "-i!" + entry.name,
                            "--",
                            str(path),
                        ],
                        stdout=handle,
                        stderr=subprocess.PIPE,
                        check=False,
                    )
                if result.returncode or target.stat().st_size != entry.size:
                    raise _error("Invalid 7-Zip entry data", entry.name)

            return _open_package(
                path,
                strict,
                extract_dir,
                _seven_zip_entries(executable, path),
                copy_seven_zip,
            )
        if not is_zipfile(path):
            raise _error("Expected a ZIP or 7-Zip package")
        with ZipFile(path) as archive:
            entries = (
                _Entry(
                    info.orig_filename,
                    info.orig_filename.endswith(("/", "\\"))
                    or stat.S_ISDIR(info.external_attr >> 16)
                    or bool(info.external_attr & 0x10),
                    info.file_size,
                    stat.S_IFMT(info.external_attr >> 16)
                    not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or bool(info.external_attr & 0x400),
                )
                for info in archive.infolist()
            )

            def copy_zip(entry, target):
                with archive.open(entry.name) as member, target.open("xb") as handle:
                    shutil.copyfileobj(member, handle)

            return _open_package(path, strict, extract_dir, entries, copy_zip)
    except (
        BadZipFile,
        EOFError,
        RuntimeError,
        NotImplementedError,
        UnicodeError,
        ZlibError,
    ) as exc:
        raise _error(f"Invalid package: {exc}") from exc
