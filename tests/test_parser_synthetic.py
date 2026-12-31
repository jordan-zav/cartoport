"""Hand-built object streams and CIM documents."""

import base64
import json
import struct
import uuid
from xml.etree import ElementTree as ET

import pytest
from test_cfb_synthetic import compound

from cartoport import (
    ClassBreaksRenderer,
    Color,
    GroupLayer,
    LyrFormatError,
    RasterClassifyRenderer,
    RasterRgbRenderer,
    RasterStretchRenderer,
    RasterUniqueValueRenderer,
    SimpleRenderer,
    UnsupportedLyrFeatureError,
    parse_geostyler,
    parse_lyr,
    parse_lyrx,
    parse_sld,
    read_layer,
    to_geostyler,
    to_geostyler_layers,
    to_json,
    to_qml,
    to_qml_layers,
    to_sld,
)
from cartoport import (
    models as m,
)
from cartoport.cli import main
from cartoport.clsid import GUIDS
from cartoport.lyr_parser import LayerStream, parse_layer_stream


def object_record(name, obj_id, version, payload=b"", width="H"):
    return GUIDS[name] + struct.pack("<I" + width, obj_id, version) + payload


def cim(layer, *, bom=False):
    root = {"type": "CIMLayerDocument", "version": "3.4.0", "layerDefinitions": [layer]}
    return json.dumps(root).encode("utf-8-sig" if bom else "utf-8")


RED = {"type": "CIMRGBColor", "values": [255, 0, 0, 75]}
BLUE = {"type": "CIMHSVColor", "values": [240, 100, 100, 100]}
LINE = {
    "type": "CIMLineSymbol",
    "symbolLayers": [{"type": "CIMSolidStroke", "width": 1.5, "color": RED}],
}


def test_binary_version_clsids_and_truncation():
    raw = object_record("feature_layer", 0, 100)
    with pytest.raises(UnsupportedLyrFeatureError) as error:
        parse_lyr(bytes(compound(raw)))
    assert error.value.version == 100
    assert error.value.offset == 0
    assert error.value.stream_name == "Layer"
    guid = uuid.UUID("11111111-2222-3333-4444-555555555555")
    with pytest.raises(UnsupportedLyrFeatureError) as error:
        parse_lyr(bytes(compound(guid.bytes_le + bytes(8))))
    assert error.value.clsid == str(guid).upper()
    with pytest.raises(LyrFormatError):
        parse_lyr(bytes(compound(raw[:18])))


def test_binary_objects_color_backreference_and_version():
    line = object_record(
        "line",
        0,
        1,
        object_record("rgb_lab", 1, 1, struct.pack("<HB3dBB", 1, 0, 50, 0, 0, 0, 0))
        + struct.pack("<dI", 0.1, 0)
        + bytes(8),
    )
    reference = line[:20]
    parser = LayerStream(line + reference)
    symbol = parser.record("line")
    assert symbol.color.rgba == (119, 119, 119, 255)
    assert parser.record("line") is symbol
    cmyk = LayerStream(object_record("cmyk", 0, 4, bytes([0, 0, 8, 16, 0, 0, 0, 0])))
    assert cmyk.record("cmyk").rgba == (235, 214, 255, 255)
    damaged = object_record("line", 0, 1, object_record("rgb_lab", 1, 6))
    with pytest.raises(UnsupportedLyrFeatureError) as error:
        LayerStream(damaged).record("line")
    assert error.value.version == 6
    assert error.value.offset == 22
    with pytest.raises(LyrFormatError):
        LayerStream(line[:-1]).record("line")


def test_binary_unique_renderer_versions():
    color = object_record("rgb_lab", 4, 1, struct.pack("<HB3dBB", 1, 0, 50, 0, 0, 0, 0))
    line = object_record("line", 3, 1, color + struct.pack("<dI", 0.3, 0) + bytes(8))
    for version in (2, 3, 5):
        legend = object_record(
            "legend_class",
            2,
            1,
            line + binary_text("One") + binary_text("Legend description") + bytes(16),
        )
        group = object_record(
            "legend_group",
            1,
            2,
            bytes(4) + binary_text("Group") + struct.pack("<I", 1) + legend,
        )
        payload = (
            struct.pack("<I", 1)
            + binary_text("code")
            + bytes(3)
            + binary_text(", ")
            + bytes(16)
            + struct.pack("<I", 1)
            + group
            + bytes(18 if version == 5 else 16)
            + struct.pack("<I", 1)
            + binary_text("1")
            + bytes(12)
        )
        payload += (
            bytes(2)
            + binary_text("ANGLE")
            + struct.pack("<I", 1)
            + binary_text("scale")
            + binary_text("Ramp")
            + binary_text("style")
            + bytes(2)
            + binary_text("Other")
        )
        reader = LayerStream(object_record("unique", 0, version, payload))
        renderer = reader.record("unique")
        assert renderer.classes[0].values == (("1",),)
        assert renderer.classes[0].symbol.layers[0].width_pt == 0.3
        assert renderer.default_label == "Other"
        assert (renderer.rotation_field, renderer.rotation_type) == ("ANGLE", 1)
        assert (renderer.expression_field, renderer.ramp_name, renderer.style_path) == (
            "scale",
            "Ramp",
            "style",
        )
        assert renderer.classes[0].description == "Legend description"
        assert not reader.remaining


@pytest.mark.parametrize(
    ("renderer", "expected", "qml_type"),
    [
        (
            {
                "type": "CIMSimpleRenderer",
                "symbol": {"type": "CIMSymbolReference", "symbol": LINE},
            },
            SimpleRenderer,
            "singleSymbol",
        ),
        (
            {
                "type": "CIMClassBreaksRenderer",
                "field": "value",
                "minimumBreak": 0,
                "breaks": [{"type": "CIMClassBreak", "upperBound": 2, "symbol": LINE}],
            },
            ClassBreaksRenderer,
            "graduatedSymbol",
        ),
    ],
)
def test_cim_vector(tmp_path, renderer, expected, qml_type):
    source = tmp_path / "layer.data"
    source.write_bytes(
        cim(
            {
                "type": "CIMFeatureLayer",
                "name": "Line",
                "renderer": renderer,
                "transparency": 25,
                "minScale": 10000,
                "maxScale": 200,
                "spatialReference": {"wkid": 4326},
            },
            bom=True,
        )
    )
    document = read_layer(source)
    assert isinstance(document.layer.renderer, expected)
    assert document.layer.spatial_reference.wkid == 4326
    root = ET.fromstring(to_qml(document))
    assert root.find("renderer-v2").get("type") == qml_type
    assert root.findtext("layerOpacity") == "0.75"
    for version in ("1.0", "1.1"):
        assert (
            ET.fromstring(to_sld(document, version=version)).get("version")
            == version + ".0"
        )


@pytest.mark.parametrize(
    ("colorizer", "expected", "qml_type"),
    [
        (
            {"type": "CIMRasterStretchColorizer", "min": 1, "max": 5},
            RasterStretchRenderer,
            "singlebandgray",
        ),
        (
            {
                "type": "CIMRasterClassifyColorizer",
                "minimumBreak": 1,
                "classBreaks": [{"upperBound": 5, "color": RED}],
            },
            RasterClassifyRenderer,
            "singlebandpseudocolor",
        ),
        (
            {
                "type": "CIMRasterUniqueValueColorizer",
                "classes": [{"value": 5, "color": BLUE}],
            },
            RasterUniqueValueRenderer,
            "paletted",
        ),
        ({"type": "CIMRasterRGBColorizer"}, RasterRgbRenderer, "multibandcolor"),
    ],
)
def test_cim_raster(colorizer, expected, qml_type):
    document = parse_lyrx(
        cim({"type": "CIMRasterLayer", "name": "Raster", "colorizer": colorizer})
    )
    assert isinstance(document.layer.renderer, expected)
    assert (
        ET.fromstring(to_qml(document)).find("pipe/rasterrenderer").get("type")
        == qml_type
    )
    assert json.loads(to_json(document))["layers"][0]["kind"] == "raster"
    ET.fromstring(to_sld(document, version="1.1"))


def test_groups_strict_types_and_malformed():
    layer = {
        "type": "CIMGroupLayer",
        "name": "Group",
        "layers": [
            {
                "type": "CIMFeatureLayer",
                "name": "Nested",
                "metadata": {"type": "CIMMystery"},
            }
        ],
    }
    with pytest.raises(UnsupportedLyrFeatureError) as error:
        parse_lyrx(cim(layer))
    assert error.value.version == "3.4.0"
    assert error.value.feature == "CIMMystery"
    doc = parse_lyrx(cim(layer), strict=False)
    assert isinstance(doc.layer, GroupLayer)
    assert doc.layer.layers[0].name == "Nested"
    assert len(doc.warnings) == 1
    with pytest.raises(LyrFormatError):
        parse_lyrx(b'{"type":')
    with pytest.raises(LyrFormatError):
        parse_lyrx(cim({"type": "CIMFeatureLayer"}))


def test_gray_and_hsv():
    assert Color("Gray", (100,), 0.5).rgba == (255, 255, 255, 128)
    assert Color("HSV", (240, 100, 100)).rgba == (0, 0, 255, 255)


def binary_text(value):
    data = (value + "\0").encode("utf-16-le")
    return struct.pack("<I", len(data)) + data


def binary_line(index):
    color = object_record(
        "rgb_lab", index + 1, 1, struct.pack("<HB3dBB", 1, 0, 50, 0, 0, 0, 0)
    )
    return object_record("line", index, 1, color + struct.pack("<dIII", 0.5, 0, 13, 0))


def binary_simple(index):
    return object_record(
        "simple",
        index,
        2,
        binary_line(index + 1)
        + object_record(
            "legend_group", index + 3, 2, bytes(4) + binary_text("") + bytes(4)
        )
        + bytes(18)
        + binary_text("")
        + bytes(4)
        + binary_text(""),
    )


def binary_feature(version, index=0):
    workspace = object_record(
        "workspace",
        index + 2,
        1,
        binary_text("workspace")
        + binary_text("") * 2
        + bytes(16)
        + b"\x01"
        + GUIDS["property_set"]
        + bytes(6),
    )
    dataset = object_record(
        "shapefile_dataset",
        index + 1,
        2,
        binary_text("dataset")
        + bytes(6)
        + binary_text("Shapefile Feature Class")
        + binary_text("Shape")
        + bytes(10)
        + workspace,
    )
    field_version = {17: 1, 22: 2, 23: 2, 25: 3}[version]
    field = object_record(
        "field_info",
        index + 7,
        field_version,
        bytes(2 if version == 17 else 4)
        + binary_text("Alias")
        + bytes(16 + (6 if version == 25 else 0)),
    )
    labels = object_record("annotation", index + 8, 1 if version == 17 else 2, bytes(4))
    template = object_record(
        "template",
        index + 10,
        1,
        bytes(76)
        + object_record(
            "editor_state",
            index + 11,
            1,
            bytes(56) + binary_text("") + bytes(24) + struct.pack("<d", 80),
        ),
    )
    templates = object_record("templates", index + 9, 1, bytes(76) + template)
    wkt = b"PROJCS[synthetic]"
    crs_version, crs_tail = {17: (2, 17), 22: (3, 73), 23: (6, 99), 25: (6, 99)}[
        version
    ]
    crs = object_record(
        "projected_crs",
        index + 12,
        3,
        bytes(36)
        + object_record(
            "coordinate_system",
            index + 13,
            crs_version,
            struct.pack("<I", len(wkt)) + wkt + bytes(crs_tail),
        ),
    )
    footer = b"\x01" + GUIDS["label_engine"] + bytes(4)
    if version != 17:
        footer += binary_text("") + bytes({22: 24, 23: 26, 25: 64}[version])
    return object_record(
        "feature_layer",
        index,
        version,
        binary_text("Feature")
        + binary_text("Description")
        + struct.pack("<HI", 0xFFFF, 0)
        + dataset
        + binary_simple(index + 3)
        + GUIDS["display_field"]
        + binary_text("name")
        + struct.pack("<ddH", 1000, 50000, 0)
        + bytes(20)
        + binary_text("name IS NOT NULL")
        + binary_text("url")
        + bytes(4)
        + struct.pack("<I", 1)
        + binary_text("name")
        + field
        + labels
        + templates
        + GUIDS["line"]
        + struct.pack("<I", index + 4)
        + bytes(6)
        + crs
        + object_record("precision", index + 14, 1)
        + footer,
    )


@pytest.mark.parametrize("version", (17, 22, 23, 25))
def test_binary_feature_versions(version):
    document = parse_layer_stream(binary_feature(version))
    feature = document.layer
    assert document.version == version
    assert feature.geometry_type == "line"
    assert feature.opacity == 0.8
    assert feature.scales == m.ScaleRange(50000, 1000)
    assert feature.display_field == "name"
    assert feature.fields[0].alias == "Alias"
    assert feature.hyperlink_field == "url"
    assert feature.datasource.definition_query == "name IS NOT NULL"
    assert feature.spatial_reference.wkt == "PROJCS[synthetic]"
    assert isinstance(feature.renderer, SimpleRenderer)


@pytest.mark.parametrize("version", (9, 12))
def test_binary_group_versions(version):
    child = binary_feature(22, index=1)
    body = (
        binary_text("Parent")
        + struct.pack("<HHddHI", 0xFFFF, 0xFFFF, 1000, 10000, 0, 1)
        + (struct.pack("<Q", len(child)) if version == 12 else b"")
        + child
    )
    trailer = bytes(18) + struct.pack("<dI", -1 if version == 9 else 75, 0)
    trailer += binary_text("") + bytes(20 if version == 9 else 42)
    raw = object_record("group_layer", 0, version, body + trailer)
    doc = parse_layer_stream(raw)
    assert doc.version == version
    assert doc.layer.opacity == (1 if version == 9 else 0.75)
    assert doc.layer.scales == m.ScaleRange(10000, 1000)
    assert doc.layer.layers[0].name == "Feature"
    assert set(to_qml_layers(doc)) == {"Parent/Feature"}
    with pytest.raises(LyrFormatError):
        parse_layer_stream(raw[:-1])
    if version == 12:
        header = 22 + len(binary_text("Parent")) + struct.calcsize("<HHddHI")
        wrong_size = (
            raw[:header] + struct.pack("<Q", len(child) - 1) + raw[header + 8 :]
        )
        with pytest.raises(LyrFormatError):
            parse_layer_stream(wrong_size)


def test_binary_class_breaks_renderer():
    legend = object_record(
        "legend_group",
        1,
        2,
        bytes(4)
        + binary_text("Range")
        + struct.pack("<I", 1)
        + object_record(
            "legend_class",
            2,
            2,
            binary_line(3) + binary_text("Low") + binary_text("") + bytes(20),
        ),
    )
    exclusion = object_record(
        "legend_group", 6, 2, bytes(4) + binary_text("") + bytes(4)
    )
    payload = (
        binary_text("value")
        + binary_text("")
        + struct.pack("<I3d", 1, 4, 1, 1)
        + legend
        + bytes(19)
        + object_record("numeric_format", 5, 1, bytes(22))
        + bytes(72)
        + exclusion
        + binary_text("value < 0")
        + bytes(2)
    )
    reader = LayerStream(object_record("class_breaks", 0, 5, payload))
    renderer = reader.record("class_breaks")
    assert renderer.classes[0].lower == renderer.minimum == 1
    assert renderer.classes[0].upper == 4
    assert renderer.exclusion_clause == "value < 0"
    assert not reader.remaining


def test_binary_character_marker():
    color = object_record("rgb_lab", 1, 1, struct.pack("<HB3dBB", 1, 0, 50, 0, 0, 0, 0))
    font = object_record("font", 2, 1, struct.pack("<HHIB", 0, 700, 0, 5) + b"Arial")
    payload = color + struct.pack("<I6d", 195, 270, 18, 1, -2, 1, 1) + font + bytes(10)
    reader = LayerStream(object_record("character_marker", 0, 2, payload))
    assert reader.record("character_marker") == m.FontMarker(
        "Ã", "Arial", "Bold", m.Color("Lab", (50, 0, 0)), 18, 270, (1, -2)
    )
    assert not reader.remaining


def test_group_paths_export_filters_labels_and_font():
    color = m.Color("RGB", (255, 0, 0), 0.5)
    glyph = m.FontMarker(
        "Ã", "Arial", color=color, size_pt=12, angle=45, offset_pt=(3, -3)
    )
    symbol = m.Symbol("marker", (glyph,))
    renderer = m.UniqueValueRenderer(
        ("key", "mode"),
        (m.UniqueValueClass((("a", None), ("b", 2)), "Class", symbol),),
        default_symbol=symbol,
        default_label="Rest",
    )
    point = m.FeatureLayer(
        "Same",
        opacity=0.5,
        scales=m.ScaleRange(50000, 2000),
        renderer=renderer,
        labels=(m.LabelConfig("Label", "[name]", color=color, where='"mode" > 2'),),
        labels_enabled=True,
        rotation_expression="$feature.angle",
    )
    hidden = m.GroupLayer("Hidden", visibility=False, layers=(point,))
    tree = m.GroupLayer(
        "Group",
        opacity=0.5,
        scales=m.ScaleRange(20000, 1000),
        layers=(point, point, hidden),
    )
    styles = to_geostyler_layers(tree)
    assert list(styles) == ["Group/Same", "Group/Same (2)", "Group/Hidden/Same"]
    qml = to_qml_layers(tree)
    assert qml.keys() == styles.keys()
    assert len(to_qml_layers(tree, include_hidden=False)) == 2
    assert len(to_geostyler_layers(tree, include_hidden=False)) == 2
    rule, default, label = styles["Group/Same"]["rules"]
    assert rule["scaleDenominator"] == {"min": 2000, "max": 20000}
    assert rule["filter"] == [
        "||",
        ["&&", ["==", "key", "a"], ["==", "mode", None]],
        ["&&", ["==", "key", "b"], ["==", "mode", 2]],
    ]
    assert default["filter"] == ["!", rule["filter"]]
    assert rule["symbolizers"][0] == {
        "kind": "Mark",
        "wellKnownName": "ttf://Arial#0x00C3",
        "color": "#ff0000",
        "opacity": 0.125,
        "radius": 8,
        "rotate": 45,
        "offset": [4, -4],
    }
    assert label["filter"] == [">", "mode", 2]
    assert label["symbolizers"][0]["label"] == "{{name}}"
    node = ET.fromstring(qml["Group/Same"])
    assert node.findtext("layerOpacity") == "0.25"
    opts = node.find(".//layer[@class='FontMarker']")
    assert opts.find("Option/Option[@name='chr']").get("value") == "Ã"
    assert opts.find(".//Option[@name='expression']").get("value") == '"angle"'
    assert json.loads(to_geostyler(point))["name"] == point.name
    assert "ttf://Arial#0x00C3" in to_sld(point)
    for export in (to_qml, to_geostyler):
        with pytest.raises(UnsupportedLyrFeatureError):
            export(tree)


def test_geostyler_raster_and_vector_line_modes():
    color = m.Color("RGB", (10, 20, 30), 0.5)
    raster = m.RasterLayer(
        "Raster",
        renderer=m.RasterClassifyRenderer(
            0,
            (m.RasterClass(10, color, "Ten"),),
            band=2,
            nodata_color=m.Color("RGB", (0, 0, 0), 0),
        ),
    )
    result = json.loads(to_geostyler(raster))["rules"][0]["symbolizers"][0]
    assert result["channelSelection"]["grayChannel"]["sourceChannelName"] == "2"
    assert result["colorMap"]["type"] == "intervals"
    assert [entry["quantity"] for entry in result["colorMap"]["colorMapEntries"]] == [
        0,
        10,
    ]
    assert result["nodata"]["opacity"] == 0
    line = m.Line(color, 3, "dash")
    symbol = m.Symbol("line", (line,))
    layer = m.FeatureLayer(
        "Line",
        renderer=m.ClassBreaksRenderer(
            "value",
            (
                m.ClassBreak(0, 10, "Low", symbol),
                m.ClassBreak(10, 20, "High", symbol, include_lower=False),
            ),
        ),
    )
    low, high = json.loads(to_geostyler(layer))["rules"]
    assert low["filter"] == ["&&", [">=", "value", 0], ["<=", "value", 10]]
    assert high["filter"] == ["&&", [">", "value", 10], ["<=", "value", 20]]
    assert low["symbolizers"][0] == {
        "kind": "Line",
        "color": "#0a141e",
        "opacity": 0.5,
        "width": 4,
        "dasharray": [4, 2],
    }


def test_binary_v3_symbol_layouts():
    null = bytes(16)
    color = object_record("cmyk", 2, 4, bytes(8))
    line = binary_line(1)
    marker = object_record(
        "simple_marker",
        1,
        2,
        color
        + struct.pack("<dII3dBId", 5, 4, 0, 0, 0, 0, 0, 0, 1)
        + color[:20]
        + bytes(2),
    )
    ramp_color = object_record("cmyk", 2, 4, bytes(8))
    ramp = object_record(
        "algorithmic",
        1,
        1,
        bytes(10) + ramp_color + ramp_color[:20],
    )
    cases = [
        (
            "hash_line",
            struct.pack("<3dBd", 90, 0, 3, 0, 2)
            + line
            + line[22:42]
            + null * 2
            + bytes(25),
            m.HashLine,
            "hash_interval_pt",
            2,
        ),
        (
            "line_fill",
            null + line + null + struct.pack("<3d", 90, -1, 3) + bytes(8),
            m.LineFill,
            "angle",
            90.0,
        ),
        (
            "marker_fill",
            struct.pack("<I4d", 0, 0, -1, 6, 7) + null + marker + null + bytes(16),
            m.MarkerFill,
            "separation_pt",
            (6, 7),
        ),
        (
            "gradient_fill",
            ramp + null * 2 + struct.pack("<dIdI", 0.75, 13, 90, 2) + bytes(8),
            m.GradientFill,
            "style",
            "circular",
        ),
    ]
    for name, payload, model, field, value in cases:
        stream = LayerStream(object_record(name, 0, 1, payload))
        symbol = stream.record()
        assert isinstance(symbol, model)
        assert getattr(symbol, field) == value
        assert stream.remaining == 0
        if isinstance(symbol, m.MarkerFill):
            assert symbol.marker.shape == "diamond"
        if isinstance(symbol, m.HashLine):
            assert symbol.hash_symbol.width_pt == 0.5


def test_multimarker_v2_two_layers():
    color = object_record("cmyk", 1, 4, bytes(8))
    marker = object_record(
        "arrow_marker",
        2,
        2,
        color[:20] + struct.pack("<5d", 4, 2, 0, 0, 0) + bytes(14),
    )
    payload = (
        bytes(8)
        + struct.pack("<4d", 5, 0, 0, 0)
        + color
        + bytes(28)
        + struct.pack("<I", 2)
        + marker
        + marker[:20]
        + bytes(32)
    )
    stream = LayerStream(object_record("multimarker", 0, 2, payload))
    symbol = stream.record("multimarker")
    assert len(symbol.layers) == 2
    assert symbol.layers[0] == symbol.layers[1]
    assert stream.remaining == 0


def test_text_options_v4_with_balloon_callout_and_point():
    color = object_record("cmyk", 1, 4, bytes(8))
    point = object_record(
        "point_geometry", 3, 2, struct.pack("<I2d", 16, 2, 3) + bytes(16)
    )
    callout = object_record(
        "balloon_callout",
        2,
        1,
        struct.pack("<I4d", 0, 1, 2, 3, 4) + bytes(16) + point + struct.pack("<d", 5),
    )
    font = object_record("font", 4, 1, struct.pack("<HHIB", 0, 700, 0, 5) + b"Arial")
    payload = (
        color
        + bytes(46)
        + color[:20]
        + bytes(70)
        + GUIDS["text_symbol"]
        + callout
        + bytes(20)
        + struct.pack("<d", 12)
        + bytes(28)
        + font
        + bytes(20)
    )
    stream = LayerStream(object_record("text_options", 0, 4, payload))
    _, family, size, bold = stream.record("text_options")
    assert (family, size, bold) == ("Arial", 12, True)
    assert stream.remaining == 0


def test_feature_footer_v34_renderer_v3_with_zero_tail():
    prefix = b"\x01" + GUIDS["label_engine"] + bytes(8 + 204)
    stream = LayerStream(prefix + bytes(18))
    assert stream.feature_footer(34, 3) == ""
    assert stream.remaining == 0
    for tail in (bytes(17), bytes(19), bytes(17) + b"\x01"):
        with pytest.raises(
            UnsupportedLyrFeatureError, match="Unexpected embedded CLSID"
        ):
            LayerStream(prefix + tail).feature_footer(34, 3)


def test_binary_decorations_and_random_ramp():
    marker = object_record(
        "arrow_marker",
        2,
        2,
        object_record("cmyk", 3, 4, bytes(8))
        + struct.pack("<5d", 4, 2, 0, 0, 0)
        + bytes(14),
    )
    element = object_record(
        "decoration_element",
        1,
        1,
        bytes(5) + marker + struct.pack("<I2d", 2, 0, 1),
    )
    stream = LayerStream(
        object_record("line_decoration", 0, 1, struct.pack("<I", 1) + element)
    )
    (decoration,) = stream.record()
    assert decoration.marker.shape == "arrowhead"
    assert decoration.positions == (0, 1)
    assert stream.remaining == 0
    name = "Random Color Ramp"
    payload = (
        struct.pack("<I", len(name)) + (name + "\0").encode("utf-16-le") + bytes(22)
    )
    stream = LayerStream(object_record("random_ramp", 0, 1, payload))
    assert stream.record() == name
    assert stream.remaining == 0


def test_import_geostyler_rules_and_styles(tmp_path):
    mark = {
        "kind": "Mark",
        "wellKnownName": "ttf://Arial#0x0041",
        "color": "#aabbcc80",
        "radius": 8,
        "offset": [4, 8],
    }
    style = {
        "name": "Point",
        "rules": [
            {
                "name": "Class",
                "filter": [
                    "||",
                    ["&&", ["==", "a", "value"], ["==", "b", 2]],
                    ["&&", ["==", "b", 3], ["==", "a", "second"]],
                ],
                "symbolizers": [mark],
                "scaleDenominator": {"min": 200, "max": 50000},
            },
            {
                "name": "Other",
                "filter": [
                    "!",
                    [
                        "||",
                        ["&&", ["==", "a", "value"], ["==", "b", 2]],
                        ["&&", ["==", "b", 3], ["==", "a", "second"]],
                    ],
                ],
                "symbolizers": [mark],
                "scaleDenominator": {"min": 200, "max": 50000},
            },
            {
                "name": "Label",
                "scaleDenominator": {"min": 200, "max": 50000},
                "filter": ["!", ["!=", "b", 3]],
                "symbolizers": [
                    {
                        "kind": "Text",
                        "label": "{{site.name}}",
                        "font": ["Arial"],
                        "size": 16,
                        "color": "#123",
                        "fontWeight": "bold",
                    },
                ],
            },
        ],
    }
    source = tmp_path / "style.any"
    source.write_bytes(json.dumps({"Group/Point": style}).encode("utf-8-sig"))
    layer = read_layer(source).layer.layers[0]
    assert isinstance(layer.renderer, m.UniqueValueRenderer)
    assert layer.renderer.fields == ("a", "b")
    (entry,) = layer.renderer.classes
    assert entry.values == (("value", 2), ("second", 3))
    assert entry.symbol.layers == (
        m.FontMarker(
            "A",
            "Arial",
            color=Color("RGB", (170, 187, 204), 128 / 255),
            size_pt=12,
            offset_pt=(3, 6),
        ),
    )
    assert layer.scales == m.ScaleRange(50000, 200)
    assert layer.renderer.default_label == "Other"
    assert layer.labels_enabled
    assert layer.labels[0].where == 'NOT ("b" <> 3)'
    assert layer.labels[0].expression == "[site.name]"
    assert layer.labels[0].color.rgba == (17, 34, 51, 255)
    assert layer.labels[0].bold
    assert "FontMarker" in to_qml(layer)

    with pytest.raises(LyrFormatError):
        parse_geostyler(b'{"name":"a","rules":[],"number":1e999}')
    invalid = b'{"name":"a","rules":[{"symbolizers":[{"kind":"Icon"}]}]}'
    with pytest.raises(UnsupportedLyrFeatureError):
        parse_geostyler(invalid)
    assert parse_geostyler(invalid, strict=False).warnings


@pytest.mark.parametrize("format_name", ["qml", "geostyler", "json", "sld"])
def test_batch_cli_directories(tmp_path, format_name):
    root = tmp_path / "sources"
    nested = root / "nested"
    nested.mkdir(parents=True)
    output = tmp_path / "output"
    (root / "line.lyr").write_bytes(bytes(compound(binary_feature(17))))
    (nested / "layer.lyrx").write_bytes(
        cim(
            {
                "type": "CIMFeatureLayer",
                "name": "Line",
                "renderer": {"type": "CIMSimpleRenderer", "symbol": LINE},
            }
        )
    )
    (root / "bad.lyr").write_bytes(b"Not a layer")
    (root / "unsupported.lyr").write_bytes(
        bytes(compound(object_record("feature_layer", 0, 100)))
    )
    report = tmp_path / "summary.json"
    args = [
        "convert",
        str(root),
        "--format",
        format_name,
        "-o",
        str(output),
        "--recursive",
    ]
    assert main([*args, "--report", str(report)]) == 2
    summary = json.loads(report.read_text(encoding="utf-8"))
    assert (
        summary["total"],
        summary["ok"],
        summary["unsupported"],
        summary["error"],
    ) == (4, 2, 1, 1)
    extension = "geostyler.json" if format_name == "geostyler" else format_name
    converted = output / "nested" / f"layer.{extension}"
    original = converted.read_bytes()
    assert main(args) == 2
    assert converted.read_bytes() == original


def test_binary_editor_relationship():
    def table(index, name):
        workspace = object_record(
            "workspace",
            index + 1,
            1,
            binary_text("workspace")
            + binary_text("") * 2
            + bytes(16)
            + b"\x01"
            + GUIDS["property_set"]
            + bytes(4),
        )
        return object_record(
            "table_name",
            index,
            1,
            binary_text(name)
            + binary_text("")
            + binary_text("dBASE Table")
            + workspace,
        )

    relationship = object_record(
        "memory_relationship_class",
        1,
        1,
        binary_text("Inventory")
        + binary_text("")
        + binary_text("Memory relationship class")
        + struct.pack("<3I", 2, 1, 0)
        + table(2, "origin")
        + table(4, "destination")
        + b"".join(
            binary_text(value) for value in ("origin", "destination", "pk", "fk")
        ),
    )
    payload = (
        bytes(52)
        + struct.pack("<I", 1)
        + relationship
        + binary_text("")
        + bytes(24)
        + struct.pack("<d", 25)
    )
    parser = LayerStream(object_record("editor_state", 0, 1, payload))
    assert parser.record() == 0.25
    assert parser.remaining == 0


def test_cim_line_effect_and_placement():
    shape = {
        "type": "CIMPolygonSymbol",
        "symbolLayers": [{"type": "CIMSolidFill", "color": RED}],
    }
    template = {
        "type": "CIMMarkerPlacementAlongLineSameSize",
        "placementTemplate": [3, 9],
        "offsetAlongLine": 3,
        "offset": -2,
        "angleToLine": False,
    }
    marker = {
        "type": "CIMCharacterMarker",
        "characterIndex": 65,
        "fontFamilyName": "Arial",
        "symbol": shape,
        "markerPlacement": template,
    }
    stroke = {
        **LINE["symbolLayers"][0],
        "effects": [
            {"type": "CIMGeometricEffectDashes", "dashTemplate": [2, 4, 0]},
        ],
    }
    layer = {
        "type": "CIMFeatureLayer",
        "name": "Line",
        "renderer": {
            "type": "CIMSimpleRenderer",
            "symbol": {
                **LINE,
                "symbolLayers": [marker, stroke],
            },
        },
    }
    data = cim(layer)
    document = parse_lyrx(data)
    line, placement = document.layer.renderer.symbol.layers
    assert line.dash_pattern_pt == (2, 4)
    assert placement.interval_pt == 12
    assert placement.pattern_pt == (3, 9)
    recovered = parse_geostyler(to_geostyler(document).encode())
    restored_line, restored_placement = recovered.layer.renderer.symbol.layers
    assert restored_line == line
    assert (
        restored_placement.offset_along_line_pt,
        restored_placement.offset_pt,
        restored_placement.angle_to_line,
    ) == (3, -2, False)
    assert "MarkerLine" in to_qml(recovered)
    with pytest.raises(UnsupportedLyrFeatureError):
        parse_lyrx(data.replace(b"3.4.0", b"99.0.0"))


def _red(alpha: float = 1.0) -> m.Color:
    return m.Color("RGB", (220, 40, 40), alpha)


def _blue(alpha: float = 1.0) -> m.Color:
    return m.Color("RGB", (40, 90, 220), alpha)


def _green(alpha: float = 1.0) -> m.Color:
    return m.Color("RGB", (40, 180, 90), alpha)


def _amber(alpha: float = 1.0) -> m.Color:
    return m.Color("RGB", (240, 180, 30), alpha)


def _sld_cases() -> list[tuple[str, m.LayerDocument]]:
    # 1. Vector single (polygon solid + hatch)
    poly_single = m.FeatureLayer(
        "Parcels",
        opacity=0.85,
        scales=m.ScaleRange(min_scale=50000, max_scale=500),
        geometry_type="fill",
        renderer=m.SimpleRenderer(
            m.Symbol(
                "fill",
                (
                    m.Fill(
                        _blue(0.6),
                        m.Line(m.BLACK, 1.5, "dash"),
                        "solid",
                    ),
                ),
            ),
            "All Parcels",
        ),
    )
    poly_hatch = m.FeatureLayer(
        "ZoningHatch",
        geometry_type="fill",
        renderer=m.SimpleRenderer(
            m.Symbol(
                "fill",
                (m.Fill(_red(), m.Line(m.BLACK, 0.75), "f_diagonal"),),
            ),
            "Hatch",
        ),
    )

    # 2. Vector unique (multi-field, multi-value OR, NULL, ElseFilter)
    unique_layer = m.FeatureLayer(
        "LandUse",
        geometry_type="fill",
        renderer=m.UniqueValueRenderer(
            fields=("ZONE", "SUBZONE"),
            classes=(
                m.UniqueValueClass(
                    (("R1", 1), ("R1", 2)),
                    "Residential",
                    m.Symbol("fill", (m.Fill(_amber(), m.Line(m.BLACK, 0.5)),)),
                ),
                m.UniqueValueClass(
                    (("UNK", None),),
                    "Unknown Subzone",
                    m.Symbol("fill", (m.Fill(_green()),)),
                ),
            ),
            default_symbol=m.Symbol("fill", (m.Fill(_blue()),)),
            default_label="Other",
        ),
    )

    # 3. Vector graduated (ClassBreaksRenderer)
    graduated_layer = m.FeatureLayer(
        "Population",
        geometry_type="fill",
        renderer=m.ClassBreaksRenderer(
            field="POP_DENS",
            classes=(
                m.ClassBreak(
                    0.0,
                    100.0,
                    "Low",
                    m.Symbol("fill", (m.Fill(_green()),)),
                ),
                m.ClassBreak(
                    100.0,
                    500.0,
                    "High",
                    m.Symbol("fill", (m.Fill(_red()),)),
                ),
            ),
        ),
    )

    # 4. Vector line (dashed + offset + MarkerLine)
    line_layer = m.FeatureLayer(
        "Roads",
        geometry_type="line",
        renderer=m.SimpleRenderer(
            m.Symbol(
                "line",
                (
                    m.Line(_blue(), 2.25, "dash", (6.0, 3.0), offset_pt=1.5),
                    m.MarkerLine(
                        m.Marker(_red(), 6.0, "triangle", 90.0, m.Line(m.BLACK, 0.75)),
                        interval_pt=18.0,
                        offset_along_line_pt=4.5,
                        offset_pt=3.0,
                    ),
                ),
            ),
            "Highway",
        ),
    )

    # 5. Vector point / FontMarker
    point_layer = m.FeatureLayer(
        "POIs",
        geometry_type="marker",
        renderer=m.SimpleRenderer(
            m.Symbol(
                "marker",
                (
                    m.Marker(_amber(), 9.0, "star", 45.0, m.Line(m.BLACK, 1.0)),
                    m.FontMarker(
                        "A",
                        "ESRI Default Marker",
                        color=_red(),
                        size_pt=12.0,
                        angle=15.0,
                        outline=m.Line(m.WHITE, 0.75),
                    ),
                ),
            ),
            "Landmark",
        ),
    )

    # 6. Raster stretch
    raster_stretch = m.RasterLayer(
        "DEM_Stretch",
        opacity=0.9,
        renderer=m.RasterStretchRenderer(
            minimum=100.0,
            maximum=2500.0,
            ramp=m.ColorRamp(
                (
                    m.ColorStop(0.0, _blue()),
                    m.ColorStop(0.5, _green()),
                    m.ColorStop(1.0, _red()),
                )
            ),
            band=1,
        ),
    )

    # 7. Raster classify
    raster_classify = m.RasterLayer(
        "DEM_Classify",
        renderer=m.RasterClassifyRenderer(
            minimum=0.0,
            classes=(
                m.RasterClass(100.0, _blue(), "Low"),
                m.RasterClass(500.0, _green(), "Mid"),
                m.RasterClass(1500.0, _red(), "High"),
            ),
            band=1,
        ),
    )

    # 8. Raster unique
    raster_unique = m.RasterLayer(
        "LandCover_Unique",
        renderer=m.RasterUniqueValueRenderer(
            classes=(
                m.RasterClass(1.0, _green(), "Forest"),
                m.RasterClass(2.0, _amber(), "Cropland"),
                m.RasterClass(3.0, _blue(), "Water"),
            ),
            band=1,
        ),
    )

    # 9. Raster RGB
    raster_rgb = m.RasterLayer(
        "Ortho_RGB",
        opacity=0.95,
        renderer=m.RasterRgbRenderer(red_band=4, green_band=3, blue_band=2),
    )

    cases = [
        ("vector_single_poly", poly_single),
        ("vector_hatch_poly", poly_hatch),
        ("vector_unique", unique_layer),
        ("vector_graduated", graduated_layer),
        ("vector_line_markerline", line_layer),
        ("vector_point_fontmarker", point_layer),
        ("raster_stretch", raster_stretch),
        ("raster_classify", raster_classify),
        ("raster_unique", raster_unique),
        ("raster_rgb", raster_rgb),
    ]
    return [(name, m.LayerDocument((layer,), "test")) for name, layer in cases]


def test_sld_text_symbolizer() -> None:
    sld_text = """<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor xmlns="http://www.opengis.net/sld"
    xmlns:ogc="http://www.opengis.net/ogc"
    xmlns:se="http://www.opengis.net/se" version="1.1.0">
  <NamedLayer>
    <Name>Cities</Name>
    <UserStyle>
      <se:FeatureTypeStyle>
        <se:Rule>
          <se:Name>All</se:Name>
          <se:PointSymbolizer>
            <se:Graphic>
              <se:Mark>
                <se:WellKnownName>circle</se:WellKnownName>
                <se:Fill><se:SvgParameter name="fill">#ff0000</se:SvgParameter></se:Fill>
              </se:Mark>
              <se:Size>8</se:Size>
            </se:Graphic>
          </se:PointSymbolizer>
        </se:Rule>
        <se:Rule>
          <se:Name>Major</se:Name>
          <ogc:Filter>
            <ogc:PropertyIsGreaterThan>
              <ogc:PropertyName>POP</ogc:PropertyName>
              <ogc:Literal>100000</ogc:Literal>
            </ogc:PropertyIsGreaterThan>
          </ogc:Filter>
          <se:TextSymbolizer>
            <se:Label><ogc:PropertyName>CITY_NAME</ogc:PropertyName></se:Label>
            <se:Font>
              <se:SvgParameter name="font-family">Arial</se:SvgParameter>
              <se:SvgParameter name="font-size">12</se:SvgParameter>
              <se:SvgParameter name="font-weight">bold</se:SvgParameter>
            </se:Font>
            <se:Fill>
              <se:SvgParameter name="fill">#112233</se:SvgParameter>
            </se:Fill>
          </se:TextSymbolizer>
        </se:Rule>
      </se:FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
"""
    doc = parse_sld(sld_text)
    layer = doc.layer
    assert isinstance(layer, m.FeatureLayer)
    assert layer.labels_enabled and len(layer.labels) == 1
    lbl = layer.labels[0]
    assert lbl.expression == "[CITY_NAME]"
    assert lbl.font_family == "Arial"
    assert abs(lbl.size_pt - 9.0) < 1e-6
    assert lbl.bold is True
    assert '"POP" > 100000' in lbl.where
    qml = to_qml(doc)
    gs = json.loads(to_geostyler(doc))
    assert "<qgis" in qml
    assert any(
        sym.get("kind") == "Text" for rule in gs["rules"] for sym in rule["symbolizers"]
    )


@pytest.mark.parametrize("version", ("1.0.0", "1.1.0"))
@pytest.mark.parametrize(
    "original", [pytest.param(doc, id=name) for name, doc in _sld_cases()]
)
def test_sld_round_trip(version, original):
    parsed = parse_sld(to_sld(original, version=version))
    layer = parsed.layer
    expected = original.layer
    assert parsed.source_format == "sld"
    assert parsed.version == version
    assert type(layer) is type(expected)
    assert layer.name == expected.name
    assert type(layer.renderer) is type(expected.renderer)
    if isinstance(expected, m.FeatureLayer):
        assert layer.geometry_type == expected.geometry_type
        assert layer.scales == expected.scales
    else:
        assert layer.opacity == pytest.approx(expected.opacity)
        if isinstance(expected.renderer, RasterRgbRenderer):
            assert layer.renderer == expected.renderer
        else:
            assert layer.renderer.band == expected.renderer.band
    assert ET.fromstring(to_qml(parsed)).tag == "qgis"
    style = json.loads(to_geostyler(parsed))
    assert style["name"] == expected.name and style["rules"]


def test_sld_detection_cli_and_errors(tmp_path):
    original = _sld_cases()[0][1]
    directory = tmp_path / "styles"
    directory.mkdir()
    source = directory / "style.sld"
    source.write_text(to_sld(original), encoding="utf-8-sig")
    assert read_layer(source) == parse_sld(source) == parse_sld(str(source))
    assert main(["validate", str(source)]) == 0
    converted = tmp_path / "converted"
    assert (
        main(["convert", str(directory), "--format", "qml", "-o", str(converted)]) == 0
    )
    assert ET.parse(converted / "style.qml").getroot().tag == "qgis"

    for malformed in (
        b"<StyledLayerDescriptor><broken",
        b"<StyledLayerDescriptor>\xff",
    ):
        with pytest.raises(LyrFormatError):
            parse_sld(malformed)
    original_sld = to_sld(original)
    unsupported = original_sld.replace("<Rule>", "<Rule><CustomSymbolizer/>", 1)
    with pytest.raises(UnsupportedLyrFeatureError, match="CustomSymbolizer"):
        parse_sld(unsupported)
    recovered = parse_sld(unsupported, strict=False)
    assert recovered.layer == parse_sld(original_sld).layer
    assert len(recovered.warnings) == 1


@pytest.mark.parametrize(
    ("mode", "renderer"),
    [("values", RasterUniqueValueRenderer), ("intervals", RasterClassifyRenderer)],
)
def test_sld_10_color_map_type(mode, renderer):
    raster = _sld_cases()[7][1]
    source = to_sld(raster).replace(
        '<ColorMap type="intervals">', f'<ColorMap type="{mode}">'
    )
    assert isinstance(parse_sld(source).layer.renderer, renderer)


def audit_sld(*rules, version="1.0.0", namespace="http://www.opengis.net/sld"):
    return (
        f'<StyledLayerDescriptor xmlns="{namespace}" xmlns:ogc="http://www.opengis.net/ogc" version="{version}">'
        "<NamedLayer><Name>Test</Name><UserStyle><FeatureTypeStyle>"
        + "".join(rules)
        + "</FeatureTypeStyle></UserStyle></NamedLayer></StyledLayerDescriptor>"
    )


def audit_sld_rule(predicate="", scale=""):
    return f"<Rule>{predicate}{scale}<PointSymbolizer><Graphic><Mark/></Graphic></PointSymbolizer></Rule>"


def audit_geostyler(*conditions, scales=()):
    return json.dumps(
        {
            "name": "Test",
            "rules": [
                {
                    "name": str(index),
                    "filter": condition,
                    "symbolizers": [{"kind": "Mark", "color": "#234567"}],
                    **(
                        {"scaleDenominator": scales[index]}
                        if index < len(scales)
                        else {}
                    ),
                }
                for index, condition in enumerate(conditions)
            ],
        }
    ).encode()


@pytest.mark.parametrize("format_name", ["geostyler", "sld"])
def test_negation_must_match_category_union(format_name):
    categories = [["==", "code", "001"], ["==", "code", "002"]]
    if format_name == "geostyler":
        parse = parse_geostyler
        matching = audit_geostyler(*categories, ["!", ["||", *reversed(categories)]])
        arbitrary = audit_geostyler(*categories, ["!", ["==", "other", 7]])
    else:
        parse = parse_sld

        def equal(field, val):
            return (
                f"<ogc:PropertyIsEqualTo><ogc:PropertyName>{field}</ogc:PropertyName>"
                f"<ogc:Literal>{val}</ogc:Literal></ogc:PropertyIsEqualTo>"
            )

        def rule(condition):
            return audit_sld_rule(f"<ogc:Filter>{condition}</ogc:Filter>")

        first, second = equal("code", "001"), equal("code", "002")
        matching = audit_sld(
            rule(first),
            rule(second),
            rule(f"<ogc:Not><ogc:Or>{second}{first}</ogc:Or></ogc:Not>"),
        )
        else_filter = audit_sld(
            rule(first), rule(second), audit_sld_rule("<ElseFilter/>")
        )
        assert parse(else_filter).layer.renderer.default_symbol is not None
        arbitrary = audit_sld(
            rule(first), rule(second), rule(f"<ogc:Not>{equal('other', 7)}</ogc:Not>")
        )
    renderer = parse(matching).layer.renderer
    assert renderer.default_symbol is not None
    assert renderer.classes[0].values == (("001",),)
    with pytest.raises(UnsupportedLyrFeatureError, match="Negated"):
        parse(arbitrary)
    restored = parse(arbitrary, strict=False)
    assert restored.warnings and restored.layer.renderer.default_symbol is None


@pytest.mark.parametrize("format_name", ["geostyler", "sld"])
def test_conflicting_scales(format_name):
    if format_name == "geostyler":
        parse = parse_geostyler
        data = audit_geostyler(
            ["==", "a", 1], ["==", "a", 2], scales=({"max": 1000}, {"max": 9000})
        )
    else:
        parse = parse_sld
        data = audit_sld(
            audit_sld_rule(scale="<MaxScaleDenominator>1000</MaxScaleDenominator>"),
            audit_sld_rule(scale="<MaxScaleDenominator>9000</MaxScaleDenominator>"),
        )
    with pytest.raises(UnsupportedLyrFeatureError, match="Conflicting"):
        parse(data)
    if format_name == "sld":
        # An otherwise compatible two-rule style uses explicit category rules.
        other = "<ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>a</ogc:PropertyName><ogc:Literal>{}</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>"
        data = audit_sld(
            audit_sld_rule(
                other.format(1), "<MaxScaleDenominator>1000</MaxScaleDenominator>"
            ),
            audit_sld_rule(
                other.format(2), "<MaxScaleDenominator>9000</MaxScaleDenominator>"
            ),
        )
    assert "Conflicting" in parse(data, strict=False).warnings[0]


def test_endpoint_inclusivity_round_trip():
    raw = audit_geostyler(
        ["&&", [">", "v", 1], ["<", "v", 3]], ["&&", [">=", "v", 5], ["<", "v", 7]]
    )
    layer = parse_geostyler(raw).layer
    for restored in (
        layer,
        parse_geostyler(to_geostyler(layer).encode()).layer,
        parse_sld(to_sld(layer)).layer,
        parse_sld(to_sld(layer, version="1.1.0")).layer,
    ):
        assert [
            (row.lower, row.upper, row.include_lower, row.include_upper)
            for row in restored.renderer.classes
        ] == [(1, 3, False, False), (5, 7, True, False)]


def test_fill_opacity_multiplies_each_channel():
    style = {
        "name": "fill",
        "rules": [
            {
                "symbolizers": [
                    {
                        "kind": "Fill",
                        "color": "#00112280",
                        "opacity": 0.5,
                        "fillOpacity": 0.25,
                        "outlineColor": "#33445540",
                        "outlineOpacity": 0.6,
                    }
                ]
            }
        ],
    }
    layer = parse_geostyler(json.dumps(style).encode()).layer
    for restored in (layer, parse_geostyler(to_geostyler(layer).encode()).layer):
        (fill,) = restored.renderer.symbol.layers
        assert fill.color.alpha == pytest.approx(128 / 255 * 0.125)
        assert fill.outline.color.alpha == pytest.approx(64 / 255 * 0.3)


@pytest.mark.parametrize("format_name", ["geostyler", "1.0.0", "1.1.0"])
def test_raster_bounds_alpha_and_nodata(format_name):
    color = Color("RGB", (80, 120, 200), 0.35)
    nodata = Color("RGB", (8, 4, 2), 0.15)
    classes = (m.RasterClass(7, color, "Below?"), m.RasterClass(19, m.WHITE, "Above?>"))
    expected = RasterClassifyRenderer(0, classes, 2, nodata)
    layer = m.RasterLayer("Classes", renderer=expected, opacity=0.4)
    if format_name == "geostyler":
        restored = parse_geostyler(to_geostyler(layer).encode()).layer
    else:
        output = to_sld(layer, version=format_name)
        if format_name == "1.0.0":
            assert '<ColorMap type="intervals">' in output
        else:
            assert "<se:Opacity>0.4</se:Opacity>" in output
            assert '<se:Categorize thresholdsBelongTo="preceding"' in output
            assert ">19</se:Threshold>" in output
        restored = parse_sld(output).layer
    assert restored.renderer == expected
    assert restored.opacity == 0.4


def test_sld_categorize_preserves_external_threshold_ownership():
    rule = """<Rule><RasterSymbolizer><ColorMap>
    <Categorize thresholdsBelongTo="succeeding"><LookupValue>Rasterdata</LookupValue>
    <Value>#111111</Value><Threshold>7</Threshold><Value>#222222</Value>
    <Threshold>19</Threshold><Value>#333333</Value></Categorize>
    </ColorMap></RasterSymbolizer></Rule>"""
    layer = parse_sld(audit_sld(rule, version="1.1.0")).layer
    renderer = layer.renderer
    assert renderer.minimum is None
    assert [entry.value for entry in renderer.classes] == [7, 19]
    assert renderer.overflow_color.hex_rgb == "#333333"
    assert renderer.thresholds_belong_to == "succeeding"
    assert parse_sld(to_sld(layer, version="1.1.0")).layer.renderer == renderer


def test_compound_label_filters_across_exports():
    tree = [
        "||",
        ["==", "code", "O'Brien"],
        ["&&", ["!", [">=", "size", 3]], ["!=", "field", None]],
    ]
    raw = json.loads(audit_geostyler(None))
    raw["rules"].append(
        {
            "name": "Label",
            "filter": tree,
            "symbolizers": [
                {"kind": "Text", "label": "{{name}}", "fontWeight": "bold"}
            ],
        }
    )
    layer = parse_geostyler(json.dumps(raw).encode()).layer
    gs = json.loads(to_geostyler(layer))
    assert gs["rules"][1]["filter"] == tree
    restored = parse_sld(to_sld(layer)).layer
    assert restored.labels[0].where == layer.labels[0].where
    root = ET.fromstring(to_qml(restored))
    assert root.get("labelsEnabled") == "1"
    assert root.find("./labeling").get("type") == "rule-based"
    assert root.find("./labeling/rules/rule").get("filter") == (
        '"code" = \'O\'\'Brien\' OR NOT ("size" >= 3) AND "field" IS NOT NULL'
    )
    raw["rules"].pop(0)
    labels_only = parse_geostyler(json.dumps(raw).encode()).layer
    assert (
        ET.fromstring(to_qml(labels_only)).find("./labeling").get("type")
        == "rule-based"
    )


def test_multifield_qml_delimiter_handles_existing_separators():
    conditions = [
        ["&&", ["==", "a", "a?b"], ["==", "b", "c"]],
        ["&&", ["==", "a", "a"], ["==", "b", "b?c"]],
        ["&&", ["==", "a", "a\u241f\u241e"], ["==", "b", "c"]],
    ]
    layer = parse_geostyler(audit_geostyler(*conditions)).layer
    renderer = ET.fromstring(to_qml(layer)).find("renderer-v2")
    separator = renderer.get("attr").split("'")[1]
    values = {node.get("value") for node in renderer.findall("./categories/category")}
    assert len(values) == 3
    assert {
        separator.join(condition[i][2] for i in (1, 2)) for condition in conditions
    } == values


def test_multifield_qml_rejects_unrepresentable_scalar_collision():
    raw = audit_geostyler(
        ["&&", ["==", "a", 1], ["==", "b", "x"]],
        ["&&", ["==", "a", 1.0], ["==", "b", "x"]],
    )
    with pytest.raises(UnsupportedLyrFeatureError, match="share a QML key"):
        to_qml(parse_geostyler(raw))


@pytest.mark.parametrize("pattern", ["circle", "shape://horline", "shape://slash"])
def test_geostyler_pattern_applies_fill_opacity(pattern):
    graphic = {
        "kind": "Fill",
        "opacity": 0.5,
        "fillOpacity": 0.25,
        "outlineColor": "#123456",
        "graphicFill": {
            "kind": "Mark",
            "wellKnownName": pattern,
            "color": "#112233",
            "strokeColor": "#334455",
            "strokeOpacity": 0.5,
        },
    }
    style = json.loads(audit_geostyler(None))
    style["rules"][0]["symbolizers"] = [graphic]
    doc = parse_geostyler(json.dumps(style).encode())
    for result in (doc, parse_geostyler(to_geostyler(doc).encode())):
        (fill,) = result.layer.renderer.symbol.layers
        assert fill.color.alpha == 0.125
        assert fill.outline.color.alpha == 0.5
        if isinstance(fill, m.MarkerFill):
            assert fill.marker.color.alpha == 0.125
            assert fill.marker.outline.color.alpha == 0.0625
        elif isinstance(fill, m.LineFill):
            assert fill.line.color.alpha == 0.0625


def test_geostyler_unconditional_rule_is_not_the_default():
    data = audit_geostyler(None, ["==", "a", 1])
    with pytest.raises(UnsupportedLyrFeatureError, match="Unconditional"):
        parse_geostyler(data)
    doc = parse_geostyler(data, strict=False)
    assert len(doc.warnings) == 1 and "Unconditional" in doc.warnings[0]
    assert doc.layer.renderer.default_symbol is None
    assert doc.layer.renderer.classes[0].values == ((1,),)
    graded = audit_geostyler(None, ["&&", [">", "n", 1], ["<", "n", 3]])
    recovered = parse_geostyler(graded, strict=False)
    assert "Unconditional" in recovered.warnings[0]
    assert isinstance(recovered.layer.renderer, m.ClassBreaksRenderer)


def equality_filter(value, attributes=""):
    return (
        f"<ogc:Filter><ogc:PropertyIsEqualTo {attributes}>"
        "<ogc:PropertyName>code</ogc:PropertyName>"
        f"<ogc:Literal>{value}</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>"
    )


@pytest.mark.parametrize("value", ["1", "001", "true", " NaN "])
def test_sld_equality_preserves_literal_as_string(value):
    doc = parse_sld(audit_sld(audit_sld_rule(equality_filter(value))))
    assert doc.layer.renderer.classes[0].values == ((value,),)
    restored = parse_sld(to_sld(doc))
    assert restored.layer.renderer.classes[0].values == ((value,),)


def test_sld_case_insensitive_comparison_is_explicitly_unsupported():
    xml = audit_sld(audit_sld_rule(equality_filter("ABC", 'matchCase="false"')))
    with pytest.raises(UnsupportedLyrFeatureError, match="matchCase"):
        parse_sld(xml)
    assert "matchCase" in parse_sld(xml, strict=False).warnings[0]


@pytest.mark.parametrize(
    "predicate",
    [
        equality_filter("x") + "<ogc:Filter/>",
        equality_filter("x").replace(
            "<ogc:PropertyName>", '<ogc:PropertyName xmlns:ogc="urn:foreign">'
        ),
        equality_filter("x")
        .replace("<ogc:Filter>", '<Filter xmlns="urn:foreign">')
        .replace("</ogc:Filter>", "</Filter>"),
    ],
)
def test_sld_rejects_multiple_or_foreign_filters(predicate):
    with pytest.raises(LyrFormatError, match="multiple Filter|namespace"):
        parse_sld(audit_sld(audit_sld_rule(predicate)))


def test_sld_else_filter_stays_within_its_feature_type_style():
    xml = audit_sld(
        audit_sld_rule(equality_filter("first")),
        "</FeatureTypeStyle><FeatureTypeStyle>",
        audit_sld_rule(equality_filter("second")),
        audit_sld_rule("<ElseFilter/>"),
    )
    with pytest.raises(UnsupportedLyrFeatureError, match="scope"):
        parse_sld(xml)
    doc = parse_sld(xml, strict=False)
    assert "scope" in doc.warnings[0]
    assert doc.layer.renderer.default_symbol is None


def test_sld_else_filter_cannot_become_an_unconditional_label():
    xml = audit_sld(
        audit_sld_rule(),
        "</FeatureTypeStyle><FeatureTypeStyle>",
        "<Rule><ElseFilter/><TextSymbolizer><Label>Text</Label></TextSymbolizer></Rule>",
    )
    with pytest.raises(
        UnsupportedLyrFeatureError, match="ElseFilter on TextSymbolizer"
    ):
        parse_sld(xml)
    doc = parse_sld(xml, strict=False)
    assert doc.warnings and not doc.layer.labels


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_sld_finite_raster_input_cannot_overflow(version):
    if version == "1.0.0":
        stops = (
            '<ColorMapEntry quantity="-1e308" color="#000000"/>'
            '<ColorMapEntry quantity="1e308" color="#ffffff"/>'
        )
    else:
        stops = (
            "<Interpolate><InterpolationPoint><Data>-1e308</Data><Value>#000000</Value>"
            "</InterpolationPoint><InterpolationPoint><Data>1e308</Data><Value>#ffffff</Value>"
            "</InterpolationPoint></Interpolate>"
        )
    rule = f"<Rule><RasterSymbolizer><ColorMap>{stops}</ColorMap></RasterSymbolizer></Rule>"
    with pytest.raises(LyrFormatError, match="finite"):
        parse_sld(audit_sld(rule, version=version))


def test_sld_10_uses_implicit_ramp_mode():
    layer = m.RasterLayer("Test", renderer=m.RasterStretchRenderer(0, 255))
    xml = to_sld(layer, version="1.0.0")
    colormap = ET.fromstring(xml).find(".//{*}ColorMap")
    assert colormap.get("type") is None
    assert isinstance(parse_sld(xml).layer.renderer, m.RasterStretchRenderer)


def test_cim_finite_multipart_weights_cannot_overflow():
    ramp = {"type": "CIMAlgorithmicColorRamp", "fromColor": RED, "toColor": BLUE}
    layer = {
        "type": "CIMRasterLayer",
        "name": "Test",
        "colorizer": {
            "type": "CIMRasterStretchColorizer",
            "min": 0,
            "max": 255,
            "colorRamp": {
                "type": "CIMMultipartColorRamp",
                "weights": [1e308, 1e308],
                "colorRamps": [ramp, ramp],
            },
        },
    }
    with pytest.raises(LyrFormatError, match="Non-finite multipart ramp weight sum"):
        parse_lyrx(cim(layer))


@pytest.mark.parametrize("text", ["NaN", "Infinity", "1e309"])
def test_nonfinite_numeric_inputs(text):
    cim = {
        "type": "CIMLayerDocument",
        "version": "3.0.0",
        "layerDefinitions": [
            {"type": "CIMGroupLayer", "name": "Test", "minScale": text},
        ],
    }
    with pytest.raises(LyrFormatError, match="Non-finite"):
        parse_lyrx(json.dumps(cim).encode())
    with pytest.raises(LyrFormatError, match="finite"):
        parse_sld(
            audit_sld(
                audit_sld_rule(
                    f"<ogc:Filter><ogc:PropertyIsGreaterThan><ogc:PropertyName>n</ogc:PropertyName>"
                    f"<ogc:Literal>{text}</ogc:Literal></ogc:PropertyIsGreaterThan></ogc:Filter>"
                )
            )
        )


def test_batch_records_serialization_errors_and_continues(tmp_path, monkeypatch):
    from cartoport import cli

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for name in ("a", "b"):
        (inputs / f"{name}.json").write_bytes(audit_geostyler(None))
    export = cli._export

    def fail_first(document, *args):
        if not (tmp_path / "failed").exists():
            (tmp_path / "failed").touch()
            raise ValueError("Serialization failed")
        return export(document, *args)

    monkeypatch.setattr(cli, "_export", fail_first)
    report = tmp_path / "report.json"
    assert (
        main(
            [
                "convert",
                str(inputs),
                "--format",
                "json",
                "-o",
                str(tmp_path / "output"),
                "--report",
                str(report),
            ]
        )
        == 2
    )
    summary = json.loads(report.read_bytes())
    assert summary["error"] == 1
    assert summary["ok"] == 1


@pytest.mark.parametrize(
    "version,namespace,predicate",
    [
        ("9.9.9", "http://www.opengis.net/sld", ""),
        ("1.0.0", "urn:foreign", ""),
        ("1.0.0", "http://www.opengis.net/sld", "<ogc:Filter/>"),
    ],
)
def test_sld_rejects_invalid_header_and_empty_filter(version, namespace, predicate):
    with pytest.raises(LyrFormatError):
        parse_sld(
            audit_sld(audit_sld_rule(predicate), version=version, namespace=namespace)
        )


@pytest.mark.parametrize(
    "encoding,bom", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")]
)
def test_sld_utf16_bom_detection(tmp_path, encoding, bom):
    target = tmp_path / "style.any"
    xml = '<?xml version="1.0" encoding="UTF-16"?>' + audit_sld(audit_sld_rule())
    target.write_bytes(bom + xml.encode(encoding))
    assert read_layer(target) == parse_sld(target)
    assert read_layer(target).layer.name == "Test"


def test_duplicate_cim_uris_warn_or_fail():
    root = {
        "type": "CIMLayerDocument",
        "version": "3.0.0",
        "layers": ["same"],
        "layerDefinitions": [
            {"type": "CIMGroupLayer", "uRI": "same", "name": name}
            for name in ("First", "Second")
        ],
    }
    data = json.dumps(root).encode()
    with pytest.raises(LyrFormatError, match="Duplicate"):
        parse_lyrx(data)
    result = parse_lyrx(data, strict=False)
    assert result.layer.name == "First" and result.warnings
    del root["layers"]
    assert [
        layer.name
        for layer in parse_lyrx(json.dumps(root).encode(), strict=False).layers
    ] == ["First"]


def test_cim_hierarchy_limits():
    def doc(defs):
        return json.dumps(
            {
                "type": "CIMLayerDocument",
                "version": "3.0.0",
                "layerDefinitions": defs,
                "layers": ["0"],
            }
        ).encode()

    def group(index, children):
        return {
            "type": "CIMGroupLayer",
            "uRI": str(index),
            "name": str(index),
            "layers": children,
        }

    layers = [group(index, [str(index + 1)]) for index in range(63)]
    assert parse_lyrx(doc([*layers, group(63, [])])).layer.name == "0"
    with pytest.raises(LyrFormatError, match="size or depth"):
        parse_lyrx(doc([*layers, group(63, ["64"]), group(64, [])]))
    with pytest.raises(LyrFormatError, match="size or depth"):
        parse_lyrx(doc([group(0, ["1"] * 10_000), group(1, [])]))


@pytest.mark.parametrize("version", [9, 12])
def test_binary_hierarchy_depth_limit(version):
    def nested(depth):
        child = binary_feature(17, index=depth)
        for index in reversed(range(depth)):
            bounds = struct.pack("<HHddHI", 1, 0, 0, 0, 0, 1)
            header = binary_text("Parent") + bounds
            if version == 12:
                header += struct.pack("<Q", len(child))
            trailer = bytes(18) + struct.pack("<dI", 75, 0) + binary_text("")
            trailer += bytes(20 if version == 9 else 42)
            child = object_record(
                "group_layer", index, version, header + child + trailer
            )
        return child

    assert parse_layer_stream(nested(63)).layer.name == "Parent"
    with pytest.raises(LyrFormatError, match="size or depth"):
        parse_layer_stream(nested(64))


def test_binary_hierarchy_counts_reused_leaves():
    count = 10_000
    leaf = binary_feature(17, index=1)
    body = binary_text("Parent") + struct.pack("<HHddHI", 1, 0, 0, 0, 0, count)
    references = (GUIDS["feature_layer"] + struct.pack("<I", 1)) * (count - 1)
    trailer = bytes(18) + struct.pack("<dI", 75, 0) + binary_text("") + bytes(20)
    with pytest.raises(LyrFormatError, match="size or depth"):
        parse_layer_stream(
            object_record("group_layer", 0, 9, body + leaf + references + trailer)
        )


def test_binary_v22_preserves_popup_description():
    original = binary_feature(22)
    raw = (
        original[: -24 - len(binary_text(""))]
        + binary_text("Visible HTML")
        + original[-24:]
    )
    assert parse_layer_stream(raw).layer.html_description == "Visible HTML"


def test_gray_rounding_ties():
    assert Color("Gray", (50,)).rgba[:3] == (128, 128, 128)
    assert Color("Gray", (90,)).rgba[:3] == (230, 230, 230)


@pytest.mark.parametrize("export", [to_qml, to_sld])
def test_xml_rejects_forbidden_control_characters(export):
    data = audit_geostyler(["==", "key", "Invalid\x01value"])
    with pytest.raises(UnsupportedLyrFeatureError, match="Invalid XML"):
        export(parse_geostyler(data))


def test_geostyler_group_and_font_roundtrip():
    font = m.FontMarker("A", "Arial", "Bold", scale=(2, 1))
    layer = m.FeatureLayer(
        "Leaf",
        opacity=0.4,
        geometry_type="marker",
        renderer=m.SimpleRenderer(m.Symbol("marker", (font,))),
    )
    tree = m.GroupLayer(
        "Hidden/%",
        visibility=False,
        opacity=0.25,
        layers=(m.GroupLayer("Empty"), layer),
    )
    restored = parse_geostyler(json.dumps(to_geostyler_layers(tree)).encode()).layer
    assert restored.name == tree.name and restored.visibility is False
    assert restored.opacity == 0.25
    empty, leaf = restored.layers
    assert empty == m.GroupLayer("Empty")
    assert leaf.opacity == 0.4
    assert leaf.renderer.symbol.layers == (font,)
    empty_tree = m.GroupLayer("Empty")
    assert (
        parse_geostyler(json.dumps(to_geostyler_layers(empty_tree)).encode()).layer
        == empty_tree
    )


@pytest.mark.parametrize("version", ["1.2.0", "2.9.0", "3.6.0"])
def test_cim_versions_and_recognized_metadata(version):
    layer = {
        "type": "CIMFeatureLayer",
        "name": "Parcels",
        "popupInfo": {
            "type": "CIMPopupInfo",
            "fieldDescriptions": [
                {"type": "CIMPopupFieldDescription", "fieldName": "parcel"},
            ],
        },
        "layer3DProperties": {"type": "CIM3DLayerProperties"},
        "featureTable": {
            "dataConnection": {
                "type": "CIMFeatureDatasetDataConnection",
                "workspaceFactory": "FileGDB",
                "dataset": "parcels",
            }
        },
    }
    data = {
        "type": "CIMLayerDocument",
        "version": version,
        "elevationSurfaces": [{"type": "CIMMapElevationSurface"}],
        "layerDefinitions": [
            layer,
            {
                "type": "CIMTiledServiceLayer",
                "name": "Tile service",
                "serviceConnection": {
                    "type": "CIMAGSServiceConnection",
                    "serverConnection": {"type": "CIMInternetServerConnection"},
                },
            },
        ],
    }
    document = parse_lyrx(json.dumps(data).encode())
    assert document.version == version
    assert document.layers[0].datasource.dataset == "parcels"
    assert document.layers[1].name == "Tile service"
    assert "without a provider" in document.warnings[0]
    data["version"] = "4.0.0"
    with pytest.raises(
        UnsupportedLyrFeatureError, match="Unsupported CIM document version"
    ):
        parse_lyrx(json.dumps(data).encode())


def test_cim_vector_marker_mixed_graphics():
    marker = {
        "type": "CIMVectorMarker",
        "size": 8,
        "frame": {"xmin": -4, "ymin": -4, "xmax": 4, "ymax": 4},
        "anchorPoint": {"x": 0.25, "y": 0.125},
        "anchorPointUnits": "Relative",
        "markerGraphics": [
            {
                "type": "CIMMarkerGraphic",
                "symbol": LINE,
                "geometry": {"paths": [[[-3, 0], [3, 0]]]},
            },
            {
                "type": "CIMMarkerGraphic",
                "symbol": {
                    "type": "CIMPolygonSymbol",
                    "symbolLayers": [{"type": "CIMSolidFill", "color": RED}],
                },
                "geometry": {
                    "curveRings": [
                        [[1, 0], {"a": [[1, 0], [0, 0], 0, 1]}],
                        [[0, 0], {"b": [[2, 0], [0, 2], [2, 2]]}, [0, 0]],
                    ]
                },
            },
        ],
    }
    layer = {
        "type": "CIMFeatureLayer",
        "name": "Composite",
        "renderer": {
            "type": "CIMSimpleRenderer",
            "symbol": {
                "type": "CIMPointSymbol",
                "symbolLayers": [marker],
            },
        },
    }
    document = parse_lyrx(cim(layer))
    (symbol,) = document.layer.renderer.symbol.layers
    assert isinstance(symbol, m.VectorMarker)
    assert symbol.offset_pt == (-2, 1)
    qml = ET.fromstring(to_qml(document))
    mark = qml.find(".//layer[@class='SvgMarker']/Option/Option[@name='name']")
    svg = ET.fromstring(base64.b64decode(mark.attrib["value"].removeprefix("base64:")))
    polygon, line = list(svg)
    assert polygon.attrib["fill"] == "#ff0000"
    assert polygon.attrib["d"].count(" A ") == 2
    assert "C 0 -2 2 -2 2 0" in polygon.attrib["d"]
    assert line.attrib["d"] == "M -3 0 L 3 0"
    assert line.attrib["stroke-width"] == "1.5"

    for export in (to_geostyler, to_sld):
        with pytest.raises(UnsupportedLyrFeatureError, match="Composite vector marker"):
            export(document)

    marker["markerGraphics"][0]["geometry"] = {"curvePaths": [[[0, 0], {"x": []}]]}
    with pytest.raises(LyrFormatError, match="Unsupported marker curve segment"):
        parse_lyrx(cim(layer))


def test_binary_workspace_byte_array_variant():
    raw = object_record(
        "shapefile_factory",
        0,
        1,
        struct.pack("<I", 2)
        + binary_text("opaque")
        + struct.pack("<HI", 0x2011, 5)
        + b"\x00\xff\x13\x42\x00"
        + binary_text("property")
        + struct.pack("<Hi", 3, 42),
    )
    reader = LayerStream(raw)
    reader.record("shapefile_factory")
    assert reader.remaining == 0
    reader = LayerStream(raw[:27])
    with pytest.raises(LyrFormatError, match="exceeds|Truncated"):
        reader.record("shapefile_factory")


def test_binary_numbered_maplex_popup():
    record = object_record("popup_properties", 83, 2, bytes(60))
    reader = LayerStream(record, start_id=83)
    reader.record("popup_properties", maplex=True)
    assert reader.next_id == 84
    assert reader.remaining == 0
    with pytest.raises(LyrFormatError, match="Truncated"):
        LayerStream(record[:-1], start_id=83).record("popup_properties", maplex=True)


def test_binary_font_with_nonzero_charset():
    body = struct.pack("<HBHIB", 2, 0, 400, 100000, 4) + b"Font"
    record = GUIDS["font"] + struct.pack("<IB", 0, 1) + body
    reader = LayerStream(record)
    assert reader.record("font") == ("Font", False)
    assert reader.remaining == 0


def test_binary_extended_legend_label_prefix():
    flags = struct.pack("<H3I", 0, 1, 0, 1)
    null_fields = struct.pack("<HI", 2, 0) * 4
    legend = (
        bytes(16)
        + flags
        + null_fields
        + binary_text("Trees")
        + binary_text("")
        + bytes(20)
    )
    reader = LayerStream(object_record("legend_class", 0, 2, legend))
    assert reader.record("legend_class") == (None, "Trees", "")
    assert reader.remaining == 0


@pytest.mark.parametrize("feature_dataset, size", [(True, 4), (False, 2)])
def test_binary_enterprise_workspace_factory(feature_dataset, size):
    raw = GUIDS["enterprise_workspace_factory"] + struct.pack("<H", 2) + bytes(size)
    reader = LayerStream(raw)
    reader.workspace_properties(
        "enterprise_workspace_factory", feature_dataset=feature_dataset
    )
    assert reader.remaining == 0


def test_binary_temporal_display_footer():
    raw = (
        bytes(64)
        + object_record("display_expression", 0, 1, binary_text("feature"))
        + bytes(2)
        + object_record(
            "popup_properties",
            1,
            2,
            bytes(46)
            + binary_text("time_from")
            + binary_text("time_to")
            + binary_text("yyyy"),
        )
        + bytes(60)
        + struct.pack("<I", 8)
        + object_record("extension", 2, 1, bytes(26))
    )
    reader = LayerStream(raw)
    reader.temporal_display_footer()
    assert reader.remaining == 0 and reader.next_id == 3


def test_binary_serialized_maplex_template_before_next_label():
    body = struct.pack("<I", 4) + bytes(70)
    body += object_record("maplex_template", 1, 3, bytes(3084))
    reader = LayerStream(object_record("template", 0, 1, body))
    assert reader.record("template", between_labels=True) == 1
    assert reader.remaining == 0 and reader.next_id == 5


def test_cim_hatch_and_polygon_marker_placements():
    square = {
        "type": "CIMVectorMarker",
        "markerPlacement": {
            "type": "CIMMarkerPlacementInsidePolygon",
            "gridType": "Fixed",
            "stepX": 12,
            "stepY": 18,
            "offsetX": 2,
            "offsetY": 4,
        },
        "markerGraphics": [
            {
                "type": "CIMMarkerGraphic",
                "geometry": {
                    "rings": [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]],
                },
                "symbol": {
                    "type": "CIMPolygonSymbol",
                    "symbolLayers": [
                        {
                            "type": "CIMSolidFill",
                            "color": {"type": "CIMHSLColor", "values": [120, 100, 50]},
                        }
                    ],
                },
            }
        ],
    }
    hatch = {
        "type": "CIMHatchFill",
        "rotation": 45,
        "separation": 8,
        "lineSymbol": LINE,
    }
    document = parse_lyrx(
        cim(
            {
                "type": "CIMFeatureLayer",
                "name": "Pattern",
                "renderer": {
                    "type": "CIMSimpleRenderer",
                    "symbol": {
                        "type": "CIMPolygonSymbol",
                        "symbolLayers": [square, hatch],
                    },
                },
            }
        )
    )
    line_fill, marker_fill = document.layer.renderer.symbol.layers
    assert (line_fill.angle, line_fill.separation_pt) == (45, 8)
    assert marker_fill.marker.color.rgba == (0, 255, 0, 255)
    assert marker_fill.separation_pt == (12, 18) and marker_fill.offset_pt == (2, 4)
    qml = ET.fromstring(to_qml(document))
    assert qml.find(".//layer[@class='LinePatternFill']") is not None
    assert qml.find(".//layer[@class='PointPatternFill']") is not None
