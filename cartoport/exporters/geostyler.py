"""Export GeoStyler Style JSON, one style per renderable layer."""

import json
from dataclasses import replace

from .. import models as m
from .common import (
    dash_array,
    font_mark_name,
    hash_marker,
    label_field,
    line_parts,
    named_layers,
    parts,
    single_layer,
    stretch_stops,
    unsupported,
    where_filter,
)

PT_TO_PX = 96 / 72
HATCHES = {
    "horizontal": "shape://horline",
    "vertical": "shape://vertline",
    "f_diagonal": "shape://slash",
    "b_diagonal": "shape://backslash",
    "cross": "shape://plus",
    "diagonal_x": "shape://times",
}


def _combine(operator, terms):
    return terms[0] if len(terms) == 1 else [operator, *terms]


def _outline(line, opacity, prefix):
    result = {
        prefix + "Color": line.color.hex_rgb,
        prefix + "Width": line.width_pt * PT_TO_PX,
        prefix + "Opacity": line.color.alpha * opacity,
    }
    if (dash := dash_array(line)) and prefix == "outline":
        result["outlineDasharray"] = dash
    return result


def _mark(marker, opacity):
    if isinstance(marker, m.VectorMarker):
        raise unsupported(
            "Composite vector marker export is available in QGIS styles", marker.kind
        )
    result = {
        "kind": "Mark",
        "wellKnownName": font_mark_name(marker)
        if isinstance(marker, m.FontMarker)
        else marker.shape,
        "color": marker.color.hex_rgb,
        "opacity": marker.color.alpha * opacity,
        "radius": marker.size_pt * PT_TO_PX / 2,
        "rotate": marker.angle,
    }
    if isinstance(marker, m.FontMarker) and (
        marker.font_style != "Regular" or marker.scale != (1, 1)
    ):
        result["cartoPortFont"] = {"style": marker.font_style, "scale": marker.scale}
    if any(marker.offset_pt):
        result["offset"] = [value * PT_TO_PX for value in marker.offset_pt]
    if marker.outline and marker.outline.style != "no":
        result.update(_outline(marker.outline, opacity, "stroke"))
    return result


def _symbolizers(symbol, opacity):
    for part in parts(symbol.layers):
        if isinstance(part, (m.Fill, m.LineFill, m.MarkerFill, m.GradientFill)):
            color = part.color or m.BLACK
            style = part.style if isinstance(part, m.Fill) else "solid"
            if isinstance(part, m.GradientFill):
                color = part.ramp.stops[0].color
            result = {
                "kind": "Fill",
                "color": color.hex_rgb,
                "fillOpacity": color.alpha * opacity
                if style == "solid" and part.color
                else 0,
            }
            if isinstance(part, m.GradientFill):
                result["fillOpacity"] = color.alpha * opacity
            elif isinstance(part, m.LineFill):
                result["cartoPortBackgroundOpacity"] = result.pop("fillOpacity")
                stroke = next(iter(line_parts(part.line)), m.Line())
                result["graphicFill"] = _mark(
                    m.Marker(
                        stroke.color,
                        part.separation_pt,
                        "shape://horline",
                        part.angle,
                        outline=stroke,
                    ),
                    opacity,
                )
            elif isinstance(part, m.MarkerFill):
                result["cartoPortBackgroundOpacity"] = result.pop("fillOpacity")
                marker, *other_markers = parts((part.marker,))
                result["graphicFill"] = _mark(marker, opacity)
            elif style in HATCHES:
                del result["fillOpacity"]
                result["graphicFill"] = _mark(
                    m.Marker(color, 6, HATCHES[style]), opacity
                )
            outlines = [line for line in line_parts(part.outline) if line.style != "no"]
            if outlines:
                result.update(_outline(outlines[0], opacity, "outline"))
            yield result
            if isinstance(part, m.MarkerFill):
                for marker in other_markers:
                    yield {
                        "kind": "Fill",
                        "cartoPortBackgroundOpacity": 0,
                        "graphicFill": _mark(marker, opacity),
                    }
            for outline in outlines[1:]:
                yield {
                    "kind": "Fill",
                    "fillOpacity": 0,
                    **_outline(outline, opacity, "outline"),
                }
        elif (
            isinstance(part, m.HashLine) and part.hash_symbol and symbol.type == "line"
        ):
            yield {
                "kind": "Line",
                "opacity": 0,
                "graphicStroke": _mark(hash_marker(part), opacity),
                "graphicStrokeInterval": part.hash_interval_pt * PT_TO_PX,
                "perpendicularOffset": part.offset_pt * PT_TO_PX,
            }
        elif isinstance(part, m.Line) and part.style != "no":
            if symbol.type == "fill":
                yield {
                    "kind": "Fill",
                    "fillOpacity": 0,
                    **_outline(part, opacity, "outline"),
                }
            else:
                result = {
                    "kind": "Line",
                    "color": part.color.hex_rgb,
                    "width": part.width_pt * PT_TO_PX,
                    "opacity": part.color.alpha * opacity,
                }
                if dash := dash_array(part):
                    result["dasharray"] = dash
                if part.offset_pt:
                    result["perpendicularOffset"] = part.offset_pt * PT_TO_PX
                yield result
        elif isinstance(part, (m.Marker, m.FontMarker, m.VectorMarker)):
            yield _mark(part, opacity)
        elif isinstance(part, m.MarkerLine):
            for marker in parts((part.marker,)):
                result = {
                    "kind": "Line",
                    "opacity": 0,
                    "graphicStroke": _mark(marker, opacity),
                    "graphicStrokeInterval": part.interval_pt * PT_TO_PX,
                }
                if part.offset_along_line_pt:
                    result["graphicStrokeOffset"] = part.offset_along_line_pt * PT_TO_PX
                if part.offset_pt:
                    result["perpendicularOffset"] = part.offset_pt * PT_TO_PX
                if not part.angle_to_line:
                    result["graphicStrokeRotate"] = False
                yield result


def _vector(layer):
    renderer = layer.renderer
    opacity = layer.opacity

    def rule(name, symbol, condition=None):
        symbolizers = list(_symbolizers(symbol, opacity))
        if not symbolizers:
            kind = {"fill": "Fill", "line": "Line", "marker": "Mark"}[symbol.type]
            symbolizers.append({"kind": kind, "opacity": 0})
        result = {"name": name, "symbolizers": symbolizers}
        if condition:
            result["filter"] = condition
        return result

    if isinstance(renderer, m.SimpleRenderer):
        yield rule(renderer.label or layer.name, renderer.symbol)
    elif isinstance(renderer, m.UniqueValueRenderer):
        conditions = []
        for entry in renderer.classes:
            if not entry.values:
                continue
            condition = _combine(
                "||",
                [
                    _combine(
                        "&&",
                        [
                            ["==", field, value]
                            for field, value in zip(renderer.fields, row)
                        ],
                    )
                    for row in entry.values
                ],
            )
            conditions.append(condition)
            yield rule(entry.label, entry.symbol, condition)
        if renderer.default_symbol is not None:
            default = ["!", _combine("||", conditions)] if conditions else None
            yield rule(renderer.default_label, renderer.default_symbol, default)
    elif isinstance(renderer, m.ClassBreaksRenderer):
        for entry in renderer.classes:
            condition = [
                "&&",
                [">=" if entry.include_lower else ">", renderer.field, entry.lower],
                ["<=" if entry.include_upper else "<", renderer.field, entry.upper],
            ]
            yield rule(entry.label, entry.symbol, condition)
    elif renderer is not None or not layer.labels_enabled:
        raise unsupported("No supported vector renderer", "renderer")
    if layer.labels_enabled:
        for label in layer.labels:
            field = label_field(label.expression)
            if not label.enabled or not field:
                continue
            condition = where_filter(label.where) if label.where else None
            color = label.color or m.BLACK
            result = {
                "name": label.name,
                "symbolizers": [
                    {
                        "kind": "Text",
                        "label": "{{" + field + "}}",
                        "color": color.hex_rgb,
                        "opacity": color.alpha * opacity,
                        "font": [label.font_family or "Arial"],
                        "size": (label.size_pt or 10) * PT_TO_PX,
                        "fontWeight": "bold" if label.bold else "normal",
                    }
                ],
            }
            if condition:
                result["filter"] = condition
            yield result


def _raster(layer):
    renderer = layer.renderer
    result = {"kind": "Raster", "opacity": layer.opacity}
    if isinstance(renderer, m.RasterRgbRenderer):
        result["channelSelection"] = {
            f"{key}Channel": {
                "sourceChannelName": str(getattr(renderer, f"{key}_band"))
            }
            for key in ("red", "green", "blue")
        }
    else:
        if isinstance(renderer, m.RasterStretchRenderer):
            mode, classes = "ramp", stretch_stops(renderer)
        elif isinstance(renderer, m.RasterClassifyRenderer):
            mode, classes = "intervals", renderer.classes
            if renderer.minimum is None or renderer.thresholds_belong_to != "preceding":
                raise unsupported(
                    "GeoStyler cannot preserve unbounded or succeeding intervals",
                    "ColorMap",
                )
            if classes:
                classes = (m.RasterClass(renderer.minimum, classes[0].color), *classes)
        elif isinstance(renderer, m.RasterUniqueValueRenderer):
            mode, classes = "values", renderer.classes
        else:
            raise unsupported("No supported raster renderer", "colorizer")
        result["channelSelection"] = {
            "grayChannel": {"sourceChannelName": str(renderer.band)}
        }
        result["colorMap"] = {
            "type": mode,
            "colorMapEntries": [
                {
                    "color": item.color.hex_rgb,
                    "quantity": item.value,
                    "opacity": item.color.alpha,
                    "label": item.label,
                }
                for item in classes
            ],
        }
        if mode == "intervals":
            result["colorMap"]["cartoPortMinimumAnchor"] = True
    if renderer.nodata_color is not None:
        result["nodata"] = {
            "color": renderer.nodata_color.hex_rgb,
            "opacity": renderer.nodata_color.alpha,
        }
    return {"name": layer.name, "symbolizers": [result]}


def _style(layer):
    rules = (
        list(_vector(layer)) if isinstance(layer, m.FeatureLayer) else [_raster(layer)]
    )
    scales = {
        key: value
        for key, value in (
            ("min", layer.scales.max_scale),
            ("max", layer.scales.min_scale),
        )
        if value > 0
    }
    if scales:
        for rule in rules:
            rule["scaleDenominator"] = scales
    return {"name": layer.name, "rules": rules}


def to_geostyler(document: m.LayerDocument | m.Layer, *, indent: int | None = 2) -> str:
    """Serialize a single feature or raster layer as GeoStyler Style JSON."""
    return (
        json.dumps(
            _style(single_layer(document, "GeoStyler")),
            ensure_ascii=False,
            allow_nan=False,
            indent=indent,
        )
        + "\n"
    )


def to_geostyler_layers(
    document: m.LayerDocument | m.Layer,
    *,
    include_hidden: bool = True,
) -> dict[str, dict]:
    """Return GeoStyler styles keyed by their unique layer paths."""
    styles = {
        name: _style(layer)
        for name, layer in named_layers(document, include_hidden=include_hidden)
    }
    hierarchy = {}
    has_groups = False
    for path, layer in named_layers(
        document, include_hidden=include_hidden, include_groups=True, inherit=False
    ):
        if isinstance(layer, m.GroupLayer):
            has_groups = True
            hierarchy[path] = {
                "name": layer.name,
                "visibility": layer.visibility,
                "opacity": layer.opacity,
                "scales": [layer.scales.min_scale, layer.scales.max_scale],
                "group": True,
            }
        else:
            own_style = _style(replace(layer, opacity=1))
            data = {"visibility": layer.visibility, "opacity": layer.opacity}
            if own_style != styles[path]:
                data["style"] = own_style
            hierarchy[path] = data
    if has_groups or any(not data["visibility"] for data in hierarchy.values()):
        if not styles:
            styles[""] = {"name": "", "rules": []}
        next(iter(styles.values()))["cartoPortHierarchy"] = list(hierarchy.items())
    return styles
