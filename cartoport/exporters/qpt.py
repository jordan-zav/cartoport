"""Serialize a print layout as a native QGIS template without importing QGIS."""

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

from ..exceptions import LyrFormatError, UnsupportedLyrFeatureError
from ..models import LayoutDocument
from .common import xml
from .qml import _symbol

# QgsLayoutItemRegistry type IDs, verified with QGIS saveAsTemplate().
_TYPES = {
    "group": 65637,
    "page": 65638,
    "map_frame": 65639,
    "picture": 65640,
    "north_arrow": 65640,
    "text": 65641,
    "legend": 65642,
    "graphic": 65643,
    "line": 65645,
    "scale_bar": 65646,
}
_SHAPES = {"ellipse": "0", "rectangle": "1", "triangle": "2"}
_DISTANCE_UNITS = {
    "meter": "meters",
    "kilometer": "km",
    "foot": "feet",
    "foot_us": "feet us survey",
    "mile": "mi",
    "yard": "yd",
    "nauticalmile": "nautical miles",
    "centimeter": "cm",
    "millimeter": "mm",
}


def _uid(name, key):
    return "{" + str(uuid5(NAMESPACE_URL, f"cartoport/qpt/{name}/{key}")) + "}"


def _num(value):
    return f"{value:.15g}"


def _mm(x, y):
    return f"{_num(x)},{_num(y)},mm"


def _item(
    parent,
    kind,
    uid,
    name,
    x,
    y,
    width,
    height,
    *,
    page_y=0,
    z=0,
    group="",
    rotation=0,
    visible=True,
):
    if kind not in _TYPES:
        raise UnsupportedLyrFeatureError("Unsupported layout item", feature=kind)
    item = ET.SubElement(
        parent,
        "LayoutItem",
        {
            "type": str(_TYPES[kind]),
            "uuid": uid,
            "templateUuid": uid,
            "id": name,
            "groupUuid": group,
            "position": _mm(x, y + page_y),
            "positionOnPage": _mm(x, y),
            "size": _mm(width, height),
            "itemRotation": _num(rotation),
            "referencePoint": "0",
            "visibility": "1" if visible else "0",
            "zValue": str(z),
            "opacity": "1",
            "frame": "false",
            "outlineWidthM": "0.3,mm",
            "background": "true" if kind in {"page", "map_frame"} else "false",
        },
    )
    for tag, channel in (("FrameColor", "0"), ("BackgroundColor", "255")):
        ET.SubElement(item, tag, red=channel, green=channel, blue=channel, alpha="255")
    ET.SubElement(item, "LayoutObject")
    return item


def _fill(parent, *, page=False):
    symbol = ET.SubElement(parent, "symbol", type="fill", name="", alpha="1")
    layer = ET.SubElement(
        symbol,
        "layer",
        {
            "class": "SimpleFill",
            "enabled": "1",
            "pass": "0",
            "locked": "0",
        },
    )
    options = ET.SubElement(layer, "Option", type="Map")
    for key, value in {
        "color": "255,255,255,255" if page else "255,255,255,0",
        "style": "solid",
        "outline_color": "0,0,0,255",
        "outline_style": "no" if page else "solid",
        "outline_width": "0.3",
        "outline_width_unit": "MM",
        "joinstyle": "miter",
    }.items():
        ET.SubElement(options, "Option", name=key, value=value, type="QString")


def _map_extent(element):
    props = element.properties
    if "extent" in props:
        return props["extent"]
    if "center" not in props or not props.get("scale"):
        return None
    x, y = props["center"]
    wkid = props.get("wkid")
    wkt = props.get("wkt", "")
    if wkid == 4326 and abs(y) < 89:
        metres_x = 111319.49 * math.cos(math.radians(y))
        metres_y = 111132.95
    elif wkid in {3857, 102100, 102113} or (
        wkid is not None and (32601 <= wkid <= 32660 or 32701 <= wkid <= 32760)
    ):
        metres_x = metres_y = 1
    elif wkt.startswith(("PROJCS[", "PROJCRS[")) and (
        units := re.findall(r'(?:LENGTHUNIT|\bUNIT)\["[^"]+",\s*([\d.eE+-]+)', wkt)
    ):
        metres_x = metres_y = float(units[-1])
        if not math.isfinite(metres_x) or metres_x <= 0:
            return None
    else:
        return None
    dx = element.width_mm * props["scale"] / (2000 * metres_x)
    dy = element.height_mm * props["scale"] / (2000 * metres_y)
    bounds = x - dx, y - dy, x + dx, y + dy
    if dx > 0 and dy > 0 and all(map(math.isfinite, bounds)):
        return bounds
    return None


def _write_map(item, element):
    props = element.properties
    item.set("mapRotation", _num(props.get("map_rotation", 0)))
    item.set("keepLayerSet", "false")
    if extent := _map_extent(element):
        ET.SubElement(
            item,
            "Extent",
            {
                key: _num(value)
                for key, value in zip(("xmin", "ymin", "xmax", "ymax"), extent)
            },
        )
    if props.get("wkid") or props.get("wkt"):
        crs = ET.SubElement(
            ET.SubElement(item, "crs"), "spatialrefsys", nativeFormat="Wkt"
        )
        if wkt := props.get("wkt"):
            ET.SubElement(crs, "wkt").text = wkt
        elif wkid := props.get("wkid"):
            wkid = 3857 if wkid in {102100, 102113} else wkid
            ET.SubElement(crs, "srsid").text = str(wkid)
            ET.SubElement(crs, "authid").text = f"EPSG:{wkid}"
    ET.SubElement(item, "LayerSet")


def _write_picture(item, props, kind, map_uid):
    path = props.get("path", "")
    if kind == "north_arrow":
        path = "arrows/NorthArrow_04.svg"
        item.set("northMode", "1" if props.get("true_north") else "0")
        item.set("northOffset", _num(props.get("north_offset", 0)))
        item.set("mapUuid", map_uid)
    elif path and ":" not in path and not path.startswith(("/", "\\", ".", "@")):
        path = "./" + path
    if path.startswith("data:image/") and ";base64," in path:
        path = "base64:" + path.split(";base64,", 1)[1]
    item.set("file", path)
    item.set(
        "mode", "2"
    )  # Qgis::PictureFormat::Unknown lets QGIS detect the image type.
    item.set("resizeMode", "0")


def _write_content(item, element, map_uid):
    props = element.properties
    kind = element.kind
    if kind == "map_frame":
        _write_map(item, element)
    elif kind == "text":
        item.attrib.update(
            labelText=props.get("text", ""),
            htmlState="0",
            halign="1",
            valign="32",
            marginX="0",
            marginY="0",
        )
        ET.SubElement(
            item,
            "text-style",
            {
                "fontFamily": props.get("font_family", "Sans Serif"),
                "fontSize": _num(props.get("font_size_pt", 10)),
                "fontSizeUnit": "Point",
                "textColor": "0,0,0,255",
                "textOpacity": "1",
            },
        )
    elif kind == "legend":
        item.attrib.update(
            {
                "title": props.get("title", ""),
                "map_uuid": map_uid,
                "syncMode": "AllProjectLayers",
                "resizeToContents": "0",
                "columnCount": "1",
            }
        )
    elif kind == "scale_bar":
        division = props.get("division", 0)
        item.attrib.update(
            {
                "mapUuid": map_uid,
                "style": props.get("style", "Single Box"),
                "height": "3",
                "numSegments": _num(props.get("divisions", 2) or 2),
                "numSegmentsLeft": _num(props.get("divisionsBeforeZero", 0)),
                "numSubdivisions": _num(props.get("subdivisions", 1) or 1),
                "numUnitsPerSegment": _num(division),
                "numMapUnitsPerScaleBarUnit": "1",
                "segmentSizeMode": "0" if division else "1",
                "minBarWidth": "10",
                "maxBarWidth": _num(max(20, element.width_mm)),
                "unitType": _DISTANCE_UNITS.get(props.get("units"), "meters"),
                "unitLabelString": props.get("unit_label", ""),
            }
        )
    elif kind in {"picture", "north_arrow"}:
        _write_picture(item, props, kind, map_uid)
    elif kind == "line":
        item.set("version", "2")
        _symbol(item, props["symbol"], "")
        nodes = ET.SubElement(item, "nodes")
        for x, y in props["paths"][0]:
            ET.SubElement(nodes, "node", x=_num(x), y=_num(y))
    elif kind == "graphic":
        item.set("shapeType", _SHAPES[props.get("shape", "rectangle")])
        item.set("cornerRadiusMeasure", "0,mm")
        _fill(item)


def _walk(elements, parent=""):
    for index, element in enumerate(elements):
        key = f"{parent}/{index}"
        if element.kind == "line" and len(element.properties["paths"]) > 1:
            for part, path in enumerate(element.properties["paths"]):
                props = {**element.properties, "paths": (path,)}
                yield f"{key}/part{part}", parent, replace(element, properties=props)
        else:
            yield key, parent, element
        if element.kind == "group":
            yield from _walk(element.properties.get("elements", ()), key)


def to_qpt(layout: LayoutDocument) -> str:
    """Return QGIS Print Layout template XML using millimetre layout units.

    Map frames use layers supplied by the target QGIS project. Pictures keep
    their source references and marker north arrows use a bundled QGIS SVG.
    """
    if not layout.pages:
        raise LyrFormatError("Cannot export a layout without pages", stream_name="QPT")
    root = ET.Element("Layout", name=layout.name, units="mm", printResolution="300")
    collection = ET.SubElement(root, "PageCollection")
    _fill(collection, page=True)
    offsets = []
    offset = 0
    for index, page in enumerate(layout.pages):
        offsets.append(offset)
        item = _item(
            collection,
            "page",
            _uid(layout.name, f"page/{index}"),
            page.name,
            0,
            0,
            page.width_mm,
            page.height_mm,
            page_y=offset,
        )
        _fill(item, page=True)
        offset += page.height_mm + 10  # QGIS page spacing in layout units.
    ET.SubElement(collection, "GuideCollection", visible="1")
    entries = list(_walk(layout.elements))
    uids = {key: _uid(layout.name, key) for key, _, _ in entries}
    maps = [uids[key] for key, _, element in entries if element.kind == "map_frame"]
    by_name = {}
    for key, _, element in entries:
        if element.kind == "map_frame":
            by_name.setdefault(element.name, uids[key])
            if uri := element.properties.get("uri"):
                by_name.setdefault(uri, uids[key])
    groups = {}
    for z, (key, parent, element) in enumerate(entries):
        props = element.properties
        item = _item(
            root,
            element.kind,
            uids[key],
            element.name,
            element.x_mm,
            element.y_mm,
            element.width_mm,
            element.height_mm,
            page_y=offsets[props.get("page_index", 0)],
            z=len(entries) - z,
            group=uids.get(parent, ""),
            rotation=element.rotation,
            visible=element.visible,
        )
        if parent:
            ET.SubElement(groups[parent], "ComposerItemGroupElement", uuid=uids[key])
        if element.kind == "group":
            groups[key] = item
        reference = props.get("map_frame")
        map_uid = (
            by_name.get(reference, "")
            if reference
            else maps[0]
            if len(maps) == 1
            else ""
        )
        _write_content(item, element, map_uid)
    return xml(root)
