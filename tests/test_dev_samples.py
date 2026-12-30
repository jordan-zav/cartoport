"""Regression tests for the three designated development sets."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from cartoport import models as m
from cartoport import read_layer, to_geostyler_layers, to_json, to_qml_layers, to_sld
from cartoport.exporters.common import parts

DEV = Path(__file__).resolve().parents[1] / "samples" / "dev"
DEV_V2 = DEV.with_name("dev_v2")
DEV_V3 = DEV.with_name("dev_v3")
HAS_DEV_SAMPLES = all(directory.is_dir() for directory in (DEV, DEV_V2, DEV_V3))
pytestmark = pytest.mark.skipif(
    not HAS_DEV_SAMPLES, reason="Development samples unavailable"
)
SAMPLES = tuple(
    sorted(
        path
        for directory in (DEV, DEV_V2, DEV_V3)
        if directory.is_dir()
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in {".lyr", ".lyrx"}
    )
)
EXPECTED = {
    "BC_bedrock_strat_unit_colours.lyr": (
        "Geological Units",
        m.UniqueValueRenderer,
        2332,
    ),
    "OF2024_02_BedrockPolys.lyrx": ("UnitPolygons", m.UniqueValueRenderer, 21),
    "qm_amagtf.lyr": ("Total field (grid)", m.RasterClassifyRenderer, 14),
    "qm_cdeddem.lyr": ("Digital Elevation Model (grid)", m.RasterStretchRenderer, 0),
    "terranes.lyr": ("AK_terranes", m.UniqueValueRenderer, 30),
}


def test_dev_inventory():
    assert len(SAMPLES) == 35
    assert sum(path.parent == DEV_V3 for path in SAMPLES) == 14
    assert sum(path.parent == DEV_V2 for path in SAMPLES) == 16
    assert set(EXPECTED) == {
        file.name for file in DEV.iterdir() if file.suffix in {".lyr", ".lyrx"}
    }


@pytest.mark.parametrize("path", SAMPLES, ids=lambda path: path.name)
def test_parse_and_export(path):
    doc = read_layer(path)
    layer = doc.layer
    if path.name in EXPECTED:
        name, renderer_type, count = EXPECTED[path.name]
        assert layer.name == name
        assert isinstance(layer.renderer, renderer_type)
        assert len(getattr(layer.renderer, "classes", ())) == count
        assert layer.datasource and layer.datasource.dataset
    assert not doc.warnings
    assert json.loads(to_json(doc))["layers"][0]["name"] == layer.name
    qml = to_qml_layers(doc)
    styles = to_geostyler_layers(doc)
    assert qml.keys() == styles.keys()
    count = (
        30
        if path.name.startswith("Cariboo")
        else 6
        if path.name == "bc_fw_gbcprojectsgc_poly.lyr"
        else 2
        if isinstance(layer, m.GroupLayer)
        else 1
    )
    assert len(qml) == count
    assert all(ET.fromstring(item).tag == "qgis" for item in qml.values())
    assert all(style["name"] and style["rules"] for style in styles.values())
    assert ET.fromstring(to_sld(doc)).get("version") == "1.0.0"
    assert ET.fromstring(to_sld(doc, version="1.1")).get("version") == "1.1.0"


def test_vector_colors_labels_crs():
    terranes = read_layer(DEV / "terranes.lyr").layer
    first = terranes.renderer.classes[0]
    assert first.values == (("YA",),)
    assert first.symbol.layers[0].color.rgba == (191, 191, 191, 255)
    assert terranes.renderer.default_symbol.layers[0].color.rgba == (231, 231, 231, 255)
    cmyk = next(
        layer.color
        for item in terranes.renderer.classes
        for layer in parts(item.symbol.layers)
        if isinstance(layer, m.Fill) and layer.color.model == "CMYK"
    )
    assert cmyk.rgba[:3] == (235, 214, 255)
    assert terranes.spatial_reference.wkt.startswith(
        'PROJCS["NAD_1983_BC_Environment_Albers"'
    )
    assert terranes.labels[0].expression == "[terrane]"
    assert terranes.labels[0].font_family == "Arial"
    assert terranes.labels[0].size_pt == 8
    bedrock = read_layer(DEV / "BC_bedrock_strat_unit_colours.lyr").layer
    assert bedrock.spatial_reference.wkt.startswith('PROJCS["NAD83 / BC Albers"')
    assert bedrock.renderer.classes[0].symbol.layers[0].color.rgba == (
        65,
        165,
        158,
        255,
    )
    pro = read_layer(DEV / "OF2024_02_BedrockPolys.lyrx").layer
    assert pro.opacity == 0.75
    assert len(pro.labels) == 2
    assert pro.labels[1].expression == "$feature.strat_unit"


def test_raster_colors_extents_and_stops():
    magnetic = read_layer(DEV / "qm_amagtf.lyr").layer
    assert magnetic.extent == (282875.0, 5764875.0, 687125.0, 6265125.0)
    assert magnetic.renderer.classes[0].color.rgba == (151, 48, 235, 255)
    assert magnetic.renderer.nodata_color.alpha == 0
    elevation = read_layer(DEV / "qm_cdeddem.lyr").layer
    assert (elevation.renderer.minimum, elevation.renderer.maximum) == (134, 3259)
    assert len(elevation.renderer.ramp.parts) == 7
    assert len(elevation.renderer.ramp.stops) == 8
    assert elevation.renderer.ramp.stops[0].color.rgba == (128, 224, 219, 255)
