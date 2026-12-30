"""ApplyStyleToLayerAlgorithm: apply an ArcGIS/GeoStyler/QML/SLD style directly to a layer."""

from __future__ import annotations

from pathlib import Path

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputMapLayer,
    QgsProcessingOutputString,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterFile,
    QgsProcessingParameterMapLayer,
    QgsProcessingParameterString,
    QgsProcessingUtils,
    QgsRasterLayer,
    QgsVectorLayer,
)

from ..cartoport import LyrError
from .common import FILE_BEHAVIOR, load_style_document, resolve_child_qml, write_text


class ApplyStyleToLayerAlgorithm(QgsProcessingAlgorithm):
    """Apply a .lyr/.lyrx/.geostyler.json/.qml/.sld style directly to a QGIS vector or raster layer."""

    LAYER = "LAYER"
    STYLE_FILE = "STYLE_FILE"
    CHILD_LAYER = "CHILD_LAYER"
    LENIENT = "LENIENT"
    OUTPUT = "OUTPUT"
    APPLIED_CHILD = "APPLIED_CHILD"

    def name(self) -> str:
        return "apply_style_to_layer"

    def displayName(self) -> str:
        return "Apply Style to Layer"

    def group(self) -> str:
        return "Style Application"

    def groupId(self) -> str:
        return "style_application"

    def shortHelpString(self) -> str:
        return (
            "Applies an ArcGIS (.lyr, .lyrx), GeoStyler (.geostyler.json), QML, or SLD style "
            "directly to a QGIS vector or raster layer using loadNamedStyle. "
            "Use CHILD_LAYER to select a sublayer when the input is a GroupLayer."
        )

    def createInstance(self):
        return ApplyStyleToLayerAlgorithm()

    def initAlgorithm(self, config=None) -> None:
        self.addParameter(
            QgsProcessingParameterMapLayer(
                self.LAYER,
                "Target layer (Vector or Raster)",
            )
        )
        self.addParameter(
            QgsProcessingParameterFile(
                self.STYLE_FILE,
                "Style file (.lyr, .mxd, .mxt, .lyrx, .mapx, .aprx, .geostyler.json, .qml, .sld)",
                behavior=FILE_BEHAVIOR.File,
                fileFilter="Style files (*.lyr *.mxd *.mxt *.lyrx *.mapx *.aprx *.json *.qml *.sld);;All files (*.*)",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.CHILD_LAYER,
                "Child layer path or name (optional, for GroupLayer)",
                defaultValue="",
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
        self.addOutput(QgsProcessingOutputMapLayer(self.OUTPUT, "Styled layer"))
        self.addOutput(
            QgsProcessingOutputString(self.APPLIED_CHILD, "Applied child layer")
        )

    def flags(self):
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def processAlgorithm(self, parameters, context, feedback):
        layer = self.parameterAsLayer(parameters, self.LAYER, context)
        if (
            not isinstance(layer, (QgsVectorLayer, QgsRasterLayer))
            or not layer.isValid()
        ):
            raise QgsProcessingException(
                "LAYER must be a valid QgsVectorLayer or QgsRasterLayer"
            )

        style_path = Path(self.parameterAsFile(parameters, self.STYLE_FILE, context))
        if not style_path.is_file():
            raise QgsProcessingException(f"Style file not found: {style_path}")

        child_layer = self.parameterAsString(
            parameters, self.CHILD_LAYER, context
        ).strip()
        lenient = self.parameterAsBoolean(parameters, self.LENIENT, context)

        suffix = style_path.suffix.lower()
        applied_child = ""

        if suffix == ".qml":
            message, loaded = layer.loadNamedStyle(str(style_path))
        elif suffix == ".sld":
            message, loaded = layer.loadSldStyle(str(style_path))
        else:
            document = load_style_document(style_path, lenient=lenient)
            try:
                applied_child, qml_text = resolve_child_qml(document, child_layer)
            except LyrError as exc:
                raise QgsProcessingException(f"Failed to export QML: {exc}") from exc

            temp_qml = Path(
                QgsProcessingUtils.generateTempFilename("cartoport_style.qml")
            )
            write_text(temp_qml, qml_text, overwrite=True)
            feedback.pushInfo(
                f"Applying QML for '{applied_child}' to layer '{layer.name()}'"
            )
            message, loaded = layer.loadNamedStyle(str(temp_qml))

        if not loaded:
            raise QgsProcessingException(f"QGIS failed to load style: {message}")

        layer.triggerRepaint()
        return {
            self.OUTPUT: layer.id(),
            self.APPLIED_CHILD: applied_child,
        }
