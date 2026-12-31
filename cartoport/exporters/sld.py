"""Export OGC SLD 1.0 and SLD/SE 1.1."""

import json
import xml.etree.ElementTree as ET

from .. import models as m
from .common import (
    check_xml_characters,
    dash_array,
    font_mark_name,
    hash_marker,
    label_field,
    line_parts,
    named_layers,
    parts,
    stretch_stops,
    unsupported,
    where_filter,
    xml,
)


class Style:
    def __init__(self, version):
        self.se = version == "1.1.0"
        namespaces = {
            "xmlns": "http://www.opengis.net/sld",
            "xmlns:ogc": "http://www.opengis.net/ogc",
            "version": version,
        }
        if self.se:
            namespaces["xmlns:se"] = "http://www.opengis.net/se"
        self.root = ET.Element("StyledLayerDescriptor", namespaces)

    def element(self, parent, tag, content=None, *, schema="style", **attributes):
        prefix = (
            "se:"
            if schema == "style" and self.se
            else "ogc:"
            if schema == "filter"
            else ""
        )
        node = ET.SubElement(parent, prefix + tag, attributes)
        if content is not None:
            node.text = str(content)
        return node

    def parameter(self, node, key, value):
        tag = "SvgParameter" if self.se else "CssParameter"
        self.element(node, tag, value, name=key)

    def color(self, node, kind, color, opacity):
        self.parameter(node, kind, color.hex_rgb)
        self.parameter(node, kind + "-opacity", f"{color.alpha * opacity:.9g}")

    def stroke(self, node, line, opacity):
        if not line or line.style == "no":
            return
        stroke = self.element(node, "Stroke")
        self.color(stroke, "stroke", line.color, opacity)
        self.parameter(stroke, "stroke-width", f"{line.width_pt * 96 / 72:.9g}")
        if dash := dash_array(line):
            self.parameter(
                stroke, "stroke-dasharray", " ".join(f"{item:.9g}" for item in dash)
            )

    def fill(self, node, color, opacity):
        fill = self.element(node, "Fill")
        self.color(fill, "fill", color, opacity)
        return fill

    def hatch(self, node, fill, opacity):
        graphic = self.element(
            self.element(self.element(node, "Fill"), "GraphicFill"), "Graphic"
        )
        mark = self.element(graphic, "Mark")
        marks = {
            "horizontal": "shape://horline",
            "vertical": "shape://vertline",
            "f_diagonal": "shape://slash",
            "b_diagonal": "shape://backslash",
            "cross": "shape://plus",
            "diagonal_x": "shape://times",
        }
        self.element(mark, "WellKnownName", marks[fill.style])
        self.stroke(mark, m.Line(fill.color, 0.75), opacity)
        self.element(graphic, "Size", 8)

    def graphic(self, parent, marker, opacity):
        if isinstance(marker, m.VectorMarker):
            raise unsupported(
                "Composite vector marker export is available in QGIS styles",
                marker.kind,
            )
        graphic = self.element(parent, "Graphic")
        mark = self.element(graphic, "Mark")
        name = (
            font_mark_name(marker) if isinstance(marker, m.FontMarker) else marker.shape
        )
        self.element(mark, "WellKnownName", name)
        self.fill(mark, marker.color, opacity)
        self.stroke(mark, marker.outline, opacity)
        self.element(graphic, "Size", f"{marker.size_pt * 96 / 72:.9g}")
        self.element(graphic, "Rotation", marker.angle)
        return graphic

    def graphic_stroke(self, rule, marker, interval, opacity, offset=0, initial=0):
        line = self.element(rule, "LineSymbolizer")
        graphic_stroke = self.element(self.element(line, "Stroke"), "GraphicStroke")
        self.graphic(graphic_stroke, marker, opacity)
        if self.se:
            if initial:
                self.element(graphic_stroke, "InitialGap", f"{initial * 96 / 72:.9g}")
            self.element(graphic_stroke, "Gap", f"{interval * 96 / 72:.9g}")
            if offset:
                self.element(line, "PerpendicularOffset", f"{offset * 96 / 72:.9g}")

    def symbol(self, rule, symbol, opacity):
        for part in parts(symbol.layers):
            if isinstance(part, (m.Fill, m.LineFill, m.MarkerFill, m.GradientFill)):
                polygon = self.element(rule, "PolygonSymbolizer")
                if isinstance(part, m.GradientFill):
                    self.fill(polygon, part.ramp.stops[0].color, opacity)
                elif isinstance(part, m.Fill):
                    if part.style == "solid":
                        self.fill(polygon, part.color, opacity)
                    elif part.style != "no":
                        self.hatch(polygon, part, opacity)
                else:
                    if part.color and part.color.alpha:
                        self.fill(polygon, part.color, opacity)
                        polygon = self.element(rule, "PolygonSymbolizer")
                    if isinstance(part, m.LineFill):
                        stroke = next(iter(line_parts(part.line)), m.Line())
                        markers = (
                            m.Marker(
                                stroke.color,
                                part.separation_pt,
                                "shape://horline",
                                part.angle,
                                outline=stroke,
                            ),
                        )
                    else:
                        markers = parts((part.marker,))
                    for index, marker in enumerate(markers):
                        if index:
                            polygon = self.element(rule, "PolygonSymbolizer")
                        fill = self.element(polygon, "Fill")
                        self.graphic(self.element(fill, "GraphicFill"), marker, opacity)
                outlines = line_parts(part.outline)
                if outlines:
                    self.stroke(polygon, outlines[0], opacity)
                for outline in outlines[1:]:
                    self.stroke(
                        self.element(rule, "PolygonSymbolizer"), outline, opacity
                    )
            elif (
                isinstance(part, m.HashLine)
                and part.hash_symbol
                and symbol.type == "line"
            ):
                self.graphic_stroke(
                    rule,
                    hash_marker(part),
                    part.hash_interval_pt,
                    opacity,
                    part.offset_pt,
                )
            elif isinstance(part, m.Line):
                tag = "PolygonSymbolizer" if symbol.type == "fill" else "LineSymbolizer"
                self.stroke(self.element(rule, tag), part, opacity)
            elif isinstance(part, (m.Marker, m.FontMarker, m.VectorMarker)):
                self.graphic(self.element(rule, "PointSymbolizer"), part, opacity)
            elif isinstance(part, m.MarkerLine):
                for marker in parts((part.marker,)):
                    self.graphic_stroke(
                        rule,
                        marker,
                        part.interval_pt,
                        opacity,
                        part.offset_pt,
                        part.offset_along_line_pt,
                    )

    def comparison(self, node, operator, field, value):
        element = self.element(node, operator, schema="filter")
        self.element(element, "PropertyName", field, schema="filter")
        if value is not None:
            self.element(
                element,
                "Literal",
                str(value).lower() if isinstance(value, bool) else value,
                schema="filter",
            )

    def unique_filter(self, rule, fields, rows):
        filt = self.element(rule, "Filter", schema="filter")
        choices = self.element(filt, "Or", schema="filter") if len(rows) > 1 else filt
        for values in rows:
            node = (
                self.element(choices, "And", schema="filter")
                if len(fields) > 1
                else choices
            )
            for field, value in zip(fields, values):
                operator = "PropertyIsNull" if value is None else "PropertyIsEqualTo"
                self.comparison(node, operator, field, value)

    def rule(self, style, label):
        rule = self.element(style, "Rule")
        if label:
            self.element(rule, "Name", label)
        return rule

    def scales(self, rule, layer):
        if layer.scales.max_scale:
            self.element(rule, "MinScaleDenominator", layer.scales.max_scale)
        if layer.scales.min_scale:
            self.element(rule, "MaxScaleDenominator", layer.scales.min_scale)

    def vector(self, style, layer):
        renderer = layer.renderer
        if isinstance(renderer, m.SimpleRenderer):
            rule = self.rule(style, renderer.label)
            self.scales(rule, layer)
            self.symbol(rule, renderer.symbol, layer.opacity)
        elif isinstance(renderer, m.UniqueValueRenderer):
            for item in renderer.classes:
                if item.values:
                    rule = self.rule(style, item.label)
                    self.unique_filter(rule, renderer.fields, item.values)
                    self.scales(rule, layer)
                    self.symbol(rule, item.symbol, layer.opacity)
            if renderer.default_symbol:
                rule = self.rule(style, renderer.default_label)
                self.element(rule, "ElseFilter")
                self.scales(rule, layer)
                self.symbol(rule, renderer.default_symbol, layer.opacity)
        elif isinstance(renderer, m.ClassBreaksRenderer):
            for item in renderer.classes:
                rule = self.rule(style, item.label)
                filt = self.element(rule, "Filter", schema="filter")
                bounds = self.element(filt, "And", schema="filter")
                lower = (
                    "PropertyIsGreaterThan"
                    if not item.include_lower
                    else "PropertyIsGreaterThanOrEqualTo"
                )
                self.comparison(bounds, lower, renderer.field, item.lower)
                self.comparison(
                    bounds,
                    "PropertyIsLessThanOrEqualTo"
                    if item.include_upper
                    else "PropertyIsLessThan",
                    renderer.field,
                    item.upper,
                )
                self.scales(rule, layer)
                self.symbol(rule, item.symbol, layer.opacity)
        elif renderer is not None:
            raise unsupported("No supported vector renderer", "renderer")

    def filter_expression(self, parent, condition):
        operator, *operands = condition
        logical = {"&&": "And", "||": "Or", "!": "Not"}
        if operator in logical:
            node = self.element(parent, logical[operator], schema="filter")
            for child in operands:
                self.filter_expression(node, child)
            return
        field, value = operands
        if value is None:
            if operator == "!=":
                parent = self.element(parent, "Not", schema="filter")
            self.comparison(parent, "PropertyIsNull", field, None)
            return
        comparisons = {
            "==": "EqualTo",
            "!=": "NotEqualTo",
            ">": "GreaterThan",
            ">=": "GreaterThanOrEqualTo",
            "<": "LessThan",
            "<=": "LessThanOrEqualTo",
        }
        self.comparison(parent, "PropertyIs" + comparisons[operator], field, value)

    def labels(self, user, layer):
        if not layer.labels_enabled:
            return
        block = None
        for label in layer.labels:
            field = label_field(label.expression)
            if not label.enabled or not field:
                continue
            if block is None:
                block = self.element(user, "FeatureTypeStyle")
            rule = self.rule(block, label.name)
            if label.where:
                self.filter_expression(
                    self.element(rule, "Filter", schema="filter"),
                    where_filter(label.where),
                )
            self.scales(rule, layer)
            symbol = self.element(rule, "TextSymbolizer")
            self.element(
                self.element(symbol, "Label"), "PropertyName", field, schema="filter"
            )
            font = self.element(symbol, "Font")
            if label.font_family:
                self.parameter(font, "font-family", label.font_family)
            self.parameter(font, "font-size", (label.size_pt or 10) * 96 / 72)
            if label.bold:
                self.parameter(font, "font-weight", "bold")
            self.fill(symbol, label.color or m.BLACK, layer.opacity)

    def raster(self, style, layer):
        renderer = layer.renderer
        if renderer is None:
            raise unsupported("No supported raster renderer", "colorizer")
        rule = self.rule(style, "")
        self.scales(rule, layer)
        raster = self.element(rule, "RasterSymbolizer")
        self.element(raster, "Opacity", layer.opacity)
        if renderer.nodata_color is not None:
            raster.append(
                ET.ProcessingInstruction(
                    "cartoport-nodata",
                    json.dumps(
                        [
                            renderer.nodata_color.hex_rgb,
                            renderer.nodata_color.alpha,
                        ]
                    ),
                )
            )
        channels = self.element(raster, "ChannelSelection")
        if isinstance(renderer, m.RasterRgbRenderer):
            for name, band in (
                ("RedChannel", renderer.red_band),
                ("GreenChannel", renderer.green_band),
                ("BlueChannel", renderer.blue_band),
            ):
                self.element(self.element(channels, name), "SourceChannelName", band)
            return
        self.element(
            self.element(channels, "GrayChannel"), "SourceChannelName", renderer.band
        )
        if isinstance(renderer, m.RasterStretchRenderer):
            mode, classes = "ramp", stretch_stops(renderer)
        elif isinstance(renderer, m.RasterUniqueValueRenderer):
            mode, classes = "values", renderer.classes
        else:
            mode, classes = "intervals", renderer.classes
        if not classes and not (
            self.se and mode == "intervals" and renderer.overflow_color
        ):
            raise unsupported("Color map is empty", "raster classes")
        classes = sorted(classes, key=lambda item: item.value)
        if self.se:
            self.se_colormap(self.element(raster, "ColorMap"), mode, classes, renderer)
        else:
            colormap = self.element(raster, "ColorMap")
            if mode != "ramp":
                colormap.set("type", mode)
            if mode == "intervals":
                if (
                    renderer.minimum is None
                    or renderer.thresholds_belong_to != "preceding"
                ):
                    raise unsupported(
                        "SLD 1.0 cannot preserve unbounded or succeeding intervals",
                        "ColorMap",
                    )
                colormap.append(
                    ET.ProcessingInstruction("cartoport-bounds", str(renderer.minimum))
                )
            for item in classes:
                self.element(
                    colormap,
                    "ColorMapEntry",
                    color=item.color.hex_rgb,
                    quantity=str(item.value),
                    opacity=str(item.color.alpha),
                    label=item.label,
                )

    def se_colormap(self, colormap, mode, classes, renderer):
        labels = [item.label for item in classes]
        if any(labels):
            check_xml_characters(labels)
            colormap.append(
                ET.ProcessingInstruction(
                    "cartoport-labels", json.dumps(labels).replace("?", "\\u003f")
                )
            )
        alphas = [item.color.alpha for item in classes]
        if mode == "intervals" and renderer.overflow_color is not None:
            alphas.append(renderer.overflow_color.alpha)
        colormap.append(
            ET.ProcessingInstruction(
                "cartoport-alpha",
                json.dumps(
                    alphas,
                    allow_nan=False,
                ),
            )
        )
        if mode == "ramp":
            fn = self.element(
                colormap, "Interpolate", method="color", fallbackValue="#000000"
            )
        elif mode == "intervals":
            if renderer.minimum is not None:
                colormap.append(
                    ET.ProcessingInstruction("cartoport-bounds", str(renderer.minimum))
                )
            fn = self.element(
                colormap,
                "Categorize",
                thresholdsBelongTo=renderer.thresholds_belong_to,
                fallbackValue="#000000",
            )
        else:
            fn = self.element(colormap, "Recode", fallbackValue="#000000")
        self.element(fn, "LookupValue", "Rasterdata")
        for index, item in enumerate(classes):
            if mode == "ramp":
                point = self.element(fn, "InterpolationPoint")
                self.element(point, "Data", item.value)
                self.element(point, "Value", item.color.hex_rgb)
            elif mode == "intervals":
                if index:
                    self.element(fn, "Threshold", classes[index - 1].value)
                self.element(fn, "Value", item.color.hex_rgb)
            else:
                point = self.element(fn, "MapItem")
                self.element(point, "Data", item.value)
                self.element(point, "Value", item.color.hex_rgb)
        if mode == "intervals":
            if classes:
                self.element(fn, "Threshold", classes[-1].value)
            self.element(
                fn, "Value", (renderer.overflow_color or classes[-1].color).hex_rgb
            )

    def layer(self, layer):
        named = self.element(self.root, "NamedLayer", schema="sld")
        self.element(named, "Name", layer.name)
        user = self.element(named, "UserStyle", schema="sld")
        if isinstance(layer, m.FeatureLayer):
            if layer.renderer is not None:
                self.vector(self.element(user, "FeatureTypeStyle"), layer)
            self.labels(user, layer)
        elif isinstance(layer, m.RasterLayer):
            self.raster(
                self.element(user, "CoverageStyle" if self.se else "FeatureTypeStyle"),
                layer,
            )
        else:
            raise unsupported("Unsupported SLD layer type", type(layer).__name__)


def to_sld(document: m.LayerDocument | m.Layer, *, version: str = "1.0.0") -> str:
    """Return SLD 1.0.0 or SLD/SE 1.1.0 XML."""
    version = {"1.0": "1.0.0", "1.1": "1.1.0"}.get(version, version)
    if version not in {"1.0.0", "1.1.0"}:
        raise ValueError("SLD version must be 1.0.0 or 1.1.0")
    sld = Style(version)
    layers = tuple(layer for _, layer in named_layers(document))
    if not layers:
        raise unsupported(
            "SLD requires at least one feature or raster layer", "SLD layer count"
        )
    for layer in layers:
        sld.layer(layer)
    return xml(sld.root)
