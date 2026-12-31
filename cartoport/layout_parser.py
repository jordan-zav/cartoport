"""Read ArcGIS Pro print layouts using the public CIM JSON schema."""

import json
import math
from pathlib import Path

from .exceptions import LyrError, LyrFormatError, UnsupportedLyrFeatureError
from .lyrx_parser import CimReader, _number
from .models import LayoutDocument, LayoutElement, LayoutPage

_MM = {"inch": 25.4, "millimeter": 1, "centimeter": 10, "point": 25.4 / 72}
_ELEMENT_KINDS = {
    "CIMMapFrame": "map_frame",
    "CIMTextElement": "text",
    "CIMTextGraphic": "text",
    "CIMParagraphTextGraphic": "text",
    "CIMLegend": "legend",
    "CIMScaleLine": "scale_bar",
    "CIMScaleBar": "scale_bar",
    "CIMMarkerNorthArrow": "north_arrow",
    "CIMPictureElement": "picture",
    "CIMPictureGraphic": "picture",
    "CIMGraphicElement": "graphic",
    "CIMLineGraphic": "line",
    "CIMGroupElement": "group",
}
_SHAPES = {
    "CIMRectangleGraphic": "rectangle",
    "CIMPolygonGraphic": "rectangle",
    "CIMEllipseGraphic": "ellipse",
    "CIMCircleGraphic": "ellipse",
    "CIMTriangleGraphic": "triangle",
}


def _object(value, label):
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be an object")
    return value


def _array(value, label):
    if not isinstance(value, list):
        raise TypeError(f"{label} must be an array")
    return value


def _numeric(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _string(value, label):
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    return value


def _unit_name(value):
    if isinstance(value, dict):
        value = (
            value.get("name")
            or value.get("unitName")
            or value.get("uwkid")
            or value.get("unitCode")
        )
    codes = {
        9001: "meter",
        9002: "foot",
        9003: "foot_us",
        9036: "kilometer",
        9093: "mile",
        9096: "yard",
        9030: "nauticalmile",
        109008: "inch",
        1025: "millimeter",
        1033: "centimeter",
    }
    if type(value) is int:
        return codes.get(value, str(value))
    return _string(value, "unit").casefold().removeprefix("esri").rstrip("s")


def _unsupported(feature):
    return UnsupportedLyrFeatureError(
        "Unsupported layout feature", stream_name="PAGX", feature=feature
    )


def _page(data, index, default_units):
    node = _object(data, "page")
    unit = _unit_name(node.get("units", default_units))
    if unit not in _MM:
        raise _unsupported(f"page units {unit}")
    factor = _MM[unit]
    width = _numeric(node["width"], "page width") * factor
    height = _numeric(node["height"], "page height") * factor
    if not (0 < width < math.inf and 0 < height < math.inf):
        raise ValueError("page dimensions must be positive and finite")
    orientation = node.get("orientation", "Landscape" if width > height else "Portrait")
    if orientation not in ("Portrait", "Landscape"):
        raise _unsupported(f"page orientation {orientation}")
    if (orientation == "Landscape" and width < height) or (
        orientation == "Portrait" and width > height
    ):
        width, height = height, width
    return LayoutPage(
        _string(node.get("name", f"Page {index + 1}"), "page name"),
        width,
        height,
        orientation,
    ), factor


def _envelope(node):
    keys = ("xmin", "ymin", "xmax", "ymax")
    if any(key in node for key in keys):
        return tuple(_numeric(node[key], key) for key in keys)
    return None


def _geometry_bounds(geometry):
    node = _object(geometry, "geometry")
    if bounds := _envelope(node):
        return bounds
    for key in ("rings", "paths", "points"):
        if key in node:
            parts = _array(node[key], key)
            vertices = (
                parts
                if key == "points"
                else [vertex for part in parts for vertex in _array(part, key)]
            )
            if not vertices:
                raise ValueError("empty layout geometry")
            points = (_array(vertex, "vertex") for vertex in vertices)
            xs, ys = zip(
                *(
                    (_numeric(point[0], "geometry x"), _numeric(point[1], "geometry y"))
                    for point in points
                )
            )
            return min(xs), min(ys), max(xs), max(ys)
    x, y = (_numeric(node[key], key) for key in ("x", "y"))
    return x, y, x, y


def _placement(node, graphic, page, factor, kind):
    geometry = next(
        (
            owner[key]
            for owner, keys in (
                (node, ("frame", "geometry", "bounds")),
                (graphic, ("box", "polygon", "shape", "frame")),
            )
            for key in keys
            if key in owner
        ),
        None,
    )
    if geometry is None:
        x, y = (_numeric(node.get(key, 0), key) for key in ("x", "y"))
        w, h = (_numeric(node.get(key, 0), key) for key in ("width", "height"))
    else:
        x, y, right, top = _geometry_bounds(geometry)
        w, h = right - x, top - y
    x, y, w, h = (value * factor for value in (x, y, w, h))
    if w < 0 or h < 0:
        raise ValueError("element dimensions cannot be negative")
    # A point text graphic has no frame. Give it an editable label box.
    if kind == "text":
        w = w or 40
        h = h or 6
    top = page.height_mm - y - h
    if not all(map(math.isfinite, (x, top, w, h))):
        raise ValueError("element bounds must be finite")
    return x, top, w, h


def _line_geometry(graphic, page, factor):
    line = _object(graphic["line"], "line geometry")
    paths = tuple(
        tuple(
            (
                _numeric(point[0], "line x") * factor,
                page.height_mm - _numeric(point[1], "line y") * factor,
            )
            for point in _array(path, "line path")
        )
        for path in _array(line["paths"], "line paths")
    )
    if not paths or any(len(set(path)) < 2 for path in paths):
        raise ValueError("Each line path must have at least two distinct vertices")
    xs, ys = zip(*(point for path in paths for point in path))
    x, y = min(xs), min(ys)
    bounds = x, y, max(xs) - x, max(ys) - y
    if not all(map(math.isfinite, bounds)):
        raise ValueError("line bounds must be finite")
    return bounds, tuple(tuple((px - x, py - y) for px, py in path) for path in paths)


def _map_properties(node, maps):
    view = _object(node.get("view", {}), "map view")
    auto = _object(node.get("autoCamera", {}), "auto camera")
    camera = _object(
        view.get("camera", node.get("camera", auto.get("camera", {}))), "camera"
    )
    extent_node = _object(node.get("extent", auto.get("extent", {})), "extent")
    extent = _envelope(extent_node)
    if extent and (extent[0] >= extent[2] or extent[1] >= extent[3]):
        raise ValueError("map extent must have positive width and height")
    map_uri = _string(view.get("viewableObjectPath", node.get("mapURI", "")), "map URI")
    sr = _object(
        extent_node.get(
            "spatialReference", node.get("spatialReference", maps.get(map_uri, {}))
        ),
        "map spatial reference",
    )
    props = {
        "map_uri": map_uri,
        "uri": _string(node.get("URI", ""), "element URI"),
        # CIM camera heading is counterclockwise. QGIS map rotation is clockwise.
        "map_rotation": (
            _numeric(node["mapRotation"], "map rotation")
            if "mapRotation" in node
            else -_numeric(camera.get("heading", 0), "camera heading")
        ),
    }
    if extent:
        props["extent"] = extent
    scale = camera.get("scale", node.get("scale"))
    if scale is not None:
        scale = _numeric(scale, "map scale")
        if scale < 0:
            raise ValueError("map scale cannot be negative")
        if scale:
            props["scale"] = scale
    if "x" in camera and "y" in camera:
        props["center"] = tuple(_numeric(camera[key], key) for key in ("x", "y"))
    if wkid := sr.get("latestWkid", sr.get("wkid")):
        if type(wkid) is not int or wkid <= 0:
            raise ValueError("map WKID must be a positive integer")
        props["wkid"] = wkid
    if wkt := sr.get("wkt"):
        props["wkt"] = _string(wkt, "map WKT")
    return props


def _properties(node, graphic, kind, cim_type, maps):
    if kind == "map_frame":
        return _map_properties(node, maps)
    if kind == "text":
        text = _string(graphic.get("text", node.get("text", "")), "text")
        reference = _object(graphic.get("symbol", {}), "text symbol reference")
        symbol = _object(reference.get("symbol", reference), "text symbol")
        props = {"text": text}
        if family := symbol.get("fontFamilyName"):
            props["font_family"] = _string(family, "font family")
        if "height" in symbol:
            props["font_size_pt"] = _numeric(symbol["height"], "font height")
        return props
    if kind == "picture":
        for key in ("pictureURL", "sourceURL", "path"):
            if path := graphic.get(key, node.get(key)):
                return {"path": _string(path, "picture path")}
        return {"path": ""}
    if kind == "line":
        symbol = CimReader(True, None).symbol(graphic["symbol"])
        if symbol.type != "line":
            raise ValueError("Line graphics require a line symbol")
        return {"symbol": symbol}
    if kind == "graphic":
        shape = graphic.get("type", "CIMRectangleGraphic")
        if shape not in _SHAPES:
            raise _unsupported(shape)
        return {"shape": _SHAPES[shape]}
    props = {}
    if kind in {"legend", "scale_bar", "north_arrow"} and "mapFrame" in node:
        props["map_frame"] = _string(node["mapFrame"], "linked map frame")
    if kind == "legend":
        props["title"] = (
            _string(node.get("title", ""), "legend title")
            if node.get("showTitle", True)
            else ""
        )
    elif kind == "scale_bar":
        props["style"] = (
            "Line Ticks Middle" if cim_type == "CIMScaleLine" else "Single Box"
        )
        for key in ("division", "divisions", "divisionsBeforeZero", "subdivisions"):
            if key in node:
                value = _numeric(node[key], key)
                if value < 0 or (key != "division" and not value.is_integer()):
                    raise ValueError(f"invalid scale bar {key}")
                props[key] = value
        if "units" in node:
            props["units"] = _unit_name(node["units"])
        if "unitLabel" in node:
            props["unit_label"] = _string(node["unitLabel"], "scale bar units label")
    elif kind == "north_arrow":
        props["true_north"] = node.get("northType") in ("TrueNorth", 1)
        props["north_offset"] = _numeric(
            node.get("calibrationAngle", 0), "calibration angle"
        )
    return props


class _LayoutReader:
    def __init__(self, strict):
        self.strict = strict
        self.warnings = []
        self.maps = {}

    def recover(self, error):
        if self.strict:
            raise error
        self.warnings.append(str(error))

    def elements(self, nodes, pages, inherited_page=0):
        items = []
        for index, data in enumerate(_array(nodes, "elements")):
            try:
                node = _object(data, "element")
                items.append(self.element(node, pages, inherited_page))
            except LyrError as exc:
                self.recover(exc)
            except (ValueError, TypeError, IndexError, KeyError, OverflowError) as exc:
                self.recover(
                    LyrFormatError(
                        f"Malformed layout element: {exc}",
                        stream_name="PAGX",
                        feature=f"elements[{index}]",
                    )
                )
        return tuple(items)

    def element(self, node, pages, inherited_page):
        cim_type = _string(node["type"], "element type")
        if cim_type not in _ELEMENT_KINDS:
            raise _unsupported(cim_type)
        graphic = _object(node.get("graphic", node), "element graphic")
        graphic_type = graphic.get("type")
        kind = _ELEMENT_KINDS[cim_type]
        if kind == "graphic" and graphic_type in _ELEMENT_KINDS:
            nested_kind = _ELEMENT_KINDS[graphic_type]
            if nested_kind in {"text", "picture", "line"}:
                kind = nested_kind
        page_index = node.get("pageIndex", inherited_page)
        if type(page_index) is not int or page_index not in pages:
            raise ValueError("invalid pageIndex")
        page, factor, output_index = pages[page_index]
        props = _properties(node, graphic, kind, cim_type, self.maps)
        if output_index:
            props["page_index"] = output_index
        visible = node.get("visible", True)
        if not isinstance(visible, bool):
            raise TypeError("visible must be a boolean")
        if kind == "group":
            props["elements"] = self.elements(
                node.get("elements", []), pages, page_index
            )
        if kind == "line":
            bounds, props["paths"] = _line_geometry(graphic, page, factor)
        else:
            bounds = _placement(node, graphic, page, factor, kind)
        return LayoutElement(
            kind,
            _string(node.get("name", cim_type), "element name"),
            *bounds,
            visible,
            _numeric(node.get("rotation", 0), "element rotation"),
            props,
        )

    def document(self, root):
        root = _object(root, "document")
        if root.get("type") == "CIMLayoutDocument":
            node = _object(root["layoutDefinition"], "layoutDefinition")
            if node.get("type", "CIMLayout") != "CIMLayout":
                raise ValueError("layoutDefinition must be a CIMLayout")
        elif root.get("type") == "CIMLayout":
            node = root
        else:
            raise LyrFormatError(
                "Expected CIMLayoutDocument or CIMLayout", stream_name="PAGX"
            )
        for entry in _array(root.get("mapDefinitions", []), "mapDefinitions"):
            definition = _object(entry, "map definition")
            if uri := definition.get("URI"):
                self.maps[_string(uri, "map URI")] = definition.get(
                    "spatialReference", {}
                )
        pages = {}
        page_nodes = (
            _array(node["pages"], "pages") if "pages" in node else [node["page"]]
        )
        for index, data in enumerate(page_nodes):
            try:
                page, factor = _page(data, index, node.get("units", "Inch"))
                pages[index] = (page, factor, len(pages))
            except UnsupportedLyrFeatureError as exc:
                self.recover(exc)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                self.recover(
                    LyrFormatError(
                        f"Malformed layout page: {exc}",
                        stream_name="PAGX",
                        feature=f"pages[{index}]",
                    )
                )
        if not pages:
            raise LyrFormatError("Layout has no readable pages", stream_name="PAGX")
        elements = self.elements(node.get("elements", []), pages, next(iter(pages)))
        name = _string(node.get("name", root.get("name", "Layout")), "layout name")
        return LayoutDocument(
            name,
            tuple(value[0] for value in pages.values()),
            elements,
            "pagx",
            tuple(self.warnings),
        )


def parse_pagx(source: Path | str | bytes, *, strict: bool = True) -> LayoutDocument:
    """Read CIM layout JSON from a file path or bytes.

    Recoverable page and element errors become warnings in lenient mode.
    Invalid JSON produces an empty document with a warning in lenient mode.
    """
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        root = json.loads(
            data.decode("utf-8-sig"), parse_constant=_number, parse_float=_number
        )
    except (ValueError, RecursionError) as exc:
        error = LyrFormatError("Invalid layout JSON", stream_name="PAGX")
        if strict:
            raise error from exc
        return LayoutDocument("Layout", (), (), "pagx", (str(error),))
    try:
        return _LayoutReader(strict).document(root)
    except LyrError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise LyrFormatError(f"Malformed layout: {exc}", stream_name="PAGX") from exc
