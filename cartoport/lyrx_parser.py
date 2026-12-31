"""ArcGIS Pro CIM JSON reader."""

import colorsys
import json
import math
import re
from pathlib import Path

from . import models as m
from .cim_geometry import marker_path
from .exceptions import LyrFormatError, UnsupportedLyrFeatureError

# Recognized metadata types whose contents do not affect the supported styles.
METADATA_TYPES = frozenset(
    [
        "TimeInstant",
        "TimeExtent",
        "CIM3DLayerProperties",
        "CIMAGSServiceConnection",
        "CIMBookmark",
        "CIMCGAAttribute",
        "CIMClippingPath",
        "CIMDatumTransform",
        "CIMDisplayFilter",
        "CIMFeatureExtrusion",
        "CIMFeatureTemplate",
        "CIMGeometricEffectAddControlPoints",
        "CIMIlluminationProperties",
        "CIMInternetServerConnection",
        "CIMLayerScaleVisibilityOptions",
        "CIMMap",
        "CIMMapDocument",
        "CIMMapElevationSurface",
        "CIMMaplexGeneralPlacementProperties",
        "CIMMaplexKeyNumberGroup",
        "CIMMapTimeDisplay",
        "CIMPopupFieldDescription",
        "CIMPopupInfo",
        "CIMPopupLayout",
        "CIMPrimitiveOverride",
        "CIMSnappingProperties",
        "CIMStringMap",
        "CIMTableMediaInfo",
        "CIMVectorTileDataConnection",
        "CIMViewCamera",
        "CIMDefinitionFilter",
        "CIMSymbolLayerDrawing",
        "CIMSymbolLayerIdentifier",
        "CIMExpressionInfo",
        "CIMChart",
        "CIMChartAxis",
        "CIMChartBarSeries",
        "CIMChartFillSymbolProperties",
        "CIMChartGeneralProperties",
        "CIMChartLegend",
        "CIMChartLineSymbolProperties",
        "CIMChartTextProperties",
        "PropertySet",
        "CIMElevationSurfaceLayer",
        "CIMBinaryReference",
        "CIMLayerElevationSurface",
        "CIMFeatureTable",
        "CIMRasterTable",
        "CIMFieldDescription",
        "CIMNumericFormat",
        "CIMRowTemplate",
        "CIMMaplexLabelPlacementProperties",
        "CIMMaplexLabelStackingProperties",
        "CIMMaplexStackingSeparator",
        "CIMMaplexOffsetAlongLineProperties",
        "CIMMaplexExternalZonePriorities",
        "CIMMaplexInternalZonePriorities",
        "CIMMaplexRotationProperties",
        "CIMMaplexStrategyPriorities",
        "CIMStandardLabelPlacementProperties",
        "CIMStandardLineLabelPosition",
        "CIMStandardLineLabelPriorities",
        "CIMStandardPointPlacementPriorities",
        "CIMSimpleLineCallout",
        "CIM3DSymbolProperties",
        "CIMRandomHSVColorRamp",
        "CIMICCColorSpace",
        "CIMSpatialReference",
        "SpatialReference",
        "Envelope",
        "CIMEnvelope",
        "CIMRasterStretchStats",
        "CIMRasterStretchClass",
        "StatsHistogram",
        "CIMUniqueValueRendererAuthoringInfo",
        "CIMClassBreaksRendererAuthoringInfo",
        "CIMFixedColorRamp",
    ]
)
SUPPORTED_TYPES = frozenset(
    [
        "CIMLayerDocument",
        "CIMFeatureLayer",
        "CIMFeatureDatasetDataConnection",
        "CIMTiledServiceLayer",
        "CIMVectorTileLayer",
        "CIMDictionaryRenderer",
        "CIMProceduralSymbolLayer",
        "CIMglTFMarker3D",
        "CIMHatchFill",
        "CIMMarkerPlacementInsidePolygon",
        "CIMPolarContinuousColorRamp",
        "CIMRasterLayer",
        "CIMGroupLayer",
        "CIMStandardDataConnection",
        "CIMRasterDataConnection",
        "CIMSimpleRenderer",
        "CIMUniqueValueRenderer",
        "CIMClassBreaksRenderer",
        "CIMUniqueValueGroup",
        "CIMUniqueValueClass",
        "CIMUniqueValue",
        "CIMClassBreak",
        "CIMLabelClass",
        "CIMSymbolReference",
        "CIMTextSymbol",
        "CIMPointSymbol",
        "CIMLineSymbol",
        "CIMPolygonSymbol",
        "CIMSolidStroke",
        "CIMGeometricEffectDashes",
        "CIMMarkerPlacementAlongLineSameSize",
        "CIMSolidFill",
        "CIMVectorMarker",
        "CIMCharacterMarker",
        "CIMRotationVisualVariable",
        "CIMVisualVariableInfo",
        "CIMMarkerGraphic",
        "CIMRGBColor",
        "CIMHSVColor",
        "CIMHSLColor",
        "CIMCMYKColor",
        "CIMGrayColor",
        "CIMLABColor",
        "CIMLabColor",
        "CIMLinearContinuousColorRamp",
        "CIMAlgorithmicColorRamp",
        "CIMMultipartColorRamp",
        "CIMRasterStretchColorizer",
        "CIMRasterClassifyColorizer",
        "CIMRasterUniqueValueColorizer",
        "CIMRasterRGBColorizer",
        "CIMRasterClassBreak",
        "CIMRasterUniqueValueGroup",
        "CIMRasterUniqueValueClass",
    ]
)
GEOMETRIES = {
    "CIMPointSymbol": "marker",
    "CIMLineSymbol": "line",
    "CIMPolygonSymbol": "fill",
}
COLOR_MODELS = {
    "CIMRGBColor": ("RGB", 3),
    "CIMHSVColor": ("HSV", 3),
    "CIMHSLColor": ("HSL", 3),
    "CIMCMYKColor": ("CMYK", 4),
    "CIMGrayColor": ("Gray", 1),
    "CIMLabColor": ("Lab", 3),
    "CIMLABColor": ("Lab", 3),
}


MAX_DEPTH = 64
MAX_LAYERS = 10_000


def _number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


class CimReader:
    def __init__(self, strict, version):
        self.strict = strict
        self.version = version
        self.warnings = []

    def error(self, message, path, *, unsupported=False):
        exception = UnsupportedLyrFeatureError if unsupported else LyrFormatError
        return exception(
            message, stream_name="CIM JSON", version=self.version, feature=path
        )

    def check_types(self, value):
        pending = [(value, "$")]
        while pending:
            node, path = pending.pop()
            if isinstance(node, dict):
                kind = node.get("type")
                if kind is not None and not isinstance(kind, str):
                    raise self.error("CIM type must be a string", path + ".type")
                if kind and kind not in SUPPORTED_TYPES and kind not in METADATA_TYPES:
                    message = f"Unknown CIM type at {path}: {kind}"
                    if self.strict:
                        raise self.error(message, kind, unsupported=True)
                    self.warnings.append(message)
                pending.extend((child, f"{path}.{key}") for key, child in node.items())
            elif isinstance(node, list):
                pending.extend(
                    (child, f"{path}[{index}]") for index, child in enumerate(node)
                )

    def color(self, node):
        kind = node.get("type")
        if kind not in COLOR_MODELS:
            raise self.error("Unsupported color", kind, unsupported=True)
        model, count = COLOR_MODELS[kind]
        values = node["values"]
        if len(values) not in (count, count + 1):
            raise self.error("Incorrect color component count", kind)
        channels = tuple(_number(v) for v in values[:count])
        alpha = _number(values[-1]) / 100 if len(values) > count else 1
        if not all(map(math.isfinite, (*channels, alpha))) or not 0 <= alpha <= 1:
            raise self.error("Invalid CIM color component", kind)
        if model == "HSL":
            h, saturation, lightness = channels
            rgb = colorsys.hls_to_rgb(h / 360, lightness / 100, saturation / 100)
            return m.Color("RGB", tuple(value * 255 for value in rgb), alpha)
        return m.Color(model, channels, alpha)

    def optional_color(self, node):
        return self.color(node) if node else None

    def symbol(self, node):
        node = node.get("symbol", node)
        kind = node.get("type")
        if kind not in GEOMETRIES:
            raise self.error("Unsupported symbol", kind, unsupported=True)
        elements = []
        for item in node.get("symbolLayers", []):
            if not item.get("enable", True):
                continue
            layer_type = item.get("type")
            if layer_type == "CIMSolidFill":
                elements.append(m.Fill(self.color(item["color"])))
            elif layer_type == "CIMSolidStroke":
                dashes = next(
                    (
                        effect.get("dashTemplate", ())
                        for effect in item.get("effects", ())
                        if effect.get("type") == "CIMGeometricEffectDashes"
                    ),
                    (),
                )
                pattern = tuple(value for raw in dashes if (value := _number(raw)) > 0)
                elements.append(
                    m.Line(
                        self.color(item["color"]),
                        _number(item.get("width", 1)),
                        "dash" if pattern else "solid",
                        pattern,
                    )
                )
            elif layer_type in ("CIMVectorMarker", "CIMCharacterMarker"):
                marker = (
                    self.marker(item)
                    if layer_type == "CIMVectorMarker"
                    else self.character_marker(item)
                )
                placement = item.get("markerPlacement", {})
                if (
                    kind == "CIMLineSymbol"
                    and placement.get("type") == "CIMMarkerPlacementAlongLineSameSize"
                ):
                    template = tuple(
                        value
                        for raw in placement.get("placementTemplate", ())
                        if (value := _number(raw)) > 0
                    )
                    marker = m.MarkerLine(
                        marker,
                        sum(template) or 10,
                        template if len(template) > 1 else (),
                        offset_along_line_pt=_number(
                            placement.get("offsetAlongLine", 0)
                        ),
                        offset_pt=_number(placement.get("offset", 0)),
                        angle_to_line=bool(placement.get("angleToLine", True)),
                    )
                elif (
                    kind == "CIMPolygonSymbol"
                    and placement.get("type") == "CIMMarkerPlacementInsidePolygon"
                ):
                    step = tuple(
                        _number(placement.get(key, 10)) for key in ("stepX", "stepY")
                    )
                    if min(step) <= 0:
                        raise self.error("Invalid marker fill spacing", layer_type)
                    marker = m.MarkerFill(
                        marker,
                        style="random"
                        if placement.get("gridType") == "Random"
                        else "grid",
                        offset_pt=tuple(
                            _number(placement.get(key, 0))
                            for key in ("offsetX", "offsetY")
                        ),
                        separation_pt=step,
                    )
                elements.append(marker)
            elif layer_type in {"CIMProceduralSymbolLayer", "CIMglTFMarker3D"}:
                self.warnings.append(f"{layer_type} omitted from the 2D symbol")
            elif layer_type == "CIMHatchFill":
                line = self.symbol(item["lineSymbol"])
                elements.append(
                    m.LineFill(
                        m.MultiLayer(line.layers, "line"),
                        angle=_number(item.get("rotation", 0)),
                        separation_pt=_number(item["separation"]),
                    )
                )
            elif self.strict:
                raise self.error(
                    "Unsupported symbol layer", layer_type, unsupported=True
                )
        if kind in ("CIMPolygonSymbol", "CIMLineSymbol"):
            # The order of CIM symbol layers is top to bottom.
            elements.reverse()
        return m.Symbol(GEOMETRIES[kind], tuple(elements))

    def marker(self, node):
        graphics = node.get("markerGraphics", [])
        if len(graphics) != 1:
            return self.vector_marker(node, graphics)
        graphic = graphics[0]
        geometry = graphic.get("geometry", {})
        rings = geometry.get("rings", [])
        curves = geometry.get("curveRings", [])
        shape = None
        if len(rings) == 1 and len(rings[0]) == 5 and rings[0][0] == rings[0][-1]:
            points = {tuple(point[:2]) for point in rings[0][:-1]}
            x, y = zip(*points)
            if len(points) == 4 and len(set(x)) == len(set(y)) == 2:
                shape = "square"
        if len(curves) == 1 and len(curves[0]) == 2 and isinstance(curves[0][1], dict):
            initial, segment = curves[0]
            arc = segment.get("a", [])
            if (
                len(arc) == 4
                and arc[0] == initial
                and arc[1] != initial
                and arc[2:] in ([0, 1], [0, 0])
            ):
                shape = "circle"
        if shape is None:
            return self.vector_marker(node, graphics)
        symbol = self.symbol(graphic["symbol"])
        fill = next(
            (item.color for item in symbol.layers if isinstance(item, m.Fill)), None
        )
        stroke = next(
            (item for item in symbol.layers if isinstance(item, m.Line)), None
        )
        return m.Marker(
            fill or m.Color("RGB", (0, 0, 0), 0),
            _number(node.get("size", 4)),
            shape,
            _number(node.get("rotation", 0)),
            stroke,
        )

    def vector_marker(self, node, graphics):
        elements = []
        coordinates = []
        for graphic in graphics:
            path, closed, points = marker_path(graphic["geometry"])
            elements.append(
                m.MarkerGraphic(path, self.symbol(graphic["symbol"]), closed)
            )
            coordinates.extend(points)
        if not coordinates:
            raise self.error("Empty vector marker", "CIMVectorMarker")
        xs, ys = zip(*coordinates)
        left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
        if (frame := node.get("frame")) and node.get("respectFrame", True):
            left, top, right, bottom = (
                _number(frame["xmin"]),
                -_number(frame["ymax"]),
                _number(frame["xmax"]),
                -_number(frame["ymin"]),
            )
        width, height = right - left, bottom - top
        span = max(width, height)
        size = _number(node.get("size", 4))
        if min(width, height) < 0 or not 0 < span < math.inf or size <= 0:
            raise self.error("Invalid vector marker size or frame", "CIMVectorMarker")
        # Use a square viewport so size is the longest frame dimension.
        center_x, center_y = (left + right) / 2, (top + bottom) / 2
        anchor = node.get("anchorPoint", {})
        dx, dy = _number(anchor.get("x", 0)), -_number(anchor.get("y", 0))
        if node.get("anchorPointUnits") != "Absolute":
            dx, dy = dx * width, dy * height
        offset = -dx * size / span, -dy * size / span
        if not all(map(math.isfinite, (*offset, center_x, center_y))):
            raise self.error("Invalid vector marker placement", "CIMVectorMarker")
        return m.VectorMarker(
            tuple(elements),
            (center_x - span / 2, center_y - span / 2, span, span),
            size,
            _number(node.get("rotation", 0)),
            offset,
        )

    def character_marker(self, node):
        index = node["characterIndex"]
        if (
            type(index) is not int
            or not 0 <= index <= 0x10FFFF
            or 0xD800 <= index <= 0xDFFF
        ):
            raise self.error(
                "Invalid character marker code point", "CIMCharacterMarker"
            )
        symbol = self.symbol(node["symbol"])
        fill = next(
            (item.color for item in symbol.layers if isinstance(item, m.Fill)),
            m.Color("RGB", (0, 0, 0), 0),
        )
        stroke = next(
            (item for item in symbol.layers if isinstance(item, m.Line)), None
        )
        anchor = (
            node.get("anchorPoint", {})
            if node.get("anchorPointUnits") == "Absolute"
            else {}
        )
        return m.FontMarker(
            chr(index),
            node["fontFamilyName"],
            node.get("fontStyleName", "Regular"),
            fill,
            _number(node.get("size", 4)),
            _number(node.get("rotation", 0)),
            (_number(anchor.get("x", 0)), _number(anchor.get("y", 0))),
            stroke,
            (_number(node.get("scaleX", 1)), 1),
        )

    @staticmethod
    def rotation(node):
        for variable in node.get("visualVariables", []):
            if variable.get("type") == "CIMRotationVisualVariable":
                info = variable.get("visualVariableInfoZ") or {}
                expression = (info.get("valueExpressionInfo") or {}).get(
                    "expression", ""
                )
                if not expression and info.get("fieldName"):
                    expression = "$feature." + info["fieldName"]
                return expression, variable.get("rotationTypeZ", "Arithmetic")
        return "", "Arithmetic"

    def renderer(self, node):
        kind = node.get("type")
        if kind == "CIMSimpleRenderer":
            return m.SimpleRenderer(self.symbol(node["symbol"]), node.get("label", ""))
        if kind == "CIMUniqueValueRenderer":
            fields = tuple(node["fields"])
            classes = tuple(
                m.UniqueValueClass(
                    tuple(tuple(entry["fieldValues"]) for entry in item["values"]),
                    item.get("label", ""),
                    self.symbol(item["symbol"]),
                    group.get("heading", ""),
                    item.get("description", ""),
                )
                for group in node.get("groups", [])
                for item in group.get("classes", [])
                if item.get("visible", True)
            )
            if not fields or any(
                len(values) != len(fields) for item in classes for values in item.values
            ):
                raise self.error("Unique-value class and fields differ in arity", kind)
            default = (
                self.symbol(node["defaultSymbol"])
                if node.get("useDefaultSymbol", node.get("isDefaultSymbolVisible"))
                and node.get("defaultSymbol")
                else None
            )
            return m.UniqueValueRenderer(
                fields, classes, default, node.get("defaultLabel", "")
            )
        if kind == "CIMClassBreaksRenderer":
            lower = _number(node["minimumBreak"])
            classes = []
            for item in node.get("breaks", []):
                upper = _number(item["upperBound"])
                if upper < lower:
                    raise self.error("Unordered class breaks", kind)
                classes.append(
                    m.ClassBreak(
                        lower,
                        upper,
                        item.get("label", ""),
                        self.symbol(item["symbol"]),
                        include_lower=not classes,
                    )
                )
                lower = upper
            if node.get("normalizationField") or node.get("normalizationType") not in (
                None,
                "Nothing",
                "None",
            ):
                raise self.error("Normalized class breaks", kind, unsupported=True)
            return m.ClassBreaksRenderer(node["field"], tuple(classes))
        if kind == "CIMDictionaryRenderer":
            self.warnings.append(
                "Dictionary renderer requires its external style; no renderer imported"
            )
            return None
        return self.unknown_role(kind, "renderer")

    def unknown_role(self, kind, role):
        message = f"Unsupported {role}: {kind}"
        if self.strict:
            raise self.error(message, kind or role, unsupported=True)
        self.warnings.append(message)

    def ramp(self, node):
        kind = node.get("type")
        if kind in {
            "CIMAlgorithmicColorRamp",
            "CIMLinearContinuousColorRamp",
            "CIMPolarContinuousColorRamp",
        }:
            return m.AlgorithmicColorRamp(
                (
                    m.ColorStop(0, self.color(node["fromColor"])),
                    m.ColorStop(1, self.color(node["toColor"])),
                ),
                node.get("primitiveName", node.get("name", "")),
            )
        if kind == "CIMMultipartColorRamp":
            parts = tuple(self.ramp(part) for part in node["colorRamps"])
            weights = node.get("weights") or [1] * len(parts)
            if len(parts) != len(weights) or not weights or min(weights) <= 0:
                raise self.error("Invalid multipart ramp weights", kind)
            total_weight = sum(weights)
            if not math.isfinite(total_weight):
                raise self.error("Non-finite multipart ramp weight sum", kind)
            stops = []
            start = 0.0
            for part, weight in zip(parts, weights):
                span = weight / total_weight
                for stop in part.stops:
                    offset = min(1, start + span * stop.offset)
                    if (
                        not stops
                        or stop.offset
                        or stops[-1].color.rgba != stop.color.rgba
                    ):
                        stops.append(m.ColorStop(offset, stop.color))
                start += span
            return m.MultiPartColorRamp(tuple(stops), node.get("name", ""), parts)
        raise self.error("Unsupported raster color ramp", kind, unsupported=True)

    def colorizer(self, node):
        kind = node.get("type")
        # CIM indices are zero-based and QGIS/SLD channel indices are one-based.
        band = int(node.get("bandIndex", 0)) + 1
        nodata = self.optional_color(node.get("noDataColor"))
        if kind == "CIMRasterStretchColorizer":
            bounds = self.stretch_bounds(node)
            ramp = self.ramp(node["colorRamp"]) if node.get("colorRamp") else None
            return m.RasterStretchRenderer(
                *bounds,
                ramp,
                band,
                nodata,
                bool(node.get("invert", node.get("invertColorRamp"))),
            )
        if kind == "CIMRasterClassifyColorizer":
            classes = tuple(
                self.raster_class(item, item["upperBound"])
                for item in node.get("classBreaks", [])
            )
            minimum = _number(node["minimumBreak"])
            if not classes or sorted([minimum, *(item.value for item in classes)]) != [
                minimum,
                *(item.value for item in classes),
            ]:
                raise self.error("Invalid raster class bounds", kind)
            if node.get("normalizationField") or node.get("useExclusionColor"):
                raise self.error(
                    "Raster normalization or exclusion", kind, unsupported=True
                )
            return m.RasterClassifyRenderer(
                minimum, classes, band, nodata, node.get("field", "")
            )
        if kind == "CIMRasterUniqueValueColorizer":
            entries = list(node.get("classes", []))
            for group in node.get("groups", []):
                entries.extend(group.get("classes", []))
            if node.get("useDefaultColor"):
                raise self.error(
                    "Raster unique value default color", kind, unsupported=True
                )
            classes = tuple(
                self.raster_class(item, value)
                for item in entries
                if item.get("visible", True)
                for value in (item["values"] if "values" in item else [item["value"]])
            )
            return m.RasterUniqueValueRenderer(classes, band, nodata)
        if kind == "CIMRasterRGBColorizer":
            indexes = tuple(
                int(node.get(key, index)) + 1
                for index, key in enumerate(
                    ("redBandIndex", "greenBandIndex", "blueBandIndex")
                )
            )
            return m.RasterRgbRenderer(*indexes, nodata)
        return self.unknown_role(kind, "colorizer")

    def stretch_bounds(self, node):
        stats = node.get("stretchStats") or node
        stretch = node.get("stretchType")
        if stretch not in (None, "MinimumMaximum", "MinimumMax"):
            raise self.error(
                f"Unsupported raster stretch {stretch}", node["type"], unsupported=True
            )
        if node.get("useCustomStretchMinMax") or (
            "customStretchMin" in node and "customStretchMax" in node
        ):
            bounds = (
                _number(node["customStretchMin"]),
                _number(node["customStretchMax"]),
            )
        elif "min" in stats and "max" in stats:
            bounds = _number(stats["min"]), _number(stats["max"])
        else:
            values = [_number(item["value"]) for item in node.get("stretchClasses", [])]
            if len(values) < 2:
                raise self.error(
                    "Missing raster stretch limits", node["type"], unsupported=True
                )
            bounds = min(values), max(values)
        if not all(map(math.isfinite, bounds)) or bounds[0] >= bounds[1]:
            raise self.error("Invalid raster stretch limits", node["type"])
        return bounds

    def raster_class(self, item, value):
        color = item.get("color")
        if color is None:
            symbol = self.symbol(item["symbol"])
            color = next(
                layer.color
                for layer in symbol.layers
                if isinstance(layer, (m.Fill, m.Line, m.Marker))
            )
        else:
            color = self.color(color)
        value = _number(value)
        if not math.isfinite(value):
            raise self.error(
                "Non-finite raster class value", item.get("type", "raster class")
            )
        return m.RasterClass(value, color, item.get("label", ""))

    def labels(self, items):
        result = []
        for item in items:
            text = item.get("textSymbol") or {}
            text = text.get("symbol", text)
            layers = (text.get("symbol") or {}).get("symbolLayers", [])
            color = next(
                (
                    part.get("color")
                    for part in layers
                    if part.get("type") == "CIMSolidFill"
                ),
                None,
            )
            result.append(
                m.LabelConfig(
                    item.get("name", ""),
                    item.get("expression", ""),
                    bool(item.get("visibility", False)),
                    text.get("fontFamilyName"),
                    text.get("height"),
                    self.optional_color(color),
                    "bold" in text.get("fontStyleName", "").lower(),
                    item.get("whereClause", ""),
                )
            )
        return tuple(result)

    def layer(self, node, resolve):
        kind = node.get("type")
        table = node.get("featureTable") or node.get("rasterTable") or {}
        connection = table.get("dataConnection") or node.get("dataConnection")
        source = None
        if connection:
            path = connection.get("workspaceConnectionString", "")
            source = m.DataSourceInfo(
                connection.get("workspaceFactory", ""),
                path.removeprefix("DATABASE="),
                connection.get("dataset", ""),
                path,
                table.get("shapeFieldName", ""),
                table.get("definitionExpression", ""),
            )
        extent = node.get("extent") or {}
        reference = (
            node.get("spatialReference")
            or table.get("spatialReference")
            or extent.get("spatialReference")
        )
        crs = (
            m.SpatialReferenceInfo(
                reference.get("wkt") or reference.get("wkt2", ""),
                reference.get("wkid"),
                reference.get("latestWkid"),
            )
            if reference
            else None
        )
        opacity = 1 - _number(node.get("transparency") or 0) / 100
        if not 0 <= opacity <= 1:
            raise self.error("Layer transparency outside 0–100", kind)
        common = {
            "name": node["name"],
            "visibility": bool(node.get("visibility", True)),
            "opacity": opacity,
            "scales": m.ScaleRange(
                _number(node.get("minScale") or 0), _number(node.get("maxScale") or 0)
            ),
            "datasource": source,
            "spatial_reference": crs,
            "extent": tuple(
                _number(extent[key]) for key in ("xmin", "ymin", "xmax", "ymax")
            )
            if extent
            else None,
            "uri": node.get("uRI", ""),
        }
        if kind == "CIMFeatureLayer":
            renderer = self.renderer(node["renderer"]) if node.get("renderer") else None
            labels = self.labels(node.get("labelClasses") or [])
            geometry = table.get("geometryType", node.get("geometryType", ""))
            if not geometry:
                symbol = getattr(renderer, "symbol", None)
                classes = getattr(renderer, "classes", ())
                geometry = (
                    symbol.type if symbol else classes[0].symbol.type if classes else ""
                )
            expression, rotation_type = self.rotation(node.get("renderer") or {})
            return m.FeatureLayer(
                **common,
                geometry_type=geometry,
                renderer=renderer,
                rotation_expression=expression,
                rotation_type=rotation_type,
                labels=labels,
                labels_enabled=bool(
                    node.get("labelVisibility", node.get("showLabels", False))
                ),
            )
        if kind in {"CIMTiledServiceLayer", "CIMVectorTileLayer"}:
            self.warnings.append(
                f"{node['name']}: service layer retained without a provider"
            )
            return m.RasterLayer(**common)
        if kind == "CIMRasterLayer":
            renderer = (
                self.colorizer(node["colorizer"]) if node.get("colorizer") else None
            )
            return m.RasterLayer(**common, renderer=renderer)
        if kind == "CIMGroupLayer":
            layers = tuple(
                layer
                for item in node.get("layers", [])
                if (layer := resolve(item)) is not None
            )
            return m.GroupLayer(**common, layers=layers)
        return self.unknown_role(kind, "layer")

    def document(self, root):
        if root.get("type") != "CIMLayerDocument":
            raise self.error(
                "Unsupported document root", root.get("type", "type"), unsupported=True
            )
        if not isinstance(self.version, str) or not re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+", self.version
        ):
            raise self.error("Invalid CIM document version", "version")
        if self.version.split(".", 1)[0] not in {"1", "2", "3"}:
            message = f"Unsupported CIM document version {self.version}"
            if self.strict:
                raise self.error(message, "version", unsupported=True)
            self.warnings.append(message)
        self.check_types(root)
        definitions = root.get("layerDefinitions", [])
        by_uri = {}
        unique_definitions = []
        for node in definitions:
            uri = node.get("uRI")
            if uri and uri in by_uri:
                message = f"Duplicate layer URI {uri}"
                if self.strict:
                    raise self.error(message, "layerDefinitions")
                self.warnings.append(message)
                continue
            if uri:
                by_uri[uri] = node
            unique_definitions.append(node)
        active = set()

        count = 0

        def resolve(ref):
            nonlocal count
            count += 1
            if count > MAX_LAYERS or len(active) >= MAX_DEPTH:
                raise self.error(
                    "Layer hierarchy exceeds the supported size or depth", "layers"
                )
            if isinstance(ref, dict):
                node = ref
            elif ref in by_uri:
                node = by_uri[ref]
            else:
                raise self.error(f"Unresolved layer URI {ref}", "layers")
            identity = id(node)
            if identity in active:
                raise self.error("Cycle in layer hierarchy", "layers")
            active.add(identity)
            try:
                return self.layer(node, resolve)
            finally:
                active.remove(identity)

        roots = root.get("layers", unique_definitions)
        layers = tuple(layer for item in roots if (layer := resolve(item)) is not None)
        return m.LayerDocument(
            layers, "lyrx", self.version, root.get("build"), tuple(self.warnings)
        )


def parse_lyrx(source: bytes | str | Path, *, strict=True) -> m.LayerDocument:
    """Read bytes or a filesystem path containing a CIM layer document."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()

    parser = CimReader(strict, None)
    try:
        root = json.loads(
            data.decode("utf-8-sig"), parse_constant=_number, parse_float=_number
        )
        parser.version = root.get("version")
        return parser.document(root)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LyrFormatError(
            "Invalid UTF-8 CIM JSON",
            stream_name="CIM JSON",
            offset=getattr(exc, "pos", getattr(exc, "start", None)),
            feature="JSON",
        ) from exc
    except (LyrFormatError, UnsupportedLyrFeatureError):
        raise
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
        StopIteration,
        RecursionError,
    ) as exc:
        raise parser.error(f"Malformed CIM document: {exc}", "CIM") from exc
