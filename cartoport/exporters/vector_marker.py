"""Serialize drawn marker graphics as a self-contained SVG."""

import base64
import xml.etree.ElementTree as ET

from .. import models as m
from .common import parts, unsupported


def _paint(color, name):
    red, green, blue, alpha = color.rgba
    return {
        name: f"#{red:02x}{green:02x}{blue:02x}",
        name + "-opacity": str(alpha / 255),
    }


def svg_base64(marker):
    x, y, width, height = marker.frame
    scale = max(width, height) / marker.size_pt
    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        viewBox=f"{x:.15g} {y:.15g} {width:.15g} {height:.15g}",
        width="100",
        height="100",
    )
    # CIM graphic order is top to bottom, whereas SVG paints in document order.
    for graphic in reversed(marker.graphics):
        for layer in parts(graphic.symbol.layers):
            attrs = {"d": graphic.path, "fill": "none"}
            if isinstance(layer, m.Line):
                attrs.update(_paint(layer.color, "stroke"))
                attrs["stroke-width"] = f"{layer.width_pt * scale:.15g}"
                if layer.dash_pattern_pt:
                    attrs["stroke-dasharray"] = " ".join(
                        f"{value * scale:.15g}" for value in layer.dash_pattern_pt
                    )
            elif isinstance(layer, m.Fill):
                if not graphic.closed:
                    continue
                attrs.update(_paint(layer.color, "fill"))
                attrs["fill-rule"] = "evenodd"
            else:
                raise unsupported("Unsupported vector marker paint", layer.kind)
            ET.SubElement(root, "path", attrs)
    return base64.b64encode(ET.tostring(root)).decode("ascii")
