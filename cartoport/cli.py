"""Command-line entry point."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import (
    GroupLayer,
    LyrError,
    UnsupportedLyrFeatureError,
    parse_stylx,
    read_layer,
    to_geostyler,
    to_geostyler_layers,
    to_json,
    to_qgis_style_xml,
    to_qml,
    to_qml_layers,
    to_sld,
)

STYLE_SUFFIXES = frozenset(
    {".lyr", ".mxd", ".mxt", ".lyrx", ".mapx", ".aprx", ".json", ".sld"}
)


def _grouped(document):
    return len(document.layers) != 1 or isinstance(document.layer, GroupLayer)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _export(document, format_name, sld_version):
    if format_name == "json":
        return to_json(document)
    if format_name == "qml":
        return (
            _json(to_qml_layers(document)) if _grouped(document) else to_qml(document)
        )
    if format_name == "geostyler":
        return (
            _json(to_geostyler_layers(document))
            if _grouped(document)
            else to_geostyler(document)
        )
    return to_sld(document, version=sld_version)


def _write(destination, output):
    with destination.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(output)


def _outputs(document, destination, source, args):
    if args.format == "qml" and _grouped(document):
        styles = to_qml_layers(document)
        if not styles:
            raise UnsupportedLyrFeatureError("No renderable layers", feature="QML")
        return {
            destination / (source.name + ".qml.d") / f"{index:04d}.qml": style
            for index, style in enumerate(styles.values(), 1)
        }
    extension = {"geostyler": ".geostyler.json"}.get(args.format, "." + args.format)
    return {
        destination / (source.stem + extension): _export(
            document, args.format, args.sld_version
        )
    }


def _batch(args):
    root, output = args.path.resolve(), args.output.resolve()
    if root == output:
        raise OSError("Batch output must differ from the input directory")
    report = args.report.resolve() if args.report else None
    if report and report.exists():
        raise FileExistsError(f"Report already exists: {report}")
    paths = root.rglob("*") if args.recursive else root.iterdir()
    sources = sorted(
        path
        for path in paths
        if path.suffix.lower() in STYLE_SUFFIXES
        and not path.is_symlink()
        and path != report
        and output not in path.parents
        and path.is_file()
    )
    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "total": len(sources),
        "ok": 0,
        "unsupported": 0,
        "error": 0,
        "files": [],
    }
    for source in sources:
        relative = source.relative_to(root)
        item = {"file": relative.as_posix(), "outputs": []}
        try:
            document = read_layer(source, strict=not args.lenient)
            outputs = _outputs(document, output / relative.parent, source, args)
            for target in outputs:
                if target == report or target.exists():
                    raise FileExistsError(
                        f"Output already exists or reserved: {target}"
                    )
            for target, contents in outputs.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                _write(target, contents)
                item["outputs"].append(target.relative_to(output).as_posix())
            status = "ok"
        except UnsupportedLyrFeatureError as exc:
            status = "unsupported"
            item["message"] = str(exc)
        except (
            LyrError,
            OSError,
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
        ) as exc:
            status = "error"
            item["message"] = str(exc)
        item["status"] = status
        summary[status] += 1
        summary["files"].append(item)
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        _write(report, _json(summary))
    print(
        f"{summary['ok']} ok, {summary['unsupported']} unsupported, {summary['error']} errors"
    )
    return 2 if summary["error"] else 3 if summary["unsupported"] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cartoport")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("inspect", "Print the layer model as JSON"),
        ("convert", "Convert the layer style"),
        ("validate", "Check that the layer file can be read"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "path",
            type=Path,
            help="Input .lyr, .mxd, .mxt, .lyrx, .mapx, .aprx, .stylx, GeoStyler JSON, or SLD",
        )
        command.add_argument(
            "--lenient", action="store_true", help="Allow recoverable style warnings"
        )
        if name == "convert":
            command.add_argument(
                "--format",
                choices=("qml", "qgis-style", "json", "sld", "geostyler"),
                required=True,
            )
            command.add_argument("-o", "--output", type=Path)
            command.add_argument(
                "--recursive",
                action="store_true",
                help="Scan subdirectories of a directory input",
            )
            command.add_argument(
                "--report", type=Path, help="Write a JSON summary for a directory input"
            )
            command.add_argument(
                "--sld-version", choices=("1.0.0", "1.1.0"), default="1.0.0"
            )
    args = parser.parse_args(argv)
    try:
        if args.command == "convert":
            if args.path.is_dir():
                if not args.output:
                    parser.error("directory conversion requires an output directory")
                return _batch(args)
            if args.recursive or args.report:
                parser.error("--recursive and --report require a directory input")
        if args.path.suffix.lower() == ".stylx":
            library = parse_stylx(args.path, strict=not args.lenient)
            if args.command == "validate":
                print(f"OK ({len(library.items)} style items)")
                return 0
            target_format = "json" if args.command == "inspect" else args.format
            if target_format == "qgis-style":
                output = to_qgis_style_xml(library)
            elif target_format == "json":
                output = _json(asdict(library))
            else:
                raise UnsupportedLyrFeatureError(
                    f"Style libraries (.stylx) only export to qgis-style or json, not {target_format}",
                    feature=target_format,
                )
        else:
            if args.command == "convert" and args.format == "qgis-style":
                raise UnsupportedLyrFeatureError(
                    "qgis-style export requires a .stylx style library",
                    feature="qgis-style",
                )
            document = read_layer(args.path, strict=not args.lenient)
            if args.command == "validate":
                print(f"OK ({len(document.layers)} root layers)")
                return 0
            output = _export(
                document,
                "json" if args.command == "inspect" else args.format,
                getattr(args, "sld_version", None),
            )
        if destination := getattr(args, "output", None):
            _write(destination, output)
        else:
            sys.stdout.write(output)
        return 0
    except UnsupportedLyrFeatureError as exc:
        print(exc, file=sys.stderr)
        return 3
    except (
        LyrError,
        OSError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 2
