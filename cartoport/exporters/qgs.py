"""Write native QGIS projects without importing QGIS."""

import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .. import models as m
from ..datasource import absolute_source, local_source
from .common import named_layers, text, xml
from .qml import _raster, _vector

_DOCTYPE = '<!DOCTYPE qgis PUBLIC "http://mrcc.com/qgis.dtd" "SYSTEM">\n'


def _crs(parent: ET.Element, tag: str, reference: m.SpatialReferenceInfo) -> None:
    node = ET.SubElement(
        ET.SubElement(parent, tag), "spatialrefsys", nativeFormat="Wkt"
    )
    text(node, "wkt", reference.wkt)
    if not reference.wkt and (code := reference.latest_wkid or reference.wkid):
        text(node, "authid", f"EPSG:{code}")


def _check_state(layer: m.Layer) -> str:
    return "Qt::Checked" if layer.visibility else "Qt::Unchecked"


def _map_layer(parent, layer, identifier, provider, source):
    vector = isinstance(layer, m.FeatureLayer)
    node = ET.SubElement(
        parent,
        "maplayer",
        type="vector" if vector else "raster",
        layerType="Vector" if vector else "Raster",
        styleCategories="AllStyleCategories",
        hasScaleBasedVisibilityFlag=str(
            int(bool(layer.scales.min_scale or layer.scales.max_scale))
        ),
        minScale=str(layer.scales.min_scale or 100000000),
        maxScale=str(layer.scales.max_scale),
    )
    text(node, "id", identifier)
    text(node, "datasource", source)
    text(node, "layername", layer.name)
    text(node, "provider", provider)
    if layer.spatial_reference:
        _crs(node, "srs", layer.spatial_reference)
    if layer.extent:
        extent = ET.SubElement(node, "extent")
        for key, value in zip(("xmin", "ymin", "xmax", "ymax"), layer.extent):
            text(extent, key, value)

    if vector:
        geometry = layer.geometry_type.lower().removeprefix("esrigeometry")
        node.set(
            "geometry",
            {
                "marker": "Point",
                "point": "Point",
                "multipoint": "Point",
                "line": "Line",
                "polyline": "Line",
                "linestring": "Line",
                "multilinestring": "Line",
                "fill": "Polygon",
                "polygon": "Polygon",
                "multipolygon": "Polygon",
            }.get(geometry, "Unknown"),
        )
        text(
            node,
            "subsetString",
            layer.datasource.definition_query if layer.datasource else "",
        )
        _vector(node, layer, allow_default=True)
    else:
        _raster(node, layer, allow_default=True)


def _references(layers):
    for layer in layers:
        if layer.spatial_reference:
            yield layer.spatial_reference
        if isinstance(layer, m.GroupLayer):
            yield from _references(layer.layers)


def to_qgs(
    document: m.LayerDocument | m.Layer,
    *,
    base_dir: Path | str | None = None,
    title: str = "",
) -> str:
    """Return QGIS project XML, resolving relative data paths against base_dir."""
    roots = document.layers if isinstance(document, m.LayerDocument) else (document,)
    root = ET.Element("qgis", version="3.40.0", projectname=title)
    text(root, "title", title)
    references = list(_references(roots))
    if reference := next((item for item in references if item.wkt), None) or next(
        (item for item in references if item.wkid or item.latest_wkid), None
    ):
        _crs(root, "projectCrs", reference)

    tree = ET.SubElement(root, "layer-tree-group")
    project_layers = ET.SubElement(root, "projectlayers")
    effective_layers = iter(layer for _, layer in named_layers(document))

    def visit(parent, layers):
        for layer in layers:
            attrs = {
                "name": layer.name,
                "checked": _check_state(layer),
                "expanded": "1",
            }
            if isinstance(layer, m.GroupLayer):
                group = ET.SubElement(parent, "layer-tree-group", attrs)
                visit(group, layer.layers)
            elif isinstance(layer, (m.FeatureLayer, m.RasterLayer)):
                effective = next(effective_layers)
                vector = isinstance(layer, m.FeatureLayer)
                provider = "ogr" if vector else "gdal"
                path, table = local_source(layer)
                path = absolute_source(path, base_dir)
                source = path
                if table:
                    source = (
                        f"{path}|layername={table}"
                        if vector
                        else f'OpenFileGDB:"{path}":{table}'
                    )
                if vector and layer.datasource and layer.datasource.definition_query:
                    source += "|subset=" + layer.datasource.definition_query
                identifier = f"cartoport_layer_{len(project_layers) + 1:08d}"
                ET.SubElement(
                    parent,
                    "layer-tree-layer",
                    attrs,
                    id=identifier,
                    providerKey=provider,
                    source=source,
                )
                _map_layer(project_layers, effective, identifier, provider, source)

    visit(tree, roots)
    project_layers.set("layercount", str(len(project_layers)))
    properties = ET.SubElement(root, "properties")
    if reference:
        spatial = ET.SubElement(properties, "SpatialRefSys")
        ET.SubElement(spatial, "ProjectionsEnabled", type="int").text = "1"
    paths = ET.SubElement(properties, "Paths")
    ET.SubElement(paths, "Absolute", type="bool").text = "true"
    return xml(root, _DOCTYPE)


def write_qgz(
    document: m.LayerDocument | m.Layer,
    path: Path | str,
    *,
    base_dir: Path | str | None = None,
    title: str = "",
) -> Path:
    """Write a compressed QGIS project containing one QGS member."""
    destination = Path(path)
    _write_qgz_xml(destination, to_qgs(document, base_dir=base_dir, title=title))
    return destination


def _write_qgz_xml(destination: Path, content: str, *, overwrite: bool = True) -> None:
    with ZipFile(
        destination, "w" if overwrite else "x", compression=ZIP_DEFLATED
    ) as archive:
        archive.writestr(destination.stem + ".qgs", content.encode("utf-8"))
