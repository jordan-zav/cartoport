"""One-pass evaluation. Creating the report claims the run before opening inputs."""

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

# Permit direct invocation from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cartoport import (
    LyrFormatError,
    UnsupportedLyrFeatureError,
    read_layer,
    to_geostyler_layers,
    to_json,
    to_sld,
)
from scripts.validation import DEFAULT_SESSION, qgis_launcher, run_qgis, style_specs


def evaluate(sources, directory):
    totals = Counter(
        total=0,
        parsed_ok=0,
        format_error=0,
        unexpected_crash=0,
        json_exported=0,
        sld_exported=0,
        geostyler_exported=0,
        qml_files_exported=0,
        qml_exported=0,
        qgis4_validated_ok=0,
        unsupported_total=0,
        geostyler_roundtrip_files=0,
        geostyler_roundtrip_styles=0,
        geostyler_roundtrip_qgis_ok=0,
        qgis4_validated_files=0,
        geostyler_roundtrip_qgis_files=0,
    )
    unsupported = Counter()
    files, qgis = [], []
    checks = []

    def geostyler(document):
        return json.dumps(
            to_geostyler_layers(document), indent=2, ensure_ascii=False, allow_nan=False
        )

    for relative, source in sources:
        totals["total"] += 1
        item = {"file": relative}
        files.append(item)
        try:
            document = read_layer(source)
        except UnsupportedLyrFeatureError as exc:
            key = f"{exc.clsid or exc.feature} | {exc.version if exc.version is not None else 'unknown'}"
            unsupported[key] += 1
            totals["unsupported_total"] += 1
            item.update(
                status="unsupported_feature",
                clsid=exc.clsid,
                version=exc.version,
                feature=exc.feature,
                stream_name=exc.stream_name,
                offset=exc.offset,
            )
            continue
        except LyrFormatError as exc:
            totals["format_error"] += 1
            item.update(
                status="format_error",
                feature=exc.feature,
                stream_name=exc.stream_name,
                offset=exc.offset,
                clsid=exc.clsid,
                version=exc.version,
            )
            continue
        except Exception as exc:  # noqa: BLE001
            totals["unexpected_crash"] += 1
            item.update(status="unexpected_crash", exception=type(exc).__name__)
            continue
        totals["parsed_ok"] += 1
        item.update(status="parsed_ok", exports={})
        for suffix, export in (
            ("json", to_json),
            ("sld", to_sld),
            ("geostyler", geostyler),
        ):
            target = directory / f"{totals['total']:05d}.{suffix}"
            try:
                target.write_text(export(document), encoding="utf-8")
                totals[suffix + "_exported"] += 1
                item["exports"][suffix] = "ok"
            except UnsupportedLyrFeatureError as exc:
                item["exports"][suffix] = f"unsupported: {exc.feature}"
            except Exception as exc:  # noqa: BLE001
                item["exports"][suffix] = f"error: {type(exc).__name__}"
                totals["unexpected_crash"] += 1
        case = directory / f"{totals['total']:05d}"
        case.mkdir()
        for roundtrip, export in ((False, "qml"), (True, "geostyler_roundtrip")):
            try:
                specs = style_specs(document, relative, case, roundtrip=roundtrip)
                if not specs:
                    raise UnsupportedLyrFeatureError(
                        "No raster or feature leaves", feature=export
                    )
                qgis.extend(specs)
                checks.append((item, export, [entry["id"] for entry in specs]))
                item["exports"][export] = "ok"
                item[export + "_styles"] = len(specs)
                if roundtrip:
                    totals["geostyler_roundtrip_styles"] += len(specs)
                    totals["geostyler_roundtrip_files"] += 1
                else:
                    totals["qml_exported"] += len(specs)
                    totals["qml_files_exported"] += 1
            except UnsupportedLyrFeatureError as exc:
                item["exports"][export] = f"unsupported: {exc.feature}"
            except LyrFormatError as exc:
                item["exports"][export] = f"format_error: {exc.feature}"
            except Exception as exc:  # noqa: BLE001
                item["exports"][export] = f"error: {type(exc).__name__}"
                totals["unexpected_crash"] += 1
    try:
        validation = run_qgis(qgis, directory)
        if validation["qgis_version"] != "4.4.1-Auckland":
            raise RuntimeError("Unexpected QGIS version")
        passed = {item["id"]: item["ok"] for item in validation["styles"]}
        for item, export, ids in checks:
            success = sum(passed.get(identifier, False) for identifier in ids)
            item[export + "_qgis_ok"] = success
            if export == "qml":
                totals["qgis4_validated_ok"] += success
                totals["qgis4_validated_files"] += int(success == len(ids))
            else:
                totals["geostyler_roundtrip_qgis_ok"] += success
                totals["geostyler_roundtrip_qgis_files"] += int(success == len(ids))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        validation = {"error": type(exc).__name__, "styles": []}
    return {
        **totals,
        "unsupported_feature": dict(sorted(unsupported.items())),
        "qgis_validation": validation,
        "files": files,
    }


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=root / "samples" / "heldout")
    parser.add_argument(
        "--output", type=Path, default=root / "docs" / "heldout_v3_eval.json"
    )
    parser.add_argument(
        "--manifest", type=Path, default=root / "samples" / "dev_v3_manifest.json"
    )
    parser.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    excluded = set(manifest["promoted_rel_paths"])
    if len(excluded) != manifest["promoted_total"]:
        parser.error("Invalid promoted sample manifest")
    if not args.session.is_dir() or qgis_launcher() is None:
        parser.error("Evaluation session or QGIS Python launcher is unavailable")
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write('{"status": "started"}\n')
        handle.flush()
        directory = Path(tempfile.mkdtemp(prefix="evaluation-", dir=args.session))
        sources = []
        for path in args.samples.rglob("*"):
            relative = path.relative_to(args.samples).as_posix()
            if (
                relative not in excluded
                and path.suffix.lower() in {".lyr", ".lyrx"}
                and path.is_file()
            ):
                sources.append((relative, path))
        if len(sources) != manifest["heldout_remaining"]:
            raise RuntimeError("Unexpected held-out sample count")
        report = evaluate(sorted(sources), directory)
        report["excluded_promoted"] = len(excluded)
        report["status"] = "completed"
        handle.seek(0)
        json.dump(report, handle, indent=2, ensure_ascii=False, sort_keys=True)
        handle.write("\n")
        handle.truncate()
    print(
        json.dumps(
            {key: value for key, value in report.items() if isinstance(value, int)}
        )
    )
    return int(
        bool(
            report["unexpected_crash"]
            or report["qgis_validation"].get("error")
            or report["qml_exported"] != report["qgis4_validated_ok"]
            or report["geostyler_roundtrip_styles"]
            != report["geostyler_roundtrip_qgis_ok"]
            or report["geostyler_roundtrip_files"] != report["geostyler_exported"]
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
