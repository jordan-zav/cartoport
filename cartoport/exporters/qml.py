"""QGIS named-style XML exporter."""

import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from itertools import pairwise

from .. import models as m
from .common import (
    label_field,
    line_parts,
    named_layers,
    parts,
    single_layer,
    stretch_stops,
    text,
    unsupported,
    where_filter,
    xml,
)
from .vector_marker import svg_base64

PT_TO_MM = 25.4 / 72
TRANSPARENT = m.Color("RGB", (0, 0, 0), 0)


def _color(color):
    rgba = color.rgba
    return ",".join(map(str, rgba)) + ",rgb:" + ",".join(f"{v / 255:.8g}" for v in rgba)


def _options(parent, **properties):
    group = ET.SubElement(parent, "Option", type="Map")
    for name, value in properties.items():
        ET.SubElement(group, "Option", name=name, type="QString", value=str(value))


def _symbol_layer(parent, layer_class, **properties):
    element = ET.SubElement(
        parent,
        "layer",
        {"class": layer_class, "enabled": "1", "pass": "0", "locked": "0"},
    )
    _options(element, **properties)
    return element


def _outline(outline):
    return {
        "outline_color": _color(outline.color if outline else TRANSPARENT),
        "outline_style": outline.style if outline else "no",
        "outline_width": (outline.width_pt * PT_TO_MM) if outline else 0,
        "outline_width_unit": "MM",
    }


def _rotation(node, expression, rotation_type):
    field = label_field(expression)
    if not field:
        return
    angle = _field_expression(field)
    if rotation_type == "Geographic":
        angle = f"90 - {angle}"
    properties = ET.SubElement(node, "data_defined_properties")
    group = ET.SubElement(properties, "Option", type="Map")
    ET.SubElement(group, "Option", name="name", type="QString", value="")
    values = ET.SubElement(group, "Option", name="properties", type="Map")
    prop = ET.SubElement(values, "Option", name="angle", type="Map")
    for name, kind, value in (
        ("active", "bool", "true"),
        ("expression", "QString", angle),
        ("type", "int", "3"),
    ):
        ET.SubElement(prop, "Option", name=name, type=kind, value=value)
    ET.SubElement(group, "Option", name="type", type="QString", value="collection")


def _line_options(line):
    return {
        "use_custom_dash": int(bool(line.dash_pattern_pt)),
        "customdash": ";".join(str(value * PT_TO_MM) for value in line.dash_pattern_pt),
        "customdash_unit": "MM",
        "offset": line.offset_pt * PT_TO_MM,
        "offset_unit": "MM",
    }


def _symbol(parent, symbol, name, rotation_expression="", rotation_type="Arithmetic"):
    node = ET.SubElement(
        parent,
        "symbol",
        type=symbol.type,
        name=str(name),
        alpha="1",
        clip_to_extent="1",
    )
    for index, layer in enumerate(parts(symbol.layers)):
        if isinstance(layer, (m.LineFill, m.MarkerFill, m.GradientFill)):
            _pattern_fill(node, layer, f"@{name}@{index}")
        elif (
            isinstance(layer, m.HashLine)
            and layer.hash_symbol
            and symbol.type == "line"
        ):
            hashed = _symbol_layer(
                node,
                "HashedLine",
                hash_angle=layer.hash_angle - 90,
                hash_length=layer.width_pt * PT_TO_MM,
                hash_length_unit="MM",
                interval=layer.hash_interval_pt * PT_TO_MM,
                interval_unit="MM",
                offset=layer.offset_pt * PT_TO_MM,
                offset_unit="MM",
                placements="Interval",
                rotate="1",
            )
            _symbol(hashed, m.Symbol("line", (layer.hash_symbol,)), f"@{name}@{index}")
        elif isinstance(layer, m.Fill):
            outlines = line_parts(layer.outline)
            _symbol_layer(
                node,
                "SimpleFill",
                color=_color(layer.color),
                style=layer.style,
                **_outline(outlines[0] if outlines else None),
            )
            for outline in outlines[1:]:
                _symbol_layer(
                    node,
                    "SimpleFill",
                    color=_color(TRANSPARENT),
                    style="no",
                    **_outline(outline),
                )
        elif isinstance(layer, m.Line) and symbol.type == "fill":
            _symbol_layer(
                node,
                "SimpleFill",
                color=_color(TRANSPARENT),
                style="no",
                **_outline(layer),
            )
        elif isinstance(layer, m.Line):
            _symbol_layer(
                node,
                "SimpleLine",
                line_color=_color(layer.color),
                line_width=layer.width_pt * PT_TO_MM,
                line_width_unit="MM",
                line_style=layer.style,
                **_line_options(layer),
            )
            _decorations(node, layer.decorations, name, index)
        elif isinstance(layer, m.MarkerLine):
            marker_line = _symbol_layer(
                node,
                "MarkerLine",
                interval=layer.interval_pt * PT_TO_MM,
                interval_unit="MM",
                placement="interval",
                placements="Interval",
                offset_along_line=layer.offset_along_line_pt * PT_TO_MM,
                offset_along_line_unit="MM",
                offset=layer.offset_pt * PT_TO_MM,
                offset_unit="MM",
                rotate=int(layer.angle_to_line),
            )
            _symbol(
                marker_line, m.Symbol("marker", (layer.marker,)), f"@{name}@{index}"
            )
            _decorations(node, layer.decorations, name, index)
        elif isinstance(layer, m.VectorMarker):
            mark = _symbol_layer(
                node,
                "SvgMarker",
                name="base64:" + svg_base64(layer),
                size=layer.size_pt * PT_TO_MM,
                size_unit="MM",
                angle=layer.angle,
                offset=",".join(str(value * PT_TO_MM) for value in layer.offset_pt),
                offset_unit="MM",
            )
            _rotation(mark, rotation_expression, rotation_type)
        elif isinstance(layer, (m.Marker, m.FontMarker)):
            props = (
                {
                    "font": layer.font_family,
                    "font_style": layer.font_style,
                    "chr": layer.character,
                }
                if isinstance(layer, m.FontMarker)
                else {
                    "name": {
                        "x": "cross2",
                        "shape://vertline": "line",
                    }.get(layer.shape, layer.shape)
                }
            )
            mark = _symbol_layer(
                node,
                "FontMarker" if isinstance(layer, m.FontMarker) else "SimpleMarker",
                color=_color(layer.color),
                size=layer.size_pt * PT_TO_MM,
                size_unit="MM",
                angle=layer.angle,
                offset=",".join(str(value * PT_TO_MM) for value in layer.offset_pt),
                offset_unit="MM",
                **props,
                **_outline(layer.outline),
            )
            _rotation(mark, rotation_expression, rotation_type)
    return node


def _ramp(parent, name, start, end, stops, **properties):
    node = ET.SubElement(parent, "colorramp", name=name, type="gradient")
    _options(
        node,
        color1=_color(start),
        color2=_color(end),
        rampType="gradient",
        stops=":".join(f"{stop.offset};{_color(stop.color)};rgb;ccw" for stop in stops),
        **properties,
    )
    return node


def _decorations(node, decorations, name, index):
    for number, decoration in enumerate(decorations):
        if isinstance(decoration, m.LineDecoration):
            marker, positions = decoration.marker, decoration.positions or (1,)
        else:
            marker, positions = decoration, (1,)
        for position_index, position in enumerate(positions):
            placement = {0: "FirstVertex", 1: "LastVertex"}.get(
                position, "CentralPoint"
            )
            marker_line = _symbol_layer(
                node, "MarkerLine", placements=placement, rotate="1"
            )
            _symbol(
                marker_line,
                m.Symbol("marker", (marker,)),
                f"@{name}@{index}-{number}-{position_index}",
            )


def _pattern_fill(node, layer, name):
    if layer.color and layer.color.alpha and not isinstance(layer, m.GradientFill):
        _symbol_layer(
            node,
            "SimpleFill",
            color=_color(layer.color),
            style="solid",
            **_outline(None),
        )
    if isinstance(layer, m.LineFill):
        pattern = _symbol_layer(
            node,
            "LinePatternFill",
            angle=layer.angle,
            distance=layer.separation_pt * PT_TO_MM,
            distance_unit="MM",
            offset=layer.offset_pt * PT_TO_MM,
            offset_unit="MM",
        )
        _symbol(pattern, m.Symbol("line", (layer.line,)), name)
    elif isinstance(layer, m.MarkerFill):
        x, y = (value * PT_TO_MM for value in layer.separation_pt)
        if layer.style == "random":
            pattern = _symbol_layer(
                node,
                "RandomMarkerFill",
                count_method="1",
                point_count="1",
                density_area=x * y,
                density_area_unit="MM",
                clip_points="1",
            )
        else:
            dx, dy = (value * PT_TO_MM for value in layer.offset_pt)
            pattern = _symbol_layer(
                node,
                "PointPatternFill",
                distance_x=x,
                distance_y=y,
                distance_x_unit="MM",
                distance_y_unit="MM",
                displacement_x=dx,
                displacement_y=dy,
                displacement_x_unit="MM",
                displacement_y_unit="MM",
            )
        _symbol(pattern, m.Symbol("marker", (layer.marker,)), name)
    else:
        stops = layer.ramp.stops
        start, end = stops[0].color, stops[-1].color
        gradient = _symbol_layer(
            node,
            "GradientFill",
            color=_color(start),
            gradient_color2=_color(end),
            color_type="1",
            type=int(layer.style in ("circular", "buffered")),
            angle=layer.angle,
            spread="0",
        )
        _ramp(gradient, "[source]", start, end, stops[1:-1])
    for outline in line_parts(layer.outline):
        _symbol_layer(
            node,
            "SimpleFill",
            color=_color(TRANSPARENT),
            style="no",
            **_outline(outline),
        )


def _field_expression(field):
    return '"' + field.replace('"', '""') + '"'


def _string_expression(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def _where_expression(condition, parent_precedence=0):
    op, *args = condition
    if op in ("&&", "||"):
        precedence = 2 if op == "&&" else 1
        joiner = " AND " if op == "&&" else " OR "
        expression = joiner.join(_where_expression(arg, precedence) for arg in args)
        return f"({expression})" if parent_precedence > precedence else expression
    if op == "!":
        return f"NOT ({_where_expression(args[0])})"
    field, value = args
    field = _field_expression(field)
    if value is None:
        return f"{field} IS {'NOT ' if op == '!=' else ''}NULL"
    if isinstance(value, str):
        value = _string_expression(value)
    elif isinstance(value, bool):
        value = str(value).upper()
    op = {"==": "=", "!=": "<>"}.get(op, op)
    return f"{field} {op} {value}"


def _qml_float(value):
    if value == 0:
        return "0"
    # Qt to_string uses the shortest round-trip form, with a two-digit exponent.
    decimal = Decimal(str(value)).normalize()
    fixed = format(decimal, "f")
    mantissa, exponent = format(decimal, "e").split("e")
    scientific = f"{mantissa}e{int(exponent):+03d}"
    return fixed if len(fixed) <= len(scientific) else scientific


def _multi_categories(renderer):
    rows = [row for entry in renderer.classes for row in entry.values]
    texts = {str(value) for row in rows for value in row if value is not None}
    # A delimiter with no proper prefix that is also a suffix keeps field boundaries unique.
    longest = max(
        (
            len(match[0])
            for value in texts
            for match in re.finditer("\u241f\u241e*", value)
        ),
        default=0,
    )
    separator = "\u241f" + "\u241e" * longest
    null_token = "\u2400"
    while null_token in texts:
        null_token += "\u2400"
    string_prefix = "\u2401"
    while any(value.startswith(string_prefix) for value in texts):
        string_prefix += "\u2401"
    mixed = [
        {isinstance(row[index], str) for row in rows if row[index] is not None}
        == {False, True}
        for index in range(len(renderer.fields))
    ]
    expressions = []
    for field_name, mixed_types in zip(renderer.fields, mixed):
        field = _field_expression(field_name)
        expression = f"CASE WHEN {field} IS NULL THEN '{null_token}'"
        if mixed_types:
            # Within a JSON array only string values open with a double quote.
            quote_test = _string_expression('["')
            expression += (
                f" WHEN left(to_json(array({field})), 2) = {quote_test}"
                f" THEN '{string_prefix}' || to_string({field})"
            )
        expressions.append(f"{expression} ELSE to_string({field}) END")
    expression = f"concat_ws('{separator}', {', '.join(expressions)})"
    keys = {}
    seen = {}
    for row in rows:
        components = []
        identity = tuple((type(value), value) for value in row)
        for value, mixed_types in zip(row, mixed):
            if value is None:
                encoded = null_token
            elif isinstance(value, bool):
                encoded = str(value).lower()
            elif isinstance(value, float):
                encoded = _qml_float(value)
            elif isinstance(value, str) and mixed_types:
                encoded = string_prefix + value
            else:
                encoded = str(value)
            components.append(encoded)
        key = separator.join(components)
        if key in seen and seen[key] != identity:
            raise unsupported("Distinct categories share a QML key", "category")
        seen[key] = identity
        keys[identity] = key
    return expression, keys


def _rule_renderer_required(classes):
    return bool(classes) and (
        not classes[0].include_lower
        or any(not entry.include_upper for entry in classes)
        or any(
            not current.include_lower and previous.upper != current.lower
            for previous, current in pairwise(classes)
        )
    )


def _vector(root, layer, *, allow_default=False):
    renderer = layer.renderer
    labels = (
        [item for item in layer.labels if item.enabled and label_field(item.expression)]
        if layer.labels_enabled
        else []
    )
    rotation = (layer.rotation_expression, layer.rotation_type)
    if isinstance(renderer, m.SimpleRenderer):
        render = ET.SubElement(root, "renderer-v2", type="singleSymbol")
        _symbol(ET.SubElement(render, "symbols"), renderer.symbol, 0, *rotation)
    elif isinstance(renderer, m.UniqueValueRenderer):
        field = renderer.fields[0]
        multi = len(renderer.fields) > 1
        if multi:
            field, keys = _multi_categories(renderer)
        render = ET.SubElement(
            root, "renderer-v2", type="categorizedSymbol", attr=field
        )
        categories = ET.SubElement(render, "categories")
        symbols = ET.SubElement(render, "symbols")
        for index, entry in enumerate(renderer.classes):
            _symbol(symbols, entry.symbol, index, *rotation)
            for values in entry.values:
                value = (
                    keys[tuple((type(value), value) for value in values)]
                    if multi
                    else values[0]
                )
                kind, encoded = _category_value(value)
                ET.SubElement(
                    categories,
                    "category",
                    value=encoded,
                    type=kind,
                    label=entry.label,
                    symbol=str(index),
                    render="true",
                )
        if renderer.default_symbol:
            index = len(renderer.classes)
            _symbol(symbols, renderer.default_symbol, index, *rotation)
            ET.SubElement(
                categories,
                "category",
                value="",
                type="NULL",
                label=renderer.default_label,
                symbol=str(index),
                render="true",
            )
    elif isinstance(renderer, m.ClassBreaksRenderer) and _rule_renderer_required(
        renderer.classes
    ):
        render = ET.SubElement(root, "renderer-v2", type="RuleRenderer")
        rules = ET.SubElement(render, "rules")
        symbols = ET.SubElement(render, "symbols")
        field = _field_expression(renderer.field)
        for index, entry in enumerate(renderer.classes):
            lower = ">=" if entry.include_lower else ">"
            upper = "<=" if entry.include_upper else "<"
            ET.SubElement(
                rules,
                "rule",
                filter=f"{field} {lower} {entry.lower} AND {field} {upper} {entry.upper}",
                label=entry.label,
                symbol=str(index),
            )
            _symbol(symbols, entry.symbol, index, *rotation)
    elif isinstance(renderer, m.ClassBreaksRenderer):
        render = ET.SubElement(
            root,
            "renderer-v2",
            type="graduatedSymbol",
            attr=renderer.field,
            graduatedMethod="GraduatedColor",
        )
        ranges = ET.SubElement(render, "ranges")
        symbols = ET.SubElement(render, "symbols")
        for index, entry in enumerate(renderer.classes):
            ET.SubElement(
                ranges,
                "range",
                lower=str(entry.lower),
                upper=str(entry.upper),
                label=entry.label,
                symbol=str(index),
                render="true",
            )
            _symbol(symbols, entry.symbol, index, *rotation)
        ET.SubElement(render, "classificationMethod", id="Custom")
    elif renderer is not None or (not labels and not allow_default):
        raise unsupported("No supported vector renderer", "renderer")
    text(root, "layerOpacity", layer.opacity)
    root.set("labelsEnabled", str(int(bool(labels))))
    if not labels:
        return

    def settings(parent, label):
        node = ET.SubElement(parent, "settings")
        options = {
            "fieldName": label_field(label.expression),
            "isExpression": "0",
            "fontSizeUnit": "Point",
            "fontWeight": "700" if label.bold else "400",
            "fontSize": str(label.size_pt if label.size_pt is not None else 10),
            "textColor": _color(label.color or m.BLACK),
        }
        if label.font_family:
            options["fontFamily"] = label.font_family
        ET.SubElement(node, "text-style", options)

    if len(labels) == 1 and not labels[0].where:
        settings(ET.SubElement(root, "labeling", type="simple"), labels[0])
    else:
        labeling = ET.SubElement(root, "labeling", type="rule-based")
        rules = ET.SubElement(labeling, "rules")
        for label in labels:
            rule = ET.SubElement(rules, "rule", description=label.name)
            if label.where:
                rule.set("filter", _where_expression(where_filter(label.where)))
            settings(rule, label)


def _category_value(value):
    if value is None:
        return "NULL", ""
    if isinstance(value, bool):
        return "bool", str(value).lower()
    if isinstance(value, int):
        return "longlong", str(value)
    if isinstance(value, float):
        return "double", str(value)
    return "string", value


def _raster(root, layer, *, allow_default=False):
    renderer = layer.renderer
    if renderer is None and not allow_default:
        raise unsupported("No supported raster renderer", "colorizer")
    node = ET.SubElement(
        ET.SubElement(root, "pipe"),
        "rasterrenderer",
        opacity=str(layer.opacity),
        alphaBand="-1",
        nodataColor=_color(renderer.nodata_color)
        if renderer and renderer.nodata_color
        else "",
    )
    if renderer is None:
        node.attrib.update(type="singlebandgray", grayBand="1", gradient="BlackToWhite")
    elif isinstance(renderer, m.RasterRgbRenderer):
        node.attrib.update(
            type="multibandcolor",
            redBand=str(renderer.red_band),
            greenBand=str(renderer.green_band),
            blueBand=str(renderer.blue_band),
        )
    elif isinstance(renderer, m.RasterUniqueValueRenderer):
        if any(not float(item.value).is_integer() for item in renderer.classes):
            _shader(
                node,
                renderer.band,
                "EXACT",
                renderer.classes,
                min(item.value for item in renderer.classes),
            )
        else:
            node.attrib.update(type="paletted", band=str(renderer.band))
            palette = ET.SubElement(node, "colorPalette")
            for item in renderer.classes:
                ET.SubElement(
                    palette,
                    "paletteEntry",
                    value=str(int(item.value)),
                    label=item.label,
                    color=item.color.hex_rgb,
                    alpha=str(item.color.rgba[3]),
                )
    elif isinstance(renderer, m.RasterStretchRenderer) and renderer.ramp is None:
        node.attrib.update(
            type="singlebandgray",
            grayBand=str(renderer.band),
            gradient="WhiteToBlack" if renderer.inverted else "BlackToWhite",
        )
        enhancement = ET.SubElement(node, "contrastEnhancement")
        text(enhancement, "minValue", renderer.minimum)
        text(enhancement, "maxValue", renderer.maximum)
        text(enhancement, "algorithm", "StretchToMinimumMaximum")
    elif isinstance(renderer, m.RasterStretchRenderer):
        _shader(
            node,
            renderer.band,
            "INTERPOLATED",
            stretch_stops(renderer),
            renderer.minimum,
        )
    elif isinstance(renderer, m.RasterClassifyRenderer):
        if renderer.minimum is None or renderer.thresholds_belong_to != "preceding":
            raise unsupported(
                "QML cannot preserve unbounded or succeeding intervals", "ColorMap"
            )
        _shader(node, renderer.band, "DISCRETE", renderer.classes, renderer.minimum)
    else:
        raise unsupported("Unsupported raster renderer", type(renderer).__name__)


def _shader(node, band, mode, classes, minimum):
    if not classes:
        raise unsupported("Color map is empty", "raster classes")
    classes = sorted(classes, key=lambda item: item.value)
    maximum = classes[-1].value
    node.attrib.update(
        type="singlebandpseudocolor",
        band=str(band),
        classificationMin=str(minimum),
        classificationMax=str(maximum),
    )
    shader = ET.SubElement(
        ET.SubElement(node, "rastershader"),
        "colorrampshader",
        colorRampType=mode,
        minimumValue=str(minimum),
        maximumValue=str(maximum),
        classificationMode="1",
        clip="0",
        labelPrecision="6",
    )
    ramp = ET.SubElement(shader, "colorramp", name="[source]", type="gradient")
    span = maximum - minimum
    stops = ":".join(
        f"{(item.value - minimum) / span};{_color(item.color)};rgb;ccw"
        for item in classes
        if span and minimum < item.value < maximum
    )
    _options(
        ramp,
        color1=_color(classes[0].color),
        color2=_color(classes[-1].color),
        discrete=int(mode == "DISCRETE"),
        stops=stops,
        rampType="gradient",
    )
    for item in classes:
        ET.SubElement(
            shader,
            "item",
            value=str(item.value),
            color=item.color.hex_rgb,
            alpha=str(item.color.rgba[3]),
            label=item.label or str(item.value),
        )


def to_qml(document: m.LayerDocument | m.Layer) -> str:
    """Return a QGIS named style for one feature or raster layer."""
    layer = single_layer(document, "QML")
    root = ET.Element(
        "qgis",
        version="4.4.1-Auckland",
        layerType="Vector" if isinstance(layer, m.FeatureLayer) else "Raster",
        styleCategories="AllStyleCategories",
        hasScaleBasedVisibilityFlag=str(
            int(bool(layer.scales.min_scale or layer.scales.max_scale))
        ),
        minScale=str(layer.scales.min_scale or 100000000),
        maxScale=str(layer.scales.max_scale),
    )
    if isinstance(layer, m.FeatureLayer):
        _vector(root, layer)
    else:
        _raster(root, layer)
    return xml(root, '<!DOCTYPE qgis PUBLIC "http://mrcc.com/qgis.dtd" "SYSTEM">\n')


def to_qml_layers(
    document: m.LayerDocument | m.Layer, *, include_hidden: bool = True
) -> dict[str, str]:
    """Return named styles keyed by their unique layer paths."""
    return {
        name: to_qml(layer)
        for name, layer in named_layers(document, include_hidden=include_hidden)
    }
