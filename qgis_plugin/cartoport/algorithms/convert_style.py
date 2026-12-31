"""Convert a layer document to a QGIS project or a style file."""

from __future__ import annotations

from pathlib import Path

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputNumber,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
)

from ..cartoport import LyrError, to_qml_layers
from ..cartoport.exporters.common import layer_tree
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
    load_style_document,
    write_output,
    write_text,
)


class ConvertStyleAlgorithm(QgsProcessingAlgorithm):
    """Convert an ArcGIS, GeoStyler, or SLD file to a QGIS project or style."""

    INPUT = "INPUT"
    FORMAT = "FORMAT"
    SLD_VERSION = "SLD_VERSION"
    LENIENT = "LENIENT"
    OUTPUT = "OUTPUT"
    LAYER_COUNT = "LAYER_COUNT"

    def name(self) -> str:
        return "convert_style"

    def displayName(self) -> str:
        return "Convert Style File"

    def group(self) -> str:
        return "Style Conversion"

    def groupId(self) -> str:
        return "style_conversion"

    def shortHelpString(self) -> str:
        return (
            "Converts ArcGIS documents and packages, GeoStyler JSON, or SLD "
            "to QGIS projects (.qgs, .qgz), QML, GeoStyler JSON, SLD, or normalized JSON."
        )

    def createInstance(self):
        return ConvertStyleAlgorithm()

    def initAlgorithm(self, config=None) -> None:
        self.addParameter(
            QgsProcessingParameterFile(
                self.INPUT,
                "Input layer, map, project, package, or style file",
                behavior=FILE_BEHAVIOR.File,
                fileFilter="Style files (*.lyr *.mxd *.mxt *.lyrx *.mapx *.aprx *.json *.sld *.lpk *.mpk *.lpkx *.mpkx *.ppkx);;All files (*.*)",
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
                self.LENIENT,
                "Lenient mode (allow recoverable style warnings)",
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT,
                "Output style file",
                fileFilter="QML (*.qml);;GeoStyler (*.geostyler.json *.json);;SLD (*.sld);;JSON (*.json);;QGIS Project (*.qgs);;Compressed QGIS Project (*.qgz)",
            )
        )
        self.addOutput(
            QgsProcessingOutputNumber(self.LAYER_COUNT, "Exported layer count")
        )

    def processAlgorithm(self, parameters, context, feedback):
        input_path = Path(self.parameterAsFile(parameters, self.INPUT, context))
        format_idx = self.parameterAsEnum(parameters, self.FORMAT, context)
        sld_idx = self.parameterAsEnum(parameters, self.SLD_VERSION, context)
        lenient = self.parameterAsBoolean(parameters, self.LENIENT, context)
        output_path = Path(self.parameterAsFileOutput(parameters, self.OUTPUT, context))

        format_name = FORMAT_OPTIONS[format_idx]
        sld_version = SLD_VERSIONS[sld_idx]

        feedback.pushInfo(f"Reading style: {input_path}")
        is_project = format_name in PROJECT_FORMATS
        if is_project:
            output_path = output_path.with_suffix("." + format_name)
        extract_dir = (
            output_path.with_name(output_path.name + ".data")
            if is_project and input_path.suffix.lower() in PACKAGE_SUFFIXES
            else None
        )
        document = load_style_document(
            input_path, lenient=lenient, extract_dir=extract_dir
        )
        try:
            styles = to_qml_layers(document) if format_name == "qml" else None
            layer_count = len(styles) if styles is not None else len(document.layers)
            if is_project:
                layer_count = sum(1 for _ in layer_tree(document.layers))
            if format_name == "qml" and is_grouped(document):
                if not styles:
                    raise QgsProcessingException(
                        "No renderable layers found in style document"
                    )
                qml_dir = output_path.parent / f"{output_path.name}.d"
                written = {}
                for index, (layer_path, qml_text) in enumerate(styles.items(), 1):
                    target = qml_dir / f"{index:04d}.qml"
                    write_text(target, qml_text, overwrite=True)
                    written[layer_path] = target.relative_to(
                        output_path.parent
                    ).as_posix()
                write_text(output_path, dump_json(written), overwrite=True)
                feedback.pushInfo(
                    f"Wrote {len(styles)} grouped QML styles to {qml_dir} and index to {output_path}"
                )
            else:
                content = export_document(
                    document, format_name, sld_version, source=input_path
                )
                write_output(output_path, content, format_name)
                feedback.pushInfo(
                    f"Wrote {format_name.upper()} output to {output_path}"
                )
        except (LyrError, OSError) as exc:
            raise QgsProcessingException(f"Export failed: {exc}") from exc

        return {
            self.OUTPUT: str(output_path),
            self.LAYER_COUNT: layer_count,
        }
