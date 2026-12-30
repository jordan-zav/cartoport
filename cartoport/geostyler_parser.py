"""Read GeoStyler Style JSON into the shared layer model."""

import json
import math
import re
from dataclasses import replace
from pathlib import Path

from . import models as m
from .exceptions import LyrFormatError, UnsupportedLyrFeatureError
from .exporters.geostyler import HATCHES

PX_TO_PT = 72 / 96
HATCH_STYLES = {mark: style for style, mark in HATCHES.items()}
GEOMETRIES = {"Fill": "fill", "Line": "line", "Mark": "marker"}


def _style_shape(value):
    return (
        isinstance(value, dict)
        and isinstance(value.get("name"), str)
        and isinstance(value.get("rules"), list)
    )


def is_geostyler(value):
    return _style_shape(value) or (
        isinstance(value, dict)
        and bool(value)
        and all(map(_style_shape, value.values()))
    )


def _number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite number")
    return result


def _opacity(value):
    result = _number(value)
    if not 0 <= result <= 1:
        raise ValueError("Opacity must be between 0 and 1")
    return result


def _color(value, opacity=1):
    if not re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", value):
        raise ValueError("Expected a hexadecimal color")
    value = value[1:]
    if len(value) == 3:
        value = "".join(channel * 2 for channel in value)
    channels = bytes.fromhex(value)
    alpha = channels[3] / 255 if len(channels) == 4 else 1
    return m.Color("RGB", tuple(channels[:3]), alpha * _opacity(opacity))


def _paint(node, prefix=""):
    color, opacity = (
        (prefix + "Color", prefix + "Opacity") if prefix else ("color", "opacity")
    )
    return _color(node.get(color, "#000"), node.get(opacity, 1))


def _stroke(node, prefix="", *, offset=0):
    width, dash = (
        (prefix + "Width", prefix + "Dasharray") if prefix else ("width", "dasharray")
    )
    pattern = tuple(
        value * PX_TO_PT for raw in node.get(dash, ()) if (value := _number(raw)) > 0
    )
    return m.Line(
        _paint(node, prefix),
        _number(node.get(width, 1)) * PX_TO_PT,
        "dash" if pattern else "solid",
        pattern,
        offset,
    )


def _outline(node, prefix):
    if any(prefix + key in node for key in ("Color", "Width", "Opacity", "Dasharray")):
        return _stroke(node, prefix)
    return None


def _mark(node):
    shape = node.get("wellKnownName", "circle")
    x, y = node.get("offset", (0, 0))
    props = {
        "color": _paint(node),
        "size_pt": _number(node.get("radius", 4)) * 2 * PX_TO_PT,
        "angle": _number(node.get("rotate", 0)),
        "outline": _outline(node, "stroke"),
        "offset_pt": (_number(x) * PX_TO_PT, _number(y) * PX_TO_PT),
    }
    font = re.fullmatch(r"ttf://([^#]+)#0x([0-9A-Fa-f]+)", shape)
    if font:
        index = int(font[2], 16)
        if 0xD800 <= index <= 0xDFFF:
            raise ValueError("Invalid font marker code point")
        font_props = node.get("cartoPortFont", {})
        x, y = font_props.get("scale", (1, 1))
        return m.FontMarker(
            chr(index),
            font[1],
            font_props.get("style", "Regular"),
            scale=(_number(x), _number(y)),
            **props,
        )
    return m.Marker(shape=shape, **props)


def _graphic_fill(node):
    opacity = _opacity(node.get("opacity", 1))
    fill_opacity = _opacity(node.get("fillOpacity", 1))
    pattern_opacity = opacity * fill_opacity
    color = _color(
        node.get("color", "#000"),
        pattern_opacity * _opacity(node.get("cartoPortBackgroundOpacity", 1)),
    )
    outline = _outline(node, "outline")
    if outline is not None:
        outline = replace(
            outline, color=replace(outline.color, alpha=outline.color.alpha * opacity)
        )
    graphic = node.get("graphicFill")
    if graphic is None:
        return m.Fill(color, outline, "solid" if color.alpha else "no")
    marker = _mark(graphic)
    stroke = marker.outline
    if stroke is not None:
        stroke = replace(
            stroke,
            color=replace(stroke.color, alpha=stroke.color.alpha * pattern_opacity),
        )
    marker = replace(
        marker,
        color=replace(marker.color, alpha=marker.color.alpha * pattern_opacity),
        outline=stroke,
    )
    shape = graphic.get("wellKnownName")
    if shape == "shape://horline" and (marker.angle or marker.outline):
        return m.LineFill(
            marker.outline or m.Line(marker.color),
            marker.angle,
            separation_pt=marker.size_pt,
            outline=outline,
            color=color,
        )
    if shape in HATCH_STYLES:
        return m.Fill(marker.color, outline, HATCH_STYLES[shape])
    return m.MarkerFill(
        marker,
        separation_pt=(marker.size_pt, marker.size_pt),
        outline=outline,
        color=color,
    )


def _symbolizer(node):
    kind = node["kind"]
    if kind == "Fill":
        return _graphic_fill(node)
    if kind == "Mark":
        return _mark(node)
    offset = _number(node.get("perpendicularOffset", 0)) * PX_TO_PT
    if "graphicStroke" in node:
        graphic = node["graphicStroke"]
        marker = _mark(graphic)
        interval = _number(node.get("graphicStrokeInterval", 10)) * PX_TO_PT
        if graphic.get("wellKnownName") == "shape://vertline" and marker.outline:
            return m.HashLine(
                marker.color,
                marker.size_pt,
                offset_pt=offset,
                hash_angle=marker.angle + 90,
                hash_interval_pt=interval,
                hash_symbol=marker.outline,
            )
        return m.MarkerLine(
            marker,
            interval,
            offset_along_line_pt=_number(node.get("graphicStrokeOffset", 0)) * PX_TO_PT,
            offset_pt=offset,
            angle_to_line=bool(node.get("graphicStrokeRotate", True)),
        )
    return _stroke(node, offset=offset)


def _atom(condition, operators):
    return (
        isinstance(condition, list)
        and len(condition) == 3
        and condition[0] in operators
        and isinstance(condition[1], str)
        and isinstance(condition[2], (str, int, float, bool, type(None)))
    )


def _operator(condition, operator):
    return isinstance(condition, list) and bool(condition) and condition[0] == operator


def _label_where(condition):
    if _operator(condition, "!") and len(condition) == 2:
        return f"NOT ({_label_where(condition[1])})"
    if (_operator(condition, "&&") or _operator(condition, "||")) and len(
        condition
    ) > 2:
        joiner = " AND " if condition[0] == "&&" else " OR "
        return "(" + joiner.join(map(_label_where, condition[1:])) + ")"
    if not _atom(condition, ("==", "!=", ">=", ">", "<=", "<")):
        raise UnsupportedLyrFeatureError("Unsupported label filter", feature="filter")
    operator, field, value = condition
    field = '"' + field.replace('"', '""') + '"'
    if value is None and operator in ("==", "!="):
        return f"{field} IS {'NOT ' if operator == '!=' else ''}NULL"
    if isinstance(value, str):
        value = "'" + value.replace("'", "''") + "'"
    operator = {"==": "=", "!=": "<>"}.get(operator, operator)
    return f"{field} {operator} {value}"


def _label(node, name, condition):
    text = node.get("label", "")
    match = re.fullmatch(r"\{\{([\w.]+)\}\}", text)
    expression = f"[{match[1]}]" if match else text
    fonts = node.get("font", [])
    return m.LabelConfig(
        name,
        expression,
        font_family=fonts[0] if fonts else None,
        size_pt=_number(node.get("size", 10)) * PX_TO_PT,
        color=_paint(node),
        bold=node.get("fontWeight") == "bold",
        where=_label_where(condition) if condition is not None else "",
    )


def _range(condition):
    if not _operator(condition, "&&") or len(condition) != 3:
        return None
    lower, upper = condition[1:]
    if _atom(upper, (">=", ">")):
        lower, upper = upper, lower
    if (
        _atom(lower, (">=", ">"))
        and _atom(upper, ("<=", "<"))
        and lower[1] == upper[1]
        and type(lower[2]) in (int, float)
        and type(upper[2]) in (int, float)
    ):
        return (
            lower[1],
            _number(lower[2]),
            _number(upper[2]),
            lower[0] == ">=",
            upper[0] == "<=",
        )
    return None


def _terms(condition, operator):
    if _operator(condition, operator):
        for child in condition[1:]:
            yield from _terms(child, operator)
    else:
        yield condition


def _canonical_categories(conditions):
    rows = set()
    for condition in conditions:
        for term in _terms(condition, "||"):
            atoms = tuple(_terms(term, "&&"))
            if not atoms or not all(_atom(atom, ("==",)) for atom in atoms):
                return None
            rows.add(
                frozenset(
                    (field, bool if isinstance(value, bool) else None, value)
                    for _, field, value in atoms
                )
            )
    return rows


def _unique_renderer(rules, warn, *, else_symbol=None, else_label=""):
    fields = ()
    classes = []
    default_symbol, default_label = else_symbol, else_label
    categorized = [
        condition
        for _, condition, _ in rules
        if condition is not None and not _operator(condition, "!")
    ]
    complement = _canonical_categories(categorized) if categorized else None
    for name, condition, symbol in rules:
        negated = _operator(condition, "!")
        if negated and (
            len(condition) != 2
            or complement is None
            or _canonical_categories([condition[1]]) != complement
        ):
            warn(
                "Negated rule does not match the complement of the categories", "filter"
            )
            continue
        if condition is None or negated:
            if default_symbol is not None:
                raise UnsupportedLyrFeatureError(
                    "Multiple default rules", feature="filter"
                )
            default_symbol, default_label = symbol, name
            continue
        terms = _terms(condition, "||")
        rows = []
        for term in terms:
            atoms = tuple(_terms(term, "&&"))
            if not atoms or not all(_atom(atom, ("==",)) for atom in atoms):
                raise UnsupportedLyrFeatureError(
                    "Unsupported vector filter", feature="filter"
                )
            row = {field: value for _, field, value in atoms}
            if not fields:
                fields = tuple(row)
            if len(row) != len(atoms) or row.keys() != set(fields):
                raise UnsupportedLyrFeatureError(
                    "Inconsistent filter fields", feature="filter"
                )
            rows.append(tuple(row[field] for field in fields))
        if not rows:
            raise ValueError("Empty filter")
        classes.append(m.UniqueValueClass(tuple(rows), name, symbol))
    if not fields:
        if default_symbol is not None:
            return m.SimpleRenderer(default_symbol, default_label)
        warn("No supported vector classification", "filter")
        return None
    return m.UniqueValueRenderer(fields, tuple(classes), default_symbol, default_label)


def _vector_renderer(rules, warn, *, else_symbol=None, else_label=""):
    filtered = [rule for rule in rules if rule[1] is not None]
    if filtered and len(filtered) != len(rules):
        warn("Unconditional vector rule mixed with filtered rules", "filter")
        rules = filtered
    if else_symbol is None and len(rules) == 1 and rules[0][1] is None:
        name, _, symbol = rules[0]
        return m.SimpleRenderer(symbol, name)
    ranges = [_range(condition) for _, condition, _ in rules]
    if else_symbol is None and all(ranges) and len({entry[0] for entry in ranges}) == 1:
        return m.ClassBreaksRenderer(
            ranges[0][0],
            tuple(
                m.ClassBreak(entry[1], entry[2], name, symbol, entry[3], entry[4])
                for entry, (name, _, symbol) in zip(ranges, rules)
            ),
        )
    return _unique_renderer(rules, warn, else_symbol=else_symbol, else_label=else_label)


def _band(channel):
    value = int(channel["sourceChannelName"])
    if value < 1:
        raise ValueError("Raster channels must be positive")
    return value


def _raster(node):
    channels = node.get("channelSelection", {})
    nodata = _paint(node["nodata"]) if "nodata" in node else None
    rgb = ("redChannel", "greenChannel", "blueChannel")
    if all(channel in channels for channel in rgb):
        return m.RasterRgbRenderer(
            *(_band(channels[channel]) for channel in rgb), nodata
        )
    if channels and "grayChannel" not in channels:
        raise UnsupportedLyrFeatureError(
            "Unsupported channel selection", feature="Raster"
        )
    band = _band(channels["grayChannel"]) if channels else 1
    color_map = node.get("colorMap")
    if color_map is None:
        return m.RasterStretchRenderer(0, 255, band=band, nodata_color=nodata)
    entries = [
        m.RasterClass(_number(item["quantity"]), _paint(item), item.get("label", ""))
        for item in color_map["colorMapEntries"]
    ]
    if not entries:
        raise ValueError("Empty raster color map")
    mode = color_map["type"]
    anchor = None
    if mode == "intervals" and color_map.get("cartoPortMinimumAnchor"):
        anchor = entries.pop(0).value
        if not entries:
            raise ValueError("Interval color map has no classes")
    entries.sort(key=lambda item: item.value)
    minimum, maximum = entries[0].value, entries[-1].value
    if mode == "values":
        return m.RasterUniqueValueRenderer(tuple(entries), band, nodata)
    if mode == "intervals":
        return m.RasterClassifyRenderer(
            minimum if anchor is None else anchor, tuple(entries), band, nodata
        )
    if mode == "ramp":
        span = maximum - minimum
        ramp = m.ColorRamp(
            tuple(
                m.ColorStop((item.value - minimum) / span if span else 0, item.color)
                for item in entries
            )
        )
        return m.RasterStretchRenderer(minimum, maximum, ramp, band, nodata)
    raise UnsupportedLyrFeatureError("Unsupported color map type", feature="colorMap")


class _Reader:
    def __init__(self, strict):
        self.strict = strict
        self.warnings = []

    def unsupported(self, message, feature):
        error = UnsupportedLyrFeatureError(message, feature=feature)
        if self.strict:
            raise error
        self.warnings.append(str(error))

    def style(self, style):
        labels, rules, rasters = [], [], []
        scales = None
        geometry = None
        for rule in style["rules"]:
            name, condition = rule.get("name", ""), rule.get("filter")
            scale = rule.get("scaleDenominator", {})
            rule_scales = m.ScaleRange(
                _number(scale.get("max", 0)), _number(scale.get("min", 0))
            )
            if scales is None:
                scales = rule_scales
            elif rule_scales != scales:
                self.unsupported(
                    "Conflicting per-rule scale denominators", "scaleDenominator"
                )
            elements, kinds = [], set()
            for node in rule["symbolizers"]:
                kind = node["kind"]
                try:
                    if kind == "Text":
                        labels.append(_label(node, name, condition))
                    elif kind == "Raster":
                        rasters.append(
                            (_raster(node), _opacity(node.get("opacity", 1)), condition)
                        )
                    elif kind in GEOMETRIES:
                        elements.append(_symbolizer(node))
                        kinds.add(GEOMETRIES[kind])
                    else:
                        raise UnsupportedLyrFeatureError(
                            "Unsupported symbolizer", feature=kind
                        )
                except UnsupportedLyrFeatureError as exc:
                    if self.strict:
                        raise
                    self.warnings.append(str(exc))
            if elements:
                # A polygon may include a line stroke in addition to its fill.
                symbol_kind = "fill" if kinds == {"line", "fill"} else next(iter(kinds))
                if len(kinds) > 1 and kinds != {"line", "fill"}:
                    raise UnsupportedLyrFeatureError(
                        "Mixed vector geometries", feature="symbolizers"
                    )
                if geometry is not None and symbol_kind != geometry:
                    raise UnsupportedLyrFeatureError(
                        "Mixed rule geometries", feature="rules"
                    )
                geometry = symbol_kind
                rules.append((name, condition, m.Symbol(geometry, tuple(elements))))
        scales = scales or m.ScaleRange()
        if rasters:
            if len(rasters) != 1 or rules or labels or rasters[0][2] is not None:
                raise UnsupportedLyrFeatureError(
                    "Multiple or filtered raster styles", feature="rules"
                )
            renderer, opacity, _ = rasters[0]
            return m.RasterLayer(
                style["name"], opacity=opacity, scales=scales, renderer=renderer
            )
        renderer = _vector_renderer(rules, self.unsupported) if rules else None
        return m.FeatureLayer(
            style["name"],
            scales=scales,
            geometry_type=geometry or "",
            renderer=renderer,
            labels=tuple(labels),
            labels_enabled=bool(labels),
        )

    def document(self, root):
        if _style_shape(root):
            layers = (self.style(root),)
        elif is_geostyler(root):
            metadata = next(
                (
                    style["cartoPortHierarchy"]
                    for style in root.values()
                    if "cartoPortHierarchy" in style
                ),
                None,
            )
            if metadata is not None:
                return m.LayerDocument(
                    self.hierarchy(root, metadata),
                    "geostyler",
                    warnings=tuple(self.warnings),
                )
            tree = {}
            for path, style in root.items():
                *groups, leaf = path.split("/")
                branch = tree
                for group in groups:
                    branch = branch.setdefault(group, {})
                    if not isinstance(branch, dict):
                        raise TypeError("Layer path conflicts with a group")
                if leaf in branch:
                    raise ValueError("Layer path conflicts with a group")
                branch[leaf] = self.style(style)
            layers = self.groups(tree)
        else:
            raise ValueError("Expected a GeoStyler style or a mapping of styles")
        return m.LayerDocument(layers, "geostyler", warnings=tuple(self.warnings))

    def hierarchy(self, styles, metadata):
        children = {"": []}
        for path, data in metadata:
            parent, _, _ = path.rpartition("/")
            if path == "" or parent not in children:
                raise ValueError("Invalid GeoStyler hierarchy path")
            children[parent].append((path, data))
            if data.get("group"):
                children[path] = []

        def visit(path):
            for child, data in children[path]:
                if data.get("group"):
                    minimum, maximum = data["scales"]
                    yield m.GroupLayer(
                        data["name"],
                        visibility=data["visibility"],
                        opacity=_opacity(data["opacity"]),
                        scales=m.ScaleRange(_number(minimum), _number(maximum)),
                        layers=tuple(visit(child)),
                    )
                else:
                    style = data["style"] if "style" in data else styles[child]
                    layer = self.style(style)
                    yield replace(
                        layer,
                        visibility=data["visibility"],
                        opacity=_opacity(data.get("opacity", layer.opacity)),
                    )

        return tuple(visit(""))

    def groups(self, tree):
        return tuple(
            m.GroupLayer(
                name.replace("%2F", "/").replace("%25", "%"), layers=self.groups(value)
            )
            if isinstance(value, dict)
            else value
            for name, value in tree.items()
        )


def parse_geostyler(
    source: bytes | str | Path, *, strict: bool = True
) -> m.LayerDocument:
    """Read a GeoStyler style or a layer-path mapping from UTF-8 bytes or a path."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        root = json.loads(
            data.decode("utf-8-sig"), parse_constant=_number, parse_float=_number
        )
        return _Reader(strict).document(root)
    except (LyrFormatError, UnsupportedLyrFeatureError):
        raise
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise LyrFormatError(
            f"Malformed GeoStyler document: {exc}",
            stream_name="GeoStyler JSON",
            offset=getattr(exc, "pos", getattr(exc, "start", None)),
            feature="JSON",
        ) from exc
