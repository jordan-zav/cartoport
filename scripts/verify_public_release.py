"""Audit tracked files and the wheel and QGIS plugin ZIP before release."""

import argparse
import base64
import csv
import hashlib
import io
import re
import subprocess
import sys
from configparser import ConfigParser
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

if __package__:
    from .build_qgis_plugin import PLUGIN_NAME, ROOT, plugin_files
else:
    from build_qgis_plugin import PLUGIN_NAME, ROOT, plugin_files

VERSION = "0.1.0"
DRIVE_PATH = re.compile(rb"(?i)(?<![a-z0-9_])[a-z]:[\\/]")
PRIVATE_REFERENCE = re.compile(bytes.fromhex("4e474541"), re.IGNORECASE)


def audit_sources():
    listing = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    for raw_name in listing.split(b"\0"):
        if not raw_name:
            continue
        name = raw_name.decode("utf-8")
        relative = PurePosixPath(name)
        if relative.parts[:1] == ("samples",):
            yield f"{name}: tracked sample path"
            continue
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            yield f"{name}: expected a regular tracked file"
            continue
        data = path.read_bytes()
        if DRIVE_PATH.search(data) or DRIVE_PATH.search(raw_name):
            yield f"{name}: local drive path"
        if PRIVATE_REFERENCE.search(data) or PRIVATE_REFERENCE.search(raw_name):
            yield f"{name}: private project reference"
        if name in {"FORMAT.md", "REPORT.md"} and (
            bytes([96]) in data or "\u00b4".encode() in data
        ):
            yield f"{name}: forbidden punctuation"


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _members(archive):
    names = archive.namelist()
    _check(len(names) == len(set(names)), "duplicate archive member")
    for name in names:
        path = PurePosixPath(name)
        _check(
            not path.is_absolute()
            and ".." not in path.parts
            and "\\" not in name
            and not DRIVE_PATH.search(name.encode())
            and "__pycache__" not in path.parts,
            f"invalid archive member {name!r}",
        )
    _check(archive.testzip() is None, "archive CRC mismatch")
    return set(names)


def verify_wheel(path):
    with ZipFile(path) as wheel:
        names = _members(wheel)
        dist_info = f"cartoport-{VERSION}.dist-info"
        record = f"{dist_info}/RECORD"
        metadata = BytesParser().parsebytes(wheel.read(f"{dist_info}/METADATA"))
        _check(
            metadata["Name"] == "cartoport" and metadata["Version"] == VERSION,
            "wrong wheel package/version",
        )
        _check(
            metadata["License-Expression"] == "MIT"
            and not metadata.get_all("Requires-Dist"),
            "wrong wheel license or runtime dependencies",
        )
        wheel_info = BytesParser().parsebytes(wheel.read(f"{dist_info}/WHEEL"))
        _check(
            wheel_info.get("Tag") == "py3-none-any",
            "wheel must be platform independent",
        )
        _check(f"{dist_info}/licenses/LICENSE" in names, "wheel license file missing")
        required = {
            name.removeprefix(f"{PLUGIN_NAME}/")
            for name in plugin_files()
            if name.startswith(f"{PLUGIN_NAME}/cartoport/")
        }
        _check(required <= names, "wheel is missing reader files")
        _check(
            all(name.startswith(("cartoport/", f"{dist_info}/")) for name in names),
            "unexpected wheel member",
        )
        rows = list(csv.reader(io.StringIO(wheel.read(record).decode("utf-8"))))
        _check(
            len(rows) == len(names) and {row[0] for row in rows} == names,
            "RECORD does not match wheel",
        )
        for name, digest, size in rows:
            if name == record:
                _check(not digest and not size, "invalid RECORD self-entry")
                continue
            contents = wheel.read(name)
            actual = (
                base64.urlsafe_b64encode(hashlib.sha256(contents).digest())
                .decode()
                .rstrip("=")
            )
            _check(
                digest == f"sha256={actual}" and size == str(len(contents)),
                f"RECORD mismatch for {name}",
            )


def verify_plugin(path):
    with ZipFile(path) as plugin:
        config = ConfigParser(interpolation=None)
        config.read_string(plugin.read(f"{PLUGIN_NAME}/metadata.txt").decode("utf-8"))
        metadata = config["general"]
        for key, value in {
            "homepage": "https://github.com/jordan-zav/cartoport",
            "repository": "https://github.com/jordan-zav/cartoport",
            "tracker": "https://github.com/jordan-zav/cartoport/issues",
            "icon": "icon.svg",
        }.items():
            _check(metadata.get(key) == value, f"wrong plugin metadata {key}")
        _check(
            f"{PLUGIN_NAME}/{metadata['icon']}" in plugin.namelist(),
            "plugin icon missing",
        )
        _check(
            metadata["version"] == VERSION and metadata["license"] == "MIT",
            "wrong plugin version or license",
        )
        files = plugin_files()
        _check(_members(plugin) == files.keys(), "plugin ZIP member list mismatch")
        for name, source in files.items():
            _check(
                plugin.read(name) == source.read_bytes().replace(b"\r\n", b"\n"),
                f"stale plugin member {name}",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    errors = list(audit_sources())
    for path, verify in (
        (args.dist / f"cartoport-{VERSION}-py3-none-any.whl", verify_wheel),
        (args.dist / f"{PLUGIN_NAME}-{VERSION}.zip", verify_plugin),
    ):
        try:
            verify(path)
        except (BadZipFile, OSError, ValueError, KeyError) as exc:
            errors.append(f"{path.name}: {exc}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Public release audit passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
