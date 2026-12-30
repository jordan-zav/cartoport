"""Shared style export helpers."""

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import replace

from .. import models as m
from ..exceptions import UnsupportedLyrFeatureError


def unsupported(message, feature):
    return UnsupportedLyrFeatureError(message, stream_name="export", feature=feature)


def layer_tree(layers):
    for layer in layers:
        if isinstance(layer, m.GroupLayer):
            yield from layer_tree(layer.layers)
        else:
            yield layer


def named_layers(document, *, include_hidden=True, include_groups=False, inherit=True):
    """Yield stable, unique paths and leaf layers with inherited display properties."""
    roots = document.layers if isinstance(document, m.LayerDocument) else (document,)

    def visit(layers, prefix, opacity, minimums, maximums, visible):
        used = set()
        for layer in layers:
            name = layer.name.replace("%", "%25").replace("/", "%2F")
            name = name or type(layer).__name__
            candidate = name
            index = 2
            while candidate in used:
                candidate = f"{name} ({index})"
                index += 1
            used.add(candidate)
            path = (*prefix, candidate)
            effective_visibility = visible and layer.visibility
            if not include_hidden and not effective_visibility:
                continue
            leaf_opacity = opacity * layer.opacity
            least = (
                (*minimums, layer.scales.min_scale)
                if layer.scales.min_scale
                else minimums
            )
            most = (
                (*maximums, layer.scales.max_scale)
                if layer.scales.max_scale
                else maximums
            )
            if isinstance(layer, m.GroupLayer):
                if include_groups:
                    yield "/".join(path), layer
                yield from visit(
                    layer.layers, path, leaf_opacity, least, most, effective_visibility
                )
            elif isinstance(layer, (m.FeatureLayer, m.RasterLayer)):
                yield (
                    "/".join(path),
                    replace(
                        layer,
                        visibility=effective_visibility,
                        opacity=leaf_opacity,
                        scales=m.ScaleRange(
                            min(least, default=0), max(most, default=0)
                        ),
                    )
                    if inherit
                    else layer,
                )

    yield from visit(roots, (), 1, (), (), True)


def single_layer(document, format_name):
    if isinstance(document, m.LayerDocument):
        if len(document.layers) != 1:
            raise unsupported(
                f"{format_name} requires a single root layer",
                f"{format_name} layer count",
            )
        document = document.layer
    if not isinstance(document, (m.FeatureLayer, m.RasterLayer)):
        raise unsupported(
            f"{format_name} requires a feature or raster layer",
            f"{format_name} layer type",
        )
    return document


def font_mark_name(marker):
    return f"ttf://{marker.font_family}#0x{ord(marker.character):04X}"


def line_parts(layer):
    return tuple(item for item in parts((layer,)) if isinstance(item, m.Line))


def hash_marker(line):
    stroke = next(iter(line_parts(line.hash_symbol)), None)
    color = stroke.color if stroke else line.color
    return m.Marker(
        color, line.width_pt, "shape://vertline", line.hash_angle - 90, outline=stroke
    )


def dash_array(line):
    if line.dash_pattern_pt:
        return [value * 96 / 72 for value in line.dash_pattern_pt]
    return {
        "dash": [4, 2],
        "dot": [1, 2],
        "dash dot": [4, 2, 1, 2],
        "dash dot dot": [4, 2, 1, 2, 1, 2],
    }.get(line.style)


def parts(layers):
    for layer in layers:
        if isinstance(layer, m.MultiLayer):
            yield from parts(layer.layers)
        else:
            yield layer


def text(parent, name, value):
    ET.SubElement(parent, name).text = str(value)


_INVALID_XML = re.compile(
    r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)


def check_xml_characters(values):
    if any(_INVALID_XML.search(value) for value in values):
        raise unsupported("Invalid XML 1.0 character", "XML")


def xml(root, doctype=""):
    for element in root.iter():
        check_xml_characters(
            (element.text or "", element.tail or "", *element.attrib.values())
        )
    ET.indent(root)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + doctype
        + ET.tostring(root, encoding="unicode")
        + "\n"
    )


def label_field(expression):
    for pattern in (
        r"\[([^\[\]]+)\]",
        r"\$feature\.([\w]+)",
        r"\$feature\[['\"]([^'\"]+)['\"]\]",
    ):
        match = re.fullmatch(pattern, expression.strip())
        if match:
            return match[1]
    return None


def stretch_stops(renderer):
    stops = (
        renderer.ramp.stops
        if renderer.ramp
        else (m.ColorStop(0, m.BLACK), m.ColorStop(1, m.WHITE))
    )
    if renderer.inverted:
        stops = tuple(
            m.ColorStop(1 - stop.offset, stop.color) for stop in reversed(stops)
        )
    width = renderer.maximum - renderer.minimum
    return tuple(
        m.RasterClass(renderer.minimum + width * stop.offset, stop.color)
        for stop in stops
    )


_SQL_TOKEN = re.compile(
    r"""\s*(?:(?P<field>"(?:[^"]|"")*"|\[(?:[^\]]|\]\])*\])"""
    r"""|(?P<string>'(?:[^']|'')*')"""
    r"""|(?P<number>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"""
    r"""|(?P<word>[^\W\d][\w.]*)|(?P<operator><>|!=|>=|<=|[=<>()]))"""
)


def where_filter(sql):
    """Translate a SQL predicate into a GeoStyler-compatible filter tree."""
    sql = sql.strip()
    position = 0
    token, kind = "", None

    def fail():
        return unsupported("Unsupported label WHERE clause", "label filter")

    def advance():
        nonlocal position, token, kind
        if position == len(sql):
            token, kind = "", None
            return
        match = _SQL_TOKEN.match(sql, position)
        if match is None:
            raise fail()
        position = match.end()
        kind = match.lastgroup
        token = match[kind]

    def accept(expected):
        if kind in ("word", "operator") and token.upper() == expected:
            advance()
            return True
        return False

    def primary():
        if accept("NOT"):
            return ["!", primary()]
        if accept("("):
            result = disjunction()
            if not accept(")"):
                raise fail()
            return result
        if kind not in ("field", "word"):
            raise fail()
        field = token
        if kind == "field":
            field = field[1:-1].replace('""' if field[0] == '"' else "]]", field[-1])
        advance()
        if accept("IS"):
            negate = accept("NOT")
            if not accept("NULL"):
                raise fail()
            return ["!=" if negate else "==", field, None]
        if token not in ("=", "<>", "!=", "<", ">", "<=", ">="):
            raise fail()
        operator = {"=": "==", "<>": "!="}.get(token, token)
        advance()
        if kind == "string":
            value = token[1:-1].replace("''", "'")
        elif kind == "number":
            value = int(token) if re.fullmatch(r"[+-]?\d+", token) else float(token)
            if isinstance(value, float) and not math.isfinite(value):
                raise fail()
        elif kind == "word" and token.upper() in ("TRUE", "FALSE"):
            value = token.upper() == "TRUE"
        else:
            raise fail()
        advance()
        return [operator, field, value]

    def conjunction():
        terms = [primary()]
        while accept("AND"):
            terms.append(primary())
        return terms[0] if len(terms) == 1 else ["&&", *terms]

    def disjunction():
        terms = [conjunction()]
        while accept("OR"):
            terms.append(conjunction())
        return terms[0] if len(terms) == 1 else ["||", *terms]

    advance()
    try:
        result = disjunction()
    except RecursionError as exc:
        raise fail() from exc
    if kind is not None:
        raise fail()
    return result
