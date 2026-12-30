"""ArcMap Maps stream tests with independent synthetic CFB fixtures."""

import json
import os
import struct
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from test_cfb_synthetic import compound
from test_parser_synthetic import binary_feature, binary_text, object_record

from cartoport import (
    GroupLayer,
    LyrFormatError,
    UnsupportedLyrFeatureError,
    parse_lyr,
    parse_mxd,
    read_layer,
    to_geostyler_layers,
    to_json,
    to_qml_layers,
    to_sld,
)
from cartoport.clsid import GUIDS
from cartoport.lyr_parser import parse_layer_stream
from scripts.validation import qgis_launcher, run_qgis, style_specs

MAP = UUID("e6bdaa76-4d35-11d0-98be-00805f7ced21").bytes_le
GRAPHICS = UUID("9646bb83-9512-11d2-a2f6-080009b6f22b").bytes_le
DEV_MAPS = (
    ("GBC_QUEST.mxd", ("QUEST",), 665),
    ("QUEST_Geophysics_2015_015.mxd", ("Layers",), 161),
    (
        "QUEST_InterpMap_2015_015.mxd",
        ("Main", " Mag RTP PG", "Main", "Grav IR", "Layers", " Mag RTP RD", "Main"),
        129,
    ),
)


def container(maps):
    file = bytearray(compound(maps))
    stream_name = "Layer\0".encode("utf-16-le")
    entry = file.index(stream_name)
    file[entry : entry + len(stream_name)] = "Maps\0\0".encode("utf-16-le")
    struct.pack_into("<H", file, entry + 64, 10)
    return bytes(file)


def map_record(map_id, graphics_id, name, *layers):
    return (
        MAP
        + struct.pack("<IH", map_id, 51)
        + binary_text(name)
        + struct.pack("<HI", 2, 0)
        + object_record(
            "coordinate_system",
            map_id + 1,
            6,
            struct.pack("<I", 4) + b"WKT\0" + bytes(99),
        )
        + struct.pack("<I", len(layers))
        + b"".join(struct.pack("<HII", 2, len(layer), 0) + layer for layer in layers)
        + struct.pack("<I", 0xFFFFFFFF)
        + GRAPHICS
        + struct.pack("<IHII", graphics_id, 6, 1, 0)
        + binary_text("<Default>")
        + bytes(4)
        + struct.pack("<I", 1)
    )


def test_single_map_exports_and_detection(tmp_path):
    feature = binary_feature(17, 32)
    data = container(struct.pack("<I", 1) + map_record(30, 47, "Survey", feature))
    path = tmp_path / "template.mxt"
    path.write_bytes(data)
    doc = parse_mxd(data)
    assert doc == parse_mxd(str(path)) == read_layer(path)
    assert isinstance(doc.layer, GroupLayer)
    assert doc.layer.name == "Survey"
    assert doc.layer.layers[0].datasource.dataset == "dataset"
    assert doc.source_format == "mxd"
    assert json.loads(to_json(doc))["layers"][0]["name"] == "Survey"
    qml = to_qml_layers(doc)
    assert qml.keys() == to_geostyler_layers(doc).keys()
    assert ET.fromstring(next(iter(qml.values()))).find("renderer-v2") is not None
    assert "LineSymbolizer" in to_sld(doc)
    with pytest.raises(LyrFormatError, match="Expected object ID 0"):
        parse_lyr(bytes(compound(feature)))


def test_map_back_reference_across_map_records():
    feature = binary_feature(17, 32)
    first = map_record(30, 47, "First", feature)
    second = map_record(48, 50, "Second", feature[:20])
    doc = parse_mxd(container(struct.pack("<I", 2) + first + second))
    assert [root.name for root in doc.layers] == ["First", "Second"]
    assert doc.layers[0].layers[0] is doc.layers[1].layers[0]
    assert len(to_qml_layers(doc)) == 2


def test_layer_payload_api_can_continue_an_object_table():
    objects = {}
    feature = binary_feature(17, 32)
    first = parse_layer_stream(feature, objects=objects, start_id=32)
    second = parse_layer_stream(feature[:20], objects=objects, start_id=47)
    assert first.version == 17
    assert second.layer is first.layer


def test_unsupported_payload_recovery_preserves_following_layer():
    unsupported = bytes.fromhex("0123456789abcdef0123456789abcdef") + struct.pack(
        "<I", 32
    )
    feature = binary_feature(17, 33)
    data = container(
        struct.pack("<I", 1) + map_record(30, 48, "Survey", unsupported, feature)
    )
    with pytest.raises(UnsupportedLyrFeatureError, match="Unknown CLSID"):
        parse_mxd(data)
    doc = parse_mxd(data, strict=False)
    assert len(doc.warnings) == 1
    assert "Unknown CLSID" in doc.warnings[0]
    assert doc.layer.layers[0].name == "Feature"


def test_lenient_mode_discards_objects_from_a_damaged_layer():
    damaged = binary_feature(17, 32) + b"unexpected"
    reference = damaged[:20]
    valid = binary_feature(17, 47)
    payload = map_record(30, 62, "Survey", damaged, reference, valid)
    doc = parse_mxd(container(struct.pack("<I", 1) + payload), strict=False)
    assert len(doc.layer.layers) == 1
    assert len(doc.warnings) == 2
    assert "Unrecognized framed layer tail" in doc.warnings[0]
    assert "Truncated stream" in doc.warnings[1]


def test_map_surround_references_without_inset():
    feature = binary_feature(17, 32)
    surround = MAP + struct.pack("<I", 30) + bytes.fromhex("0000010000000000f87f")
    record = bytearray(map_record(30, 47, "Survey", feature))
    record[-8:-8] = surround + surround
    doc = parse_mxd(container(struct.pack("<I", 1) + bytes(record)))
    assert doc.layer.name == "Survey"
    assert doc.layer.layers[0].name == "Feature"


def test_display_field_alt4():
    feature = binary_feature(17, 32).replace(
        GUIDS["display_field"], GUIDS["display_field_alt4"], 1
    )
    doc = parse_mxd(
        container(struct.pack("<I", 1) + map_record(30, 47, "Survey", feature))
    )
    assert doc.layer.layers[0].display_field == "name"


@pytest.mark.parametrize(
    "damage", ["count", "map-version", "layer-size", "truncated", "tail"]
)
def test_corrupt_maps(damage):
    feature = binary_feature(17, 32)
    maps = bytearray(struct.pack("<I", 1) + map_record(30, 47, "Survey", feature))
    if damage == "count":
        struct.pack_into("<I", maps, 0, 0xFFFFFFFF)
    elif damage == "map-version":
        struct.pack_into("<H", maps, 24, 52)
    elif damage == "layer-size":
        struct.pack_into("<I", maps, maps.index(feature) - 8, 0xFFFFFFFF)
    elif damage == "truncated":
        del maps[-12:]
    else:
        maps.extend(b"unexpected")
    with pytest.raises((LyrFormatError, UnsupportedLyrFeatureError)) as exc:
        parse_mxd(container(maps))
    assert exc.value.stream_name == "Maps"


@pytest.fixture(scope="module")
def dev_directory():
    directory = Path(
        os.environ.get("LYR_MXD_DEV_SAMPLES")
        or Path(__file__).resolve().parents[1] / "samples" / "v02_dev" / "mxd"
    )
    if not all((directory / name).is_file() for name, _, _ in DEV_MAPS):
        pytest.skip("ArcMap development samples unavailable")
    return directory


@pytest.mark.parametrize(("name", "maps", "layer_count"), DEV_MAPS)
def test_dev_maps(dev_directory, name, maps, layer_count):
    doc = parse_mxd(dev_directory / name)
    assert tuple(root.name for root in doc.layers) == maps
    assert not doc.warnings
    if len(maps) == 7:
        assert tuple(doc.layers[index].layers[-1].name for index in (2, 4, 6)) == (
            "Faults",
            "Mag RTP",
            "NTS Sheets",
        )
    styles = to_qml_layers(doc)
    assert len(styles) == layer_count
    assert all(ET.fromstring(style).tag == "qgis" for style in styles.values())


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_dev_map_styles_load_in_qgis(dev_directory, tmp_path):
    manifest = []
    for index, (name, _, layer_count) in enumerate(DEV_MAPS):
        doc = parse_mxd(dev_directory / name)
        case = tmp_path / str(index)
        case.mkdir()
        specs = style_specs(doc, name, case)
        assert len(specs) == layer_count
        manifest.extend(specs)
    results = run_qgis(manifest, tmp_path)
    assert results["qgis_version"] == "4.4.1-Auckland"
    assert len(results["styles"]) == len(manifest)
    failures = [item for item in results["styles"] if not item["ok"]]
    assert not failures, json.dumps(failures[:20], indent=2)
