"""Prototype OGC SLD 1.0.0 and SLD/SE 1.1.0 parser."""

from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from . import models as m
from .exceptions import LyrFormatError, UnsupportedLyrFeatureError
from .exporters.geostyler import HATCHES
from .geostyler_parser import _label_where, _vector_renderer

PX_TO_PT = 72 / 96
HATCH_STYLES = {mark: style for style, mark in HATCHES.items()}
GEOMETRIES = {
    "PolygonSymbolizer": "fill",
    "LineSymbolizer": "line",
    "PointSymbolizer": "marker",
}
COMPARISON_OPS = {
    "PropertyIsEqualTo": "==",
    "PropertyIsNotEqualTo": "!=",
    "PropertyIsGreaterThan": ">",
    "PropertyIsGreaterThanOrEqualTo": ">=",
    "PropertyIsLessThan": "<",
    "PropertyIsLessThanOrEqualTo": "<=",
}
STYLE_NAMESPACES = {"http://www.opengis.net/sld", "http://www.opengis.net/se"}
FILTER_NAMESPACES = {"http://www.opengis.net/ogc", "http://www.opengis.net/fes/2.0"}


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if isinstance(tag, str) and tag.startswith("{") else tag


def _child(parent: ET.Element, *names: str) -> ET.Element | None:
    for node in parent:
        if _local(node.tag) in names:
            return node
    return None


def _children(parent: ET.Element, *names: str) -> list[ET.Element]:
    return [node for node in parent if _local(node.tag) in names]


def _text(node: ET.Element | None, default: str = "") -> str:
    if node is None:
        return default
    return "".join(node.itertext()).strip()


def _child_text(parent: ET.Element, *names: str, default: str = "") -> str:
    node = _child(parent, *names)
    return _text(node, default) if node is not None else default


def _number(value: str | float) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite number")
    return result


def _opacity(value: str | float) -> float:
    result = _number(value)
    if not 0 <= result <= 1:
        raise ValueError("Opacity must be between 0 and 1")
    return result


def _color(value: str, opacity: str | float = 1.0) -> m.Color:
    value = value.strip()
    if not re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", value):
        raise ValueError(f"Expected a hexadecimal color, got {value!r}")
    raw = value[1:]
    if len(raw) == 3:
        raw = "".join(channel * 2 for channel in raw)
    channels = bytes.fromhex(raw)
    alpha = channels[3] / 255 if len(channels) == 4 else 1.0
    return m.Color("RGB", tuple(channels[:3]), alpha * _opacity(opacity))


def _params(node: ET.Element | None) -> dict[str, str]:
    if node is None:
        return {}
    result: dict[str, str] = {}
    for child in _children(node, "CssParameter", "SvgParameter"):
        name = child.attrib.get("name")
        if name:
            result[name] = _text(child)
    return result


def _paint(params: dict[str, str], prefix: str) -> m.Color:
    return _color(
        params.get(prefix, "#000000"),
        params.get(f"{prefix}-opacity", "1"),
    )


def _stroke(node: ET.Element | None, *, offset: float = 0.0) -> m.Line | None:
    if node is None:
        return None
    params = _params(node)
    dash_raw = params.get("stroke-dasharray", "")
    pattern = tuple(
        val * PX_TO_PT
        for part in dash_raw.replace(",", " ").split()
        if (val := _number(part)) > 0
    )
    return m.Line(
        _paint(params, "stroke"),
        _number(params.get("stroke-width", "1")) * PX_TO_PT,
        "dash" if pattern else "solid",
        pattern,
        offset,
    )


def _mark(graphic: ET.Element) -> tuple[m.Marker | m.FontMarker, bool]:
    mark_el = _child(graphic, "Mark")
    if mark_el is None:
        raise UnsupportedLyrFeatureError(
            "Graphic without Mark is unsupported", feature="Graphic"
        )
    shape = _child_text(mark_el, "WellKnownName", default="circle") or "circle"
    fill_el = _child(mark_el, "Fill")
    stroke_el = _child(mark_el, "Stroke")
    color = _paint(_params(fill_el), "fill") if fill_el is not None else m.BLACK
    outline = _stroke(stroke_el)
    size_text = _child_text(graphic, "Size")
    size_pt = _number(size_text) * PX_TO_PT if size_text else 4.0
    rot_text = _child_text(graphic, "Rotation")
    angle = _number(rot_text) if rot_text else 0.0

    font_match = re.fullmatch(r"ttf://([^#]+)#0x([0-9A-Fa-f]+)", shape)
    if font_match:
        codepoint = int(font_match[2], 16)
        if 0xD800 <= codepoint <= 0xDFFF:
            raise ValueError("Invalid font marker code point")
        marker: m.Marker | m.FontMarker = m.FontMarker(
            chr(codepoint),
            font_match[1],
            color=color,
            size_pt=size_pt,
            angle=angle,
            outline=outline,
        )
    else:
        marker = m.Marker(
            color=color,
            size_pt=size_pt,
            shape=shape,
            angle=angle,
            outline=outline,
        )
    return marker, (fill_el is not None)


def _polygon_symbolizer(node: ET.Element) -> m.Fill | m.LineFill | m.MarkerFill:
    fill_el = _child(node, "Fill")
    stroke_el = _child(node, "Stroke")
    outline = _stroke(stroke_el)
    if fill_el is None:
        return m.Fill(m.Color("RGB", (0, 0, 0), 0.0), outline, "no")
    graphic_fill = _child(fill_el, "GraphicFill")
    if graphic_fill is None:
        color = _paint(_params(fill_el), "fill")
        return m.Fill(color, outline, "solid" if color.alpha else "no")
    graphic = _child(graphic_fill, "Graphic")
    if graphic is None:
        raise LyrFormatError(
            "GraphicFill missing Graphic element", feature="GraphicFill"
        )
    marker, mark_has_fill = _mark(graphic)
    shape = marker.shape if isinstance(marker, m.Marker) else ""
    size_text = _child_text(graphic, "Size")
    size_px = _number(size_text) if size_text else None
    if shape == "shape://horline" and (
        marker.angle != 0 or mark_has_fill or (size_px is not None and size_px != 8.0)
    ):
        return m.LineFill(
            marker.outline or m.Line(marker.color),
            marker.angle,
            separation_pt=marker.size_pt,
            outline=outline,
            color=None,
        )
    if shape in HATCH_STYLES:
        hatch_color = (
            marker.outline.color
            if (not mark_has_fill and marker.outline is not None)
            else marker.color
        )
        return m.Fill(hatch_color, outline, HATCH_STYLES[shape])
    return m.MarkerFill(
        marker,
        separation_pt=(marker.size_pt, marker.size_pt),
        outline=outline,
        color=None,
    )


def _line_symbolizer(node: ET.Element) -> m.Line | m.MarkerLine:
    offset_text = _child_text(node, "PerpendicularOffset")
    offset_pt = _number(offset_text) * PX_TO_PT if offset_text else 0.0
    stroke_el = _child(node, "Stroke")
    if stroke_el is None:
        return m.Line(offset_pt=offset_pt)
    graphic_stroke = _child(stroke_el, "GraphicStroke")
    if graphic_stroke is not None:
        graphic = _child(graphic_stroke, "Graphic")
        if graphic is None:
            raise LyrFormatError(
                "GraphicStroke missing Graphic element", feature="GraphicStroke"
            )
        marker, _ = _mark(graphic)
        gap_text = _child_text(graphic_stroke, "Gap")
        initial_text = _child_text(graphic_stroke, "InitialGap")
        interval_pt = _number(gap_text) * PX_TO_PT if gap_text else 10.0 * PX_TO_PT
        initial_pt = _number(initial_text) * PX_TO_PT if initial_text else 0.0
        return m.MarkerLine(
            marker,
            interval_pt,
            offset_along_line_pt=initial_pt,
            offset_pt=offset_pt,
        )
    line = _stroke(stroke_el, offset=offset_pt)
    return line if line is not None else m.Line(offset_pt=offset_pt)


def _point_symbolizer(node: ET.Element) -> m.Marker | m.FontMarker:
    graphic = _child(node, "Graphic")
    if graphic is None:
        raise LyrFormatError(
            "PointSymbolizer missing Graphic element", feature="Graphic"
        )
    marker, _ = _mark(graphic)
    return marker


def _literal(text: str) -> m.Scalar:
    if text == "true":
        return True
    if text == "false":
        return False
    if re.fullmatch(r"[+-]?0[0-9]+", text):
        return text
    if re.fullmatch(r"[+-]?[0-9]+", text):
        return int(text)
    if re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text
    ) or re.fullmatch(r"[+-]?(?:nan|inf(?:inity)?)", text, re.IGNORECASE):
        return _number(text)
    return text


def _filter_expr(node: ET.Element, warn) -> list:
    tag = _local(node.tag)
    if tag in ("And", "Or"):
        children = [
            _filter_expr(child, warn) for child in node if isinstance(child.tag, str)
        ]
        if not children:
            raise LyrFormatError(f"Empty {tag} filter element", feature="Filter")
        op = "&&" if tag == "And" else "||"
        return children[0] if len(children) == 1 else [op, *children]
    if tag == "Not":
        children = [child for child in node if isinstance(child.tag, str)]
        if len(children) != 1:
            raise LyrFormatError("Not filter must have 1 child", feature="Filter")
        expression = _filter_expr(children[0], warn)
        if expression[0] == "==" and expression[2] is None:
            return ["!=", expression[1], None]
        return ["!", expression]
    if tag == "PropertyIsNull":
        prop = _child_text(node, "PropertyName", "ValueReference")
        if not prop:
            raise LyrFormatError(
                "PropertyIsNull missing PropertyName", feature="Filter"
            )
        return ["==", prop, None]
    if tag in COMPARISON_OPS:
        if node.get("matchCase", "true") in {"false", "0"}:
            warn(
                "Case-insensitive comparisons are unsupported (matchCase=false)",
                "Filter",
            )
        prop = _child_text(node, "PropertyName", "ValueReference")
        lit_el = _child(node, "Literal")
        if not prop or lit_el is None:
            raise LyrFormatError(
                f"{tag} missing PropertyName or Literal", feature="Filter"
            )
        value = (
            lit_el.text or "" if tag == "PropertyIsEqualTo" else _literal(_text(lit_el))
        )
        return [COMPARISON_OPS[tag], prop, value]
    if tag == "PropertyIsBetween":
        prop = _child_text(node, "PropertyName", "ValueReference")
        lower_el = _child(node, "LowerBoundary")
        upper_el = _child(node, "UpperBoundary")
        if not prop or lower_el is None or upper_el is None:
            raise LyrFormatError("PropertyIsBetween incomplete", feature="Filter")
        low_val = _literal(_text(_child(lower_el, "Literal") or lower_el))
        high_val = _literal(_text(_child(upper_el, "Literal") or upper_el))
        return ["&&", [">=", prop, low_val], ["<=", prop, high_val]]
    raise UnsupportedLyrFeatureError(f"Unsupported filter operator {tag}", feature=tag)


def _rule_filter(rule: ET.Element, warn) -> tuple[list | None, bool]:
    filters = _children(rule, "Filter", "ElseFilter")
    if len(filters) > 1:
        raise LyrFormatError(
            "Rule has multiple Filter or ElseFilter elements", feature="Filter"
        )
    if not filters:
        return None, False
    (filt,) = filters
    if _local(filt.tag) == "ElseFilter":
        if filt.tag[1:].partition("}")[0] not in STYLE_NAMESPACES:
            raise LyrFormatError("Invalid ElseFilter namespace", feature="Filter")
        return None, True
    for node in filt.iter():
        if (
            isinstance(node.tag, str)
            and node.tag[1:].partition("}")[0] not in FILTER_NAMESPACES
        ):
            raise LyrFormatError(
                "Invalid namespace inside rule Filter", feature="Filter"
            )
    children = [child for child in filt if isinstance(child.tag, str)]
    if not children:
        raise LyrFormatError("Empty rule filter", feature="Filter")
    if len(children) != 1:
        raise LyrFormatError(
            "Filter must contain exactly one root expression", feature="Filter"
        )
    return _filter_expr(children[0], warn), False


def _text_symbolizer(
    node: ET.Element, name: str, condition: list | None
) -> m.LabelConfig:
    label_el = _child(node, "Label")
    expression = ""
    if label_el is not None:
        prop = _child(label_el, "PropertyName", "ValueReference")
        expression = f"[{_text(prop)}]" if prop is not None else _text(label_el)
    font_params = _params(_child(node, "Font"))
    fill_params = _params(_child(node, "Fill"))
    size_text = font_params.get("font-size")
    return m.LabelConfig(
        name=name,
        expression=expression,
        enabled=True,
        font_family=font_params.get("font-family"),
        size_pt=_number(size_text) * PX_TO_PT if size_text else None,
        color=_paint(fill_params, "fill") if fill_params else None,
        bold=font_params.get("font-weight", "").lower() == "bold",
        where=_label_where(condition) if condition is not None else "",
    )


def _band(channel: ET.Element) -> int:
    name = _child_text(channel, "SourceChannelName")
    value = int(name)
    if value < 1:
        raise ValueError("Raster channels must be positive")
    return value


def _raster_metadata(node, key, default=None):
    prefix = f"cartoport-{key} "
    for child in node:
        if child.tag is ET.ProcessingInstruction and child.text.startswith(prefix):
            return json.loads(
                child.text[len(prefix) :], parse_constant=_number, parse_float=_number
            )
    return default


def _raster_colors(node, colors):
    alpha = _raster_metadata(node, "alpha")
    if alpha is None:
        return colors
    if len(alpha) != len(colors):
        raise ValueError("Raster alpha count does not match the color map")
    return [
        replace(color, alpha=_opacity(value)) for color, value in zip(colors, alpha)
    ]


def _raster_labels(node, defaults):
    labels = _raster_metadata(node, "labels", defaults)
    if len(labels) != len(defaults) or not all(
        isinstance(label, str) for label in labels
    ):
        raise ValueError("Invalid raster color map labels")
    return labels


def _raster_symbolizer(node: ET.Element) -> tuple[m.RasterRenderer, float]:
    opacity_text = _child_text(node, "Opacity")
    opacity = _opacity(opacity_text) if opacity_text else 1.0
    nodata_spec = _raster_metadata(node, "nodata")
    nodata = _color(*nodata_spec) if nodata_spec is not None else None
    channels_el = _child(node, "ChannelSelection")
    band = 1
    if channels_el is not None:
        red = _child(channels_el, "RedChannel")
        green = _child(channels_el, "GreenChannel")
        blue = _child(channels_el, "BlueChannel")
        gray = _child(channels_el, "GrayChannel")
        if red is not None and green is not None and blue is not None:
            return m.RasterRgbRenderer(
                _band(red), _band(green), _band(blue), nodata
            ), opacity
        if gray is not None:
            band = _band(gray)
        elif any(c is not None for c in (red, green, blue)):
            raise UnsupportedLyrFeatureError(
                "Incomplete RGB ChannelSelection", feature="ChannelSelection"
            )

    cmap = _child(node, "ColorMap")
    if cmap is None:
        return m.RasterStretchRenderer(
            0.0, 255.0, band=band, nodata_color=nodata
        ), opacity

    # SLD/SE 1.1.0 functions
    interpolate = _child(cmap, "Interpolate")
    if interpolate is not None:
        points = []
        for pt in _children(interpolate, "InterpolationPoint"):
            val = _number(_child_text(pt, "Data"))
            col = _color(_child_text(pt, "Value"))
            points.append((val, col))
        colors = _raster_colors(cmap, [color for _, color in points])
        points = sorted(
            ((value, color) for (value, _), color in zip(points, colors)),
            key=lambda point: point[0],
        )
        if not points:
            raise ValueError("Empty Interpolate ColorMap")
        minimum, maximum = points[0][0], points[-1][0]
        span = _number(maximum - minimum)
        ramp = m.ColorRamp(
            tuple(
                m.ColorStop(_number((val - minimum) / span) if span else 0.0, col)
                for val, col in points
            )
        )
        return m.RasterStretchRenderer(
            minimum, maximum, ramp, band=band, nodata_color=nodata
        ), opacity

    categorize = _child(cmap, "Categorize")
    if categorize is not None:
        values = [_color(_text(el)) for el in _children(categorize, "Value")]
        thresholds = [_number(_text(el)) for el in _children(categorize, "Threshold")]
        if not values:
            raise ValueError("Empty Categorize ColorMap")
        if len(values) != len(thresholds) + 1:
            raise LyrFormatError(
                "Malformed Categorize thresholds/values", feature="Categorize"
            )
        if any(a >= b for a, b in pairwise(thresholds)):
            raise ValueError("Categorize thresholds must be strictly increasing")
        minimum = _raster_metadata(cmap, "bounds")
        belongs = categorize.attrib.get("thresholdsBelongTo", "succeeding")
        if belongs not in {"preceding", "succeeding"}:
            raise ValueError("Invalid Categorize threshold ownership")
        bounded = minimum is not None
        colors = _raster_colors(cmap, values[:-1] if bounded else values)
        labels = _raster_labels(cmap, [""] * len(thresholds))
        classes = tuple(
            m.RasterClass(bound, col, label)
            for bound, col, label in zip(thresholds, colors, labels)
        )
        return m.RasterClassifyRenderer(
            _number(minimum) if bounded else None,
            classes,
            band=band,
            nodata_color=nodata,
            thresholds_belong_to=belongs,
            overflow_color=None if bounded else colors[-1],
        ), opacity

    recode = _child(cmap, "Recode")
    if recode is not None:
        items = []
        for item in _children(recode, "MapItem"):
            val = _number(_child_text(item, "Data"))
            col = _color(_child_text(item, "Value"))
            title = _child_text(item, "Title")
            items.append(m.RasterClass(val, col, title))
        colors = _raster_colors(cmap, [item.color for item in items])
        labels = _raster_labels(cmap, [item.label for item in items])
        items = sorted(
            (
                replace(item, color=color, label=label)
                for item, color, label in zip(items, colors, labels)
            ),
            key=lambda entry: entry.value,
        )
        if not items:
            raise ValueError("Empty Recode ColorMap")
        return m.RasterUniqueValueRenderer(
            tuple(items), band=band, nodata_color=nodata
        ), opacity

    # SLD 1.0.0 ColorMapEntry
    entries = []
    for entry in _children(cmap, "ColorMapEntry"):
        col = _color(
            entry.attrib["color"],
            entry.attrib.get("opacity", "1"),
        )
        qty = _number(entry.attrib["quantity"])
        label = entry.attrib.get("label", "")
        entries.append(m.RasterClass(qty, col, label))
    entries.sort(key=lambda item: item.value)
    if not entries:
        raise ValueError("Empty ColorMap")
    cmap_type = cmap.attrib.get("type", "ramp")
    if cmap_type == "values":
        return m.RasterUniqueValueRenderer(
            tuple(entries), band=band, nodata_color=nodata
        ), opacity
    if cmap_type == "intervals":
        return m.RasterClassifyRenderer(
            _number(_raster_metadata(cmap, "bounds", entries[0].value)),
            tuple(entries),
            band=band,
            nodata_color=nodata,
        ), opacity
    if cmap_type == "ramp":
        minimum, maximum = entries[0].value, entries[-1].value
        span = _number(maximum - minimum)
        ramp = m.ColorRamp(
            tuple(
                m.ColorStop(
                    _number((item.value - minimum) / span) if span else 0.0, item.color
                )
                for item in entries
            )
        )
        return m.RasterStretchRenderer(
            minimum, maximum, ramp, band=band, nodata_color=nodata
        ), opacity
    raise UnsupportedLyrFeatureError(
        f"Unsupported ColorMap type {cmap_type}", feature="ColorMap"
    )


class _Reader:
    def __init__(self, strict: bool):
        self.strict = strict
        self.warnings: list[str] = []

    def unsupported(self, message, feature):
        error = UnsupportedLyrFeatureError(message, feature=feature)
        if self.strict:
            raise error
        self.warnings.append(str(error))

    def _user_style(self, layer_name: str, user_style: ET.Element) -> m.Layer:
        style_name = _child_text(user_style, "Name", "Title")
        name = layer_name or style_name
        rules: list[tuple[str, list | None, m.Symbol]] = []
        vector_blocks = set()
        unsafe_else_blocks = set()
        else_rules = []
        labels: list[m.LabelConfig] = []
        rasters: list[tuple[m.RasterRenderer, float, list | None, bool]] = []
        scales = None
        geometry: str | None = None

        style_blocks = _children(user_style, "FeatureTypeStyle", "CoverageStyle")
        for block in style_blocks:
            local_categories_only = True
            for rule in _children(block, "Rule"):
                rule_name = _child_text(rule, "Name", "Title")
                try:
                    condition, is_else = _rule_filter(rule, self.unsupported)
                except UnsupportedLyrFeatureError as exc:
                    if self.strict:
                        raise
                    self.warnings.append(str(exc))
                    local_categories_only = False
                    continue
                min_denom = _child_text(rule, "MinScaleDenominator")
                max_denom = _child_text(rule, "MaxScaleDenominator")
                rule_scales = m.ScaleRange(
                    _number(max_denom) if max_denom else 0.0,
                    _number(min_denom) if min_denom else 0.0,
                )
                if scales is None:
                    scales = rule_scales
                elif rule_scales != scales:
                    self.unsupported("Conflicting per-rule scale denominators", "Rule")
                elements: list[m.SymbolLayer] = []
                kinds: set[str] = set()
                for child in rule:
                    tag = _local(child.tag)
                    if not isinstance(tag, str) or tag in (
                        "Name",
                        "Title",
                        "Abstract",
                        "Filter",
                        "ElseFilter",
                        "MinScaleDenominator",
                        "MaxScaleDenominator",
                        "LegendGraphic",
                    ):
                        continue
                    try:
                        if tag == "TextSymbolizer":
                            if is_else:
                                raise UnsupportedLyrFeatureError(
                                    "ElseFilter on TextSymbolizer is unsupported",
                                    feature="ElseFilter",
                                )
                            labels.append(_text_symbolizer(child, rule_name, condition))
                        elif tag == "RasterSymbolizer":
                            renderer, opacity = _raster_symbolizer(child)
                            rasters.append((renderer, opacity, condition, is_else))
                        elif tag == "PolygonSymbolizer":
                            elements.append(_polygon_symbolizer(child))
                            kinds.add("fill")
                        elif tag == "LineSymbolizer":
                            elements.append(_line_symbolizer(child))
                            kinds.add("line")
                        elif tag == "PointSymbolizer":
                            elements.append(_point_symbolizer(child))
                            kinds.add("marker")
                        else:
                            raise UnsupportedLyrFeatureError(
                                f"Unsupported symbolizer {tag}", feature=tag
                            )
                    except UnsupportedLyrFeatureError as exc:
                        if self.strict:
                            raise
                        self.warnings.append(str(exc))
                if elements:
                    symbol_kind = (
                        "fill" if kinds == {"line", "fill"} else next(iter(kinds))
                    )
                    if len(kinds) > 1 and kinds != {"line", "fill"}:
                        raise UnsupportedLyrFeatureError(
                            "Mixed vector geometries in rule", feature="Rule"
                        )
                    if geometry is not None and symbol_kind != geometry:
                        raise UnsupportedLyrFeatureError(
                            "Mixed rule geometries", feature="Rule"
                        )
                    geometry = symbol_kind
                    symbol = m.Symbol(geometry, tuple(elements))
                    vector_blocks.add(block)
                    if is_else:
                        else_rules.append((block, rule_name, symbol))
                    else:
                        rules.append((rule_name, condition, symbol))
                if not is_else and (not elements or condition is None):
                    local_categories_only = False
            if not local_categories_only:
                unsafe_else_blocks.add(block)

        scales = scales or m.ScaleRange()
        if rasters:
            if (
                len(rasters) != 1
                or rules
                or else_rules
                or labels
                or rasters[0][2] is not None
                or rasters[0][3]
            ):
                raise UnsupportedLyrFeatureError(
                    "Multiple or filtered raster styles", feature="Rule"
                )
            renderer, opacity, _, _ = rasters[0]
            return m.RasterLayer(
                name, opacity=opacity, scales=scales, renderer=renderer
            )

        else_name, else_symbol = "", None
        if else_rules:
            block, label, symbol = else_rules[0]
            if (
                len(else_rules) != 1
                or vector_blocks != {block}
                or block in unsafe_else_blocks
                or not rules
            ):
                self.unsupported(
                    "ElseFilter cannot preserve FeatureTypeStyle scope", "ElseFilter"
                )
            else:
                else_name, else_symbol = label, symbol
        renderer = (
            _vector_renderer(
                rules,
                self.unsupported,
                else_symbol=else_symbol,
                else_label=else_name,
            )
            if rules
            else None
        )
        return m.FeatureLayer(
            name,
            scales=scales,
            geometry_type=geometry or "",
            renderer=renderer,
            labels=tuple(labels),
            labels_enabled=bool(labels),
        )

    def document(self, root: ET.Element) -> m.LayerDocument:
        if root.tag != "{http://www.opengis.net/sld}StyledLayerDescriptor":
            raise LyrFormatError(
                f"Expected StyledLayerDescriptor in the SLD namespace, got {root.tag}",
                stream_name="SLD XML",
                feature="root",
            )
        version = root.attrib.get("version")
        if version not in {"1.0.0", "1.1.0"}:
            raise LyrFormatError(
                "Unsupported SLD version", stream_name="SLD XML", feature="version"
            )
        for node in root.iter():
            if (
                isinstance(node.tag, str)
                and node.tag[1:].partition("}")[0]
                not in STYLE_NAMESPACES | FILTER_NAMESPACES
            ):
                raise LyrFormatError(
                    f"Invalid SLD element namespace: {node.tag}",
                    stream_name="SLD XML",
                    feature="namespace",
                )
        layers: list[m.Layer] = []
        for named in _children(root, "NamedLayer", "UserLayer"):
            layer_name = _child_text(named, "Name")
            for user_style in _children(named, "UserStyle"):
                layers.append(self._user_style(layer_name, user_style))
        if not layers:
            raise UnsupportedLyrFeatureError(
                "SLD document contains no NamedLayer/UserStyle",
                feature="StyledLayerDescriptor",
            )
        return m.LayerDocument(
            tuple(layers),
            "sld",
            version=version,
            warnings=tuple(self.warnings),
        )


def parse_sld(source: bytes | str | Path, *, strict: bool = True) -> m.LayerDocument:
    """Read an OGC SLD 1.0.0 or SLD/SE 1.1.0 document from XML bytes, string, or path."""
    try:
        if isinstance(source, bytes):
            text = source
        elif isinstance(source, str) and source.lstrip("\ufeff \t\r\n").startswith("<"):
            text = source.lstrip("\ufeff")
        else:
            text = Path(source).read_bytes()
        root = ET.fromstring(
            text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_pis=True))
        )
        return _Reader(strict).document(root)
    except (LyrFormatError, UnsupportedLyrFeatureError):
        raise
    except (
        ET.ParseError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise LyrFormatError(
            f"Malformed SLD document: {exc}",
            stream_name="SLD XML",
            feature="XML",
        ) from exc
