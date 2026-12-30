"""Load exported styles in QGIS, using generated stand-ins for source data."""

import json
import math
import os
import sys
from pathlib import Path

from osgeo import gdal, osr
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsExpression,
    QgsExpressionContext,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsMapRendererSequentialJob,
    QgsMapSettings,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QImage


def raster_source(directory):
    path = directory / "validation-raster.tif"
    if not path.exists():
        data = gdal.GetDriverByName("GTiff").Create(
            str(path), 4, 4, 3, gdal.GDT_Float32
        )
        data.SetGeoTransform((0, 1, 0, 4, 0, -1))
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        data.SetProjection(crs.ExportToWkt())
        for index in range(1, 4):
            data.GetRasterBand(index).Fill(index)
        data = None
    return str(path)


def pixel_raster(directory):
    path = directory / "pixel-raster.tif"
    if not path.exists():
        data = gdal.GetDriverByName("GTiff").Create(str(path), 2, 2, 1, gdal.GDT_Byte)
        data.SetGeoTransform((0, 1, 0, 2, 0, -1))
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        data.SetProjection(crs.ExportToWkt())
        data.GetRasterBand(1).WriteRaster(0, 0, 2, 2, bytes([1, 2, 3, 4]))
        data = None
    return str(path)


def verify_pixels(layer, spec):
    if "wkt" in spec:
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromWkt(spec["wkt"]))
        if not layer.dataProvider().addFeatures([feature])[0]:
            raise RuntimeError("Could not add pixel-test geometry")
        layer.updateExtents()
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    settings.setExtent(QgsRectangle(0, 0, 2, 2))
    settings.setOutputSize(QSize(128, 128))
    settings.setBackgroundColor(QColor(255, 255, 255))
    settings.setFlag(Qgis.MapSettingsFlag.Antialiasing, False)
    job = QgsMapRendererSequentialJob(settings)
    job.start()
    job.waitForFinished()
    img: QImage = job.renderedImage()
    if img.isNull() or job.errors():
        raise RuntimeError("QGIS map rendering failed")
    pixels = []
    for x, y, expected in spec["pixels"]:
        color = img.pixelColor(x, y)
        actual = [color.red(), color.green(), color.blue()]
        if actual != expected:
            raise RuntimeError(f"Pixel {(x, y)}: expected {expected}, got {actual}")
        pixels.append(actual)
    return pixels


def verify_expressions(layer, checks):
    fields = QgsFields()
    for name in checks["fields"]:
        fields.append(QgsField(name))
    feature = QgsFeature(fields)
    context = QgsExpressionContext()
    context.setFields(fields)
    if checks["source"] == "labels":
        rules = layer.labeling().rootRule().children()
    elif checks["source"] == "categories":
        rules = []
    else:
        rules = layer.renderer().rootRule().children()
    expressions = [QgsExpression(rule.filterExpression()) for rule in rules]
    if checks["source"] == "categories":
        renderer = layer.renderer()
        expressions = [QgsExpression(renderer.classAttribute())]
        category_values = [entry.value() for entry in renderer.categories()]
    for attributes, expected in checks["cases"]:
        feature.setAttributes(attributes)
        context.setFeature(feature)
        actual = []
        for expression in expressions:
            value = expression.evaluate(context)
            if expression.hasParserError() or expression.hasEvalError():
                raise RuntimeError(
                    expression.parserErrorString() or expression.evalErrorString()
                )
            actual.append(value)
        if checks["source"] == "categories":
            actual = [category_values.index(actual[0])]
        if actual != expected:
            raise RuntimeError(f"With {attributes}, expected {expected}; got {actual}")


def verify(spec, directory):
    if spec["geometry"] == "raster":
        source = (
            pixel_raster(directory) if spec.get("pixels") else raster_source(directory)
        )
        layer = QgsRasterLayer(source, "validation")
    else:
        layer = QgsVectorLayer(
            f"{spec['geometry']}?crs=EPSG:4326", "validation", "memory"
        )
    if not layer.isValid():
        raise RuntimeError("Could not construct QGIS validation layer")
    message, loaded = layer.loadNamedStyle(spec["qml"])
    if not loaded:
        raise RuntimeError(message)
    renderer = layer.renderer()
    raster = spec["geometry"] == "raster"
    opacity = renderer.opacity() if raster else layer.opacity()
    if renderer.type() != spec["renderer"]:
        raise RuntimeError(f"Expected {spec['renderer']}; loaded {renderer.type()}")
    if not math.isclose(opacity, spec["opacity"], abs_tol=1e-9):
        raise RuntimeError(f"Expected opacity {spec['opacity']}; loaded {opacity}")
    kind = renderer.type()
    if kind == "categorizedSymbol":
        count = len(renderer.categories())
    elif kind == "graduatedSymbol":
        count = len(renderer.ranges())
    elif kind == "RuleRenderer":
        count = len(renderer.rootRule().children())
    elif kind == "paletted":
        count = len(renderer.classes())
    elif kind == "singlebandpseudocolor":
        count = len(renderer.shader().rasterShaderFunction().colorRampItemList())
    else:
        count = None
    if count != spec["classes"]:
        raise RuntimeError(f"Expected {spec['classes']} classes; loaded {count}")
    if "font_marker_characters" in spec:
        if kind == "categorizedSymbol":
            categories = renderer.categories()
            symbols = [item.symbol() for item in categories]
        elif kind == "graduatedSymbol":
            ranges = renderer.ranges()
            symbols = [item.symbol() for item in ranges]
        elif kind == "RuleRenderer":
            symbols = [item.symbol() for item in renderer.rootRule().children()]
        else:
            symbols = [renderer.symbol()]
        actual = {
            symbol_layer.properties()["chr"]
            for symbol in symbols
            for symbol_layer in symbol.symbolLayers()
            if symbol_layer.layerType() == "FontMarker"
        }
        if actual != set(spec["font_marker_characters"]):
            raise RuntimeError("FontMarker glyphs changed after loading the style")
    if "labels_enabled" in spec and layer.labelsEnabled() != spec["labels_enabled"]:
        raise RuntimeError("Label activation changed after loading the style")
    if "expressions" in spec:
        verify_expressions(layer, spec["expressions"])
    result = {"ok": True, "renderer": kind, "classes": count, "opacity": opacity}
    if "pixels" in spec:
        result["pixels"] = verify_pixels(layer, spec)
    return result


def main():
    manifest, output = map(Path, sys.argv[1:])
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QgsApplication([], False)
    app.initQgis()
    try:
        specs = json.loads(manifest.read_text(encoding="utf-8"))
        results = []
        for spec in specs:
            try:
                result = verify(spec, manifest.parent)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc)}
            results.append({"id": spec["id"], **result})
        output.write_text(
            json.dumps(
                {"qgis_version": Qgis.QGIS_VERSION, "styles": results}, indent=2
            ),
            encoding="utf-8",
        )
    finally:
        app.exitQgis()


if __name__ == "__main__":
    main()
