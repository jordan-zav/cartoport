"""Write a QGIS style library without importing QGIS."""

from collections import defaultdict
from dataclasses import replace
from xml.etree import ElementTree as ET

from .. import models as m
from .qml import TRANSPARENT, _color, _ramp, _symbol


def _text_format(parent, name, symbol):
    node = ET.SubElement(parent, "textformat", name=name)
    color = next(
        (part.color for part in symbol.layers if isinstance(part, m.Fill)), m.BLACK
    )
    style = ET.SubElement(
        node,
        "text-style",
        fontFamily=symbol.font_family,
        namedStyle=symbol.font_style,
        fontSize=str(symbol.size_pt),
        fontSizeUnit="Point",
        fontItalic=str(int("italic" in symbol.font_style.casefold())),
        textColor=_color(replace(color, alpha=1)),
        textOpacity=str(color.alpha),
    )
    halo = next(
        (part.color for part in symbol.halo_layers if isinstance(part, m.Fill)), None
    )
    if halo is not None and symbol.halo_size_pt > 0:
        ET.SubElement(
            style,
            "text-buffer",
            bufferDraw="1",
            bufferColor=_color(replace(halo, alpha=1)),
            bufferSize=str(symbol.halo_size_pt),
            bufferSizeUnits="Point",
            bufferOpacity=str(halo.alpha),
        )
    return node


def _style_symbol(parent, name, symbol):
    # QGIS drops symbols with zero layers on import. Keep them invisible.
    if not symbol.layers:
        layer = {
            "fill": m.Fill(TRANSPARENT, style="no"),
            "line": m.Line(TRANSPARENT, style="no"),
            "marker": m.Marker(TRANSPARENT),
        }[symbol.type]
        symbol = replace(symbol, layers=(layer,))
    return _symbol(parent, symbol, name)


def to_qgis_style_xml(library: m.StyleLibrary) -> str:
    """Export symbols, text formats, and color ramps as QGIS style XML.

    Standalone colors become constant ramps. Repeated names gain a numeric
    suffix within their QGIS entity type so every item remains importable.
    """
    root = ET.Element("qgis_style", version="2")
    symbols = ET.SubElement(root, "symbols")
    ramps = ET.SubElement(root, "colorramps")
    text_formats = ET.SubElement(root, "textformats")
    for tag in ("labelsettings", "legendpatchshapes", "symbols3d", "materialsettings"):
        ET.SubElement(root, tag)

    reserved = {item.name for item in library.items}
    names = defaultdict(set)
    for item in library.items:
        value = item.value
        if isinstance(value, m.TextSymbol):
            parent = text_formats
        elif isinstance(value, m.Symbol):
            parent = symbols
        elif isinstance(value, (m.Color, m.ColorRamp)):
            parent = ramps
        else:
            continue
        base = item.name or item.key or item.class_name or "Style item"
        name = base
        index = 2
        while name in names[parent] or (name != base and name in reserved):
            name = f"{base} ({index})"
            index += 1
        names[parent].add(name)
        if isinstance(value, m.TextSymbol):
            node = _text_format(parent, name, value)
        elif isinstance(value, m.Symbol):
            node = _style_symbol(parent, name, value)
        elif isinstance(value, m.Color):
            node = _ramp(parent, name, value, value, ())
        else:
            if not value.stops:
                continue
            node = _ramp(
                parent,
                name,
                value.stops[0].color,
                value.stops[-1].color,
                value.stops[1:-1],
                discrete=int(isinstance(value, m.PaletteColorRamp)),
            )
        node.set("tags", ",".join(item.tags))
    ET.indent(root)
    return "<!DOCTYPE qgis_style>\n" + ET.tostring(root, encoding="unicode") + "\n"
