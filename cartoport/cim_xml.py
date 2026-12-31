"""Read ArcGIS CIM XML into the structures used by the CIM reader."""

import re
import xml.etree.ElementTree as ET

from .lyrx_parser import MAX_DEPTH, _number

_XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
_ARRAYS = {
    "breaks",
    "classes",
    "colorRamps",
    "curvePaths",
    "curveRings",
    "dashTemplate",
    "effects",
    "fieldValues",
    "fields",
    "groups",
    "labelClasses",
    "layerDefinitions",
    "layers",
    "markerGraphics",
    "paths",
    "placementTemplate",
    "points",
    "rings",
    "symbolLayers",
    "values",
    "visualVariables",
    "weights",
}
_BOOLEANS = {
    "enable",
    "isDefaultSymbolVisible",
    "labelVisibility",
    "respectFrame",
    "showLabels",
    "useDefaultSymbol",
    "visibility",
    "visible",
}
_NUMBERS = {
    "angle",
    "height",
    "maxScale",
    "minScale",
    "minimumBreak",
    "rotation",
    "size",
    "transparency",
    "upperBound",
    "width",
    "x",
    "xmax",
    "xmin",
    "y",
    "ymax",
    "ymin",
}
_INTS = {"wkid", "latestWkid", "characterIndex", "bandIndex"}
_ACRONYMS = {
    "URI": "uRI",
    "WKID": "wkid",
    "LatestWKID": "latestWkid",
    "URL": "url",
    "WKT": "wkt",
    "WKT2": "wkt2",
}


class _NoDoctype(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("DTD declarations are unsupported in CIM XML")


def _local(name):
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _key(tag):
    name = _local(tag)
    return _ACRONYMS.get(name, name[:1].lower() + name[1:])


def _value(node, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("CIM XML nesting exceeds the supported depth")
    tag = _local(node.tag)
    key = _key(tag)
    kind = _local(node.get(_XSI + "type", tag))
    if node.get(_XSI + "nil") in {"1", "true"}:
        return None
    if kind.startswith("ArrayOf") or (key in _ARRAYS and kind == tag):
        return [_value(child, depth + 1) for child in node]
    if len(node) or kind.startswith("CIM"):
        value = {"type": kind} if kind.startswith("CIM") or kind != tag else {}
        for child in node:
            prop = _key(child.tag)
            if prop in value:
                raise ValueError(f"Repeated CIM XML property {prop}")
            value[prop] = _value(child, depth + 1)
        return value

    value = node.text or ""
    if kind == "boolean" or key in _BOOLEANS:
        if value.strip() not in {"0", "1", "false", "true"}:
            raise ValueError(f"Invalid XML boolean {key}")
        return value.strip() in {"1", "true"}
    if kind in {"int", "integer", "long", "short", "unsignedInt"} or key in _INTS:
        return int(value)
    if kind in {"double", "float", "decimal"} or key in _NUMBERS:
        return _number(value)
    return value.strip()


def read_cim_xml(data):
    """Decode namespace-qualified CIM objects, arrays and typed values."""
    node = ET.fromstring(data, parser=ET.XMLParser(target=_NoDoctype()))
    kind = _local(node.get(_XSI + "type", node.tag))
    if not kind.startswith("CIM"):
        return None
    result = _value(node)
    if kind == "CIMMap" and "version" not in result:
        namespace = node.tag.split("}", 1)[0]
        if match := re.search(r"/ArcGIS/([0-9]+\.[0-9]+\.[0-9]+)$", namespace):
            result["version"] = match[1]
    return result
