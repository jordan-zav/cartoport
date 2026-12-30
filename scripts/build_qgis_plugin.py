"""Build the standalone QGIS plugin ZIP using only the standard library."""

import argparse
from configparser import ConfigParser
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "cartoport"
PLUGIN = ROOT / "qgis_plugin" / PLUGIN_NAME


def plugin_metadata():
    metadata = ConfigParser(interpolation=None)
    metadata.read(PLUGIN / "metadata.txt", encoding="utf-8")
    return metadata["general"]


def plugin_files():
    files = {
        f"{PLUGIN_NAME}/metadata.txt": PLUGIN / "metadata.txt",
        f"{PLUGIN_NAME}/icon.svg": PLUGIN / "icon.svg",
        f"{PLUGIN_NAME}/LICENSE": ROOT / "LICENSE",
    }
    for source, prefix in (
        (PLUGIN, PLUGIN_NAME),
        (ROOT / "cartoport", f"{PLUGIN_NAME}/cartoport"),
    ):
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if (
                "__pycache__" not in relative.parts
                and path.is_file()
                and (path.suffix == ".py" or path.name == "py.typed")
            ):
                files[f"{prefix}/{relative.as_posix()}"] = path
    return files


def build_plugin(output_dir: Path) -> Path:
    """Package the plugin and its private copy of cartoport."""
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / f"{PLUGIN_NAME}-{plugin_metadata()['version']}.zip"
    with ZipFile(destination, "w") as archive:
        for name, source in sorted(plugin_files().items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(
                info, source.read_bytes().replace(b"\r\n", b"\n"), ZIP_DEFLATED, 9
            )
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    print(build_plugin(args.outdir))


if __name__ == "__main__":
    main()
