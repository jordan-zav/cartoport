"""Command-line entry point."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import (
    GroupLayer,
    LayoutDocument,
    LyrError,
    UnsupportedLyrFeatureError,
    parse_package,
    parse_pagx,
    parse_style,
    parse_stylx,
    read_layer,
    to_geostyler,
    to_geostyler_layers,
    to_json,
    to_qgis_style_xml,
    to_qgs,
    to_qml,
    to_qml_layers,
    to_qpt,
    to_sld,
)
from .exporters.qgs import _write_qgz_xml
from .package_parser import PACKAGE_SUFFIXES

STYLE_SUFFIXES = PACKAGE_SUFFIXES | frozenset(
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


def _read_document(source, *, strict, extract_dir=None):
    if source.suffix.lower() in PACKAGE_SUFFIXES:
        return parse_package(source, strict=strict, extract_dir=extract_dir)
    if source.suffix.lower() == ".pagx":
        return parse_pagx(source, strict=strict)
    return read_layer(source, strict=strict)


def _convert(document, format_name, sld_version, source):
    if isinstance(document, LayoutDocument):
        if format_name == "qpt":
            return to_qpt(document)
        if format_name == "json":
            return _json(asdict(document))
        raise UnsupportedLyrFeatureError(
            ".pagx layouts export to qpt or json", feature=format_name
        )
    if format_name == "qpt":
        raise UnsupportedLyrFeatureError(
            "qpt export requires a .pagx layout", feature="qpt"
        )
    if format_name in ("qgs", "qgz"):
        return to_qgs(document, base_dir=source.resolve().parent, title=source.stem)
    return _export(document, format_name, sld_version)


def _outputs(document, destination, source, args):
    if (
        args.format == "qml"
        and not isinstance(document, LayoutDocument)
        and _grouped(document)
    ):
        styles = to_qml_layers(document)
        if not styles:
            raise UnsupportedLyrFeatureError("No renderable layers", feature="QML")
        return {
            destination / (source.name + ".qml.d") / f"{index:04d}.qml": style
            for index, style in enumerate(styles.values(), 1)
        }
    extension = {"geostyler": ".geostyler.json"}.get(args.format, "." + args.format)
    return {
        destination / (source.stem + extension): _convert(
            document, args.format, args.sld_version, source
        )
    }


def _batch(args):
    root, output = args.path.resolve(), args.output.resolve()
    if root == output:
        raise OSError("Batch output must differ from the input directory")
    report = args.report.resolve() if args.report else None
    if report and report.exists():
        raise FileExistsError(f"Report already exists: {report}")
    suffixes = {".pagx"} if args.format == "qpt" else STYLE_SUFFIXES
    if args.format == "json":
        suffixes = suffixes | {".pagx"}
    paths = root.rglob("*") if args.recursive else root.iterdir()
    sources = sorted(
        path
        for path in paths
        if path.suffix.lower() in suffixes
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
            folder = output / relative.parent
            is_project_package = (
                args.format in ("qgs", "qgz")
                and source.suffix.lower() in PACKAGE_SUFFIXES
            )
            if is_project_package:
                target = folder / (source.stem + "." + args.format)
                if target == report or target.exists():
                    raise FileExistsError(
                        f"Output already exists or reserved: {target}"
                    )
            document = _read_document(
                source,
                strict=not args.lenient,
                extract_dir=folder / (source.name + ".data")
                if is_project_package
                else None,
            )
            outputs = _outputs(document, output / relative.parent, source, args)
            for target in outputs:
                if target == report or target.exists():
                    raise FileExistsError(
                        f"Output already exists or reserved: {target}"
                    )
            for target, contents in outputs.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                if args.format == "qgz":
                    _write_qgz_xml(target, contents, overwrite=False)
                else:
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
        ("inspect", "Print the input model as JSON"),
        ("convert", "Convert a style, project, or print layout"),
        ("validate", "Check that the input file can be read"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "path",
            type=Path,
            help=(
                "Input .lyr, .mxd, .mxt, .lyrx, .mapx, .aprx, .pagx, .style, .stylx, GeoStyler JSON, "
                "SLD, or ArcGIS package (.lpk, .mpk, .lpkx, .mpkx, .ppkx)"
            ),
        )
        command.add_argument(
            "--lenient", action="store_true", help="Allow recoverable input warnings"
        )
        if name == "convert":
            command.add_argument(
                "--format",
                choices=(
                    "qml",
                    "qgis-style",
                    "json",
                    "sld",
                    "geostyler",
                    "qgs",
                    "qgz",
                    "qpt",
                ),
                required=True,
            )
            command.add_argument(
                "-o",
                "--output",
                type=Path,
                help="Output file or directory. Required for QGZ and package-to-project conversion.",
            )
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
            is_project_package = (
                args.format in ("qgs", "qgz")
                and args.path.suffix.lower() in PACKAGE_SUFFIXES
            )
            if (args.format == "qgz" or is_project_package) and not args.output:
                parser.error("QGZ and package-to-project conversion require --output")
            if is_project_package and args.output.exists():
                raise FileExistsError(f"Output already exists: {args.output}")
        else:
            is_project_package = False
        if args.path.suffix.lower() in {".stylx", ".style"}:
            library = (
                parse_style(args.path, strict=not args.lenient)
                if args.path.suffix.lower() == ".style"
                else parse_stylx(args.path, strict=not args.lenient)
            )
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
                    f"Style libraries (.style/.stylx) only export to qgis-style or json, not {target_format}",
                    feature=target_format,
                )
        else:
            if args.command == "convert" and args.format == "qgis-style":
                raise UnsupportedLyrFeatureError(
                    "qgis-style export requires a .style or .stylx style library",
                    feature="qgis-style",
                )
            document = _read_document(
                args.path,
                strict=not args.lenient,
                extract_dir=args.output.with_name(args.output.name + ".data")
                if is_project_package
                else None,
            )
            if args.command == "validate":
                if isinstance(document, LayoutDocument):
                    print(
                        f"OK ({len(document.pages)} pages, {len(document.elements)} root elements)"
                    )
                    for warning in document.warnings:
                        print(warning, file=sys.stderr)
                else:
                    print(f"OK ({len(document.layers)} root layers)")
                return 0
            output = _convert(
                document,
                "json" if args.command == "inspect" else args.format,
                getattr(args, "sld_version", None),
                args.path,
            )
        if destination := getattr(args, "output", None):
            if args.format == "qgz":
                _write_qgz_xml(destination, output, overwrite=False)
            else:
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
