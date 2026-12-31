"""BatchConvertStylesAlgorithm: recursively convert a directory of style files with JSON summary."""

from __future__ import annotations

from pathlib import Path

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputFile,
    QgsProcessingOutputNumber,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterFolderDestination,
)

from ..cartoport import (
    LyrError,
    UnsupportedLyrFeatureError,
    to_qml_layers,
)
from ..cartoport.cli import STYLE_SUFFIXES, _read_document
from ..cartoport.package_parser import PACKAGE_SUFFIXES
from .common import (
    FILE_BEHAVIOR,
    FORMAT_LABELS,
    FORMAT_OPTIONS,
    PROJECT_FORMATS,
    SLD_VERSIONS,
    dump_json,
    export_document,
    is_grouped,
    write_output,
    write_text,
)


class BatchConvertStylesAlgorithm(QgsProcessingAlgorithm):
    """Recursively convert supported style files in a directory and emit a JSON summary."""

    INPUT_DIR = "INPUT_DIR"
    OUTPUT_DIR = "OUTPUT_DIR"
    FORMAT = "FORMAT"
    RECURSIVE = "RECURSIVE"
    LENIENT = "LENIENT"
    SLD_VERSION = "SLD_VERSION"
    OVERWRITE = "OVERWRITE"

    SUMMARY_JSON = "SUMMARY_JSON"
    TOTAL_COUNT = "TOTAL_COUNT"
    OK_COUNT = "OK_COUNT"
    UNSUPPORTED_COUNT = "UNSUPPORTED_COUNT"
    ERROR_COUNT = "ERROR_COUNT"

    def name(self) -> str:
        return "batch_convert_styles"

    def displayName(self) -> str:
        return "Batch Convert Styles (Directory)"

    def group(self) -> str:
        return "Style Conversion"

    def groupId(self) -> str:
        return "style_conversion"

    def shortHelpString(self) -> str:
        return (
            "Recursively converts .lyr, .lyrx, GeoStyler JSON, and .sld files in INPUT_DIR "
            "into OUTPUT_DIR and writes batch_summary.json."
        )

    def createInstance(self):
        return BatchConvertStylesAlgorithm()

    def initAlgorithm(self, config=None) -> None:
        self.addParameter(
            QgsProcessingParameterFile(
                self.INPUT_DIR,
                "Input directory",
                behavior=FILE_BEHAVIOR.Folder,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_DIR,
                "Output directory",
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.FORMAT,
                "Output format",
                options=list(FORMAT_LABELS),
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.RECURSIVE,
                "Scan subdirectories recursively",
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.LENIENT,
                "Lenient mode (allow recoverable style warnings)",
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.SLD_VERSION,
                "SLD version (when output format is SLD)",
                options=list(SLD_VERSIONS),
                defaultValue=0,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.OVERWRITE,
                "Overwrite existing output files",
                defaultValue=False,
            )
        )
        self.addOutput(QgsProcessingOutputFile(self.SUMMARY_JSON, "Batch summary JSON"))
        self.addOutput(QgsProcessingOutputNumber(self.TOTAL_COUNT, "Total files"))
        self.addOutput(QgsProcessingOutputNumber(self.OK_COUNT, "Succeeded files"))
        self.addOutput(
            QgsProcessingOutputNumber(self.UNSUPPORTED_COUNT, "Unsupported files")
        )
        self.addOutput(QgsProcessingOutputNumber(self.ERROR_COUNT, "Failed files"))

    def processAlgorithm(self, parameters, context, feedback):
        root = Path(self.parameterAsFile(parameters, self.INPUT_DIR, context)).resolve()
        output_dir = Path(
            self.parameterAsFileOutput(parameters, self.OUTPUT_DIR, context)
        ).resolve()
        if not root.is_dir():
            raise QgsProcessingException(f"Input directory not found: {root}")
        if root == output_dir:
            raise QgsProcessingException("OUTPUT_DIR must differ from INPUT_DIR")

        format_name = FORMAT_OPTIONS[
            self.parameterAsEnum(parameters, self.FORMAT, context)
        ]
        recursive = self.parameterAsBoolean(parameters, self.RECURSIVE, context)
        lenient = self.parameterAsBoolean(parameters, self.LENIENT, context)
        sld_version = SLD_VERSIONS[
            self.parameterAsEnum(parameters, self.SLD_VERSION, context)
        ]
        overwrite = self.parameterAsBoolean(parameters, self.OVERWRITE, context)

        paths = root.rglob("*") if recursive else root.iterdir()
        sources = sorted(
            path
            for path in paths
            if path.suffix.lower() in STYLE_SUFFIXES
            and not path.is_symlink()
            and output_dir not in path.parents
            and path.is_file()
        )

        output_dir.mkdir(parents=True, exist_ok=True)
        summary_path = output_dir / "batch_summary.json"
        summary = {
            "total": len(sources),
            "ok": 0,
            "unsupported": 0,
            "error": 0,
            "files": [],
        }

        ext = {"geostyler": ".geostyler.json"}.get(format_name, "." + format_name)
        if summary_path.exists() and not overwrite:
            raise QgsProcessingException(f"Summary already exists: {summary_path}")
        total = len(sources) or 1

        for index, source in enumerate(sources):
            if feedback.isCanceled():
                break
            relative = source.relative_to(root)
            item = {"file": relative.as_posix(), "outputs": []}
            try:
                dest_dir = output_dir / relative.parent
                destination = dest_dir / f"{source.stem}{ext}"
                is_project_package = (
                    format_name in PROJECT_FORMATS
                    and source.suffix.lower() in PACKAGE_SUFFIXES
                )
                if is_project_package and not overwrite and destination.exists():
                    raise FileExistsError(f"Output already exists: {destination}")
                document = _read_document(
                    source,
                    strict=not lenient,
                    extract_dir=dest_dir / (destination.name + ".data")
                    if is_project_package
                    else None,
                )
                if format_name == "qml" and is_grouped(document):
                    styles = to_qml_layers(document)
                    if not styles:
                        raise UnsupportedLyrFeatureError(
                            "No renderable layers", feature="QML"
                        )
                    targets = {
                        dest_dir / f"{source.name}.qml.d" / f"{i:04d}.qml": style
                        for i, style in enumerate(styles.values(), 1)
                    }
                else:
                    targets = {
                        destination: export_document(
                            document, format_name, sld_version, source=source
                        )
                    }
                if summary_path in targets:
                    raise FileExistsError(
                        f"Output name reserved for the summary: {summary_path}"
                    )
                if not overwrite:
                    for target in targets:
                        if target.exists():
                            raise FileExistsError(f"Output already exists: {target}")
                for target, contents in targets.items():
                    write_output(target, contents, format_name, overwrite=overwrite)
                    item["outputs"].append(target.relative_to(output_dir).as_posix())
                status = "ok"
            except UnsupportedLyrFeatureError as exc:
                status = "unsupported"
                item["message"] = str(exc)
            except (LyrError, OSError) as exc:
                status = "error"
                item["message"] = str(exc)
            item["status"] = status
            summary[status] += 1
            summary["files"].append(item)
            feedback.setProgress(int(((index + 1) / total) * 100))

        write_text(summary_path, dump_json(summary), overwrite=overwrite)
        feedback.pushInfo(
            f"Batch complete: {summary['ok']} ok, {summary['unsupported']} unsupported, {summary['error']} errors"
        )
        return {
            self.OUTPUT_DIR: str(output_dir),
            self.SUMMARY_JSON: str(summary_path),
            self.TOTAL_COUNT: summary["total"],
            self.OK_COUNT: summary["ok"],
            self.UNSUPPORTED_COUNT: summary["unsupported"],
            self.ERROR_COUNT: summary["error"],
        }
