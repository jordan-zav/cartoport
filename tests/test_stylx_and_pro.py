import json
import os
import sqlite3
import subprocess
from collections import Counter
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from cartoport import (
    Color,
    GroupLayer,
    LyrFormatError,
    MultiPartColorRamp,
    StyleLibrary,
    UnsupportedLyrFeatureError,
    parse_aprx,
    parse_mapx,
    parse_stylx,
    read_layer,
    to_qgis_style_xml,
)
from cartoport.models import PaletteColorRamp, TextSymbol
from scripts.validation import qgis_launcher

_SAMPLE = Path("v02_dev/stylx/GF2025-20_KITS_Strat_ArcStyle.stylx")


def _sample():
    samples = Path(
        os.environ.get(
            "CARTOPORT_SAMPLES", Path(__file__).resolve().parents[1] / "samples"
        )
    )
    path = samples / _SAMPLE
    if not path.is_file():
        pytest.skip("Development style sample unavailable")
    return path


def _rgb(r, g, b, a=100):
    return {"type": "CIMRGBColor", "values": [r, g, b, a]}


def _line():
    return {
        "type": "CIMLineSymbol",
        "symbolLayers": [
            {"type": "CIMSolidStroke", "color": _rgb(0, 0, 0), "width": 1},
            {"type": "CIMSolidStroke", "color": _rgb(255, 0, 0), "width": 2},
        ],
    }


def _stylx(path, rows):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE CLASSES (ID INTEGER PRIMARY KEY, NAME TEXT);
            INSERT INTO CLASSES VALUES (1, 'Color'), (2, 'Color Scheme'),
                (4, 'Line Symbol'), (6, 'Text Symbol'), (11, 'Grid');
            CREATE TABLE ITEMS (
                ID INTEGER PRIMARY KEY, CLASS INTEGER, NAME TEXT, CATEGORY TEXT,
                TAGS TEXT, KEY TEXT, CONTENT TEXT
            );
            CREATE TABLE meta (key TEXT, value TEXT);
            INSERT INTO meta VALUES ('cim_version', '3.4.0');
            CREATE TABLE BINARIES (ID INTEGER PRIMARY KEY, CONTENT BLOB);
            INSERT INTO BINARIES VALUES (1, X'1234');
        """)
        db.executemany(
            "INSERT INTO ITEMS VALUES (?, ?, ?, 'category', ' geological ; ; test ', ?, ?)",
            (
                (
                    idx,
                    class_id,
                    name,
                    f"key-{idx}",
                    json.dumps(node) + "\x00\x00" if isinstance(node, dict) else node,
                )
                for idx, (class_id, name, node) in enumerate(rows, 1)
            ),
        )
    return path


@pytest.fixture
def style_path(tmp_path):
    red = _rgb(255, 0, 0)
    blue = _rgb(0, 0, 255)
    fixed = {"type": "CIMFixedColorRamp", "colors": [red, blue]}
    random = {
        "type": "CIMRandomHSVColorRamp",
        "minH": 0,
        "maxH": 120,
        "minS": 30,
        "maxS": 40,
        "minV": 45,
        "maxV": 50,
        "minAlpha": 55,
        "maxAlpha": 60,
    }
    linear = {"type": "CIMLinearContinuousColorRamp", "fromColor": red, "toColor": blue}
    algorithmic = dict(linear, type="CIMAlgorithmicColorRamp")
    text = {
        "type": "CIMTextSymbol",
        "height": 13,
        "fontFamilyName": "Tahoma",
        "fontStyleName": "Italic",
        "symbol": {
            "type": "CIMPolygonSymbol",
            "symbolLayers": [{"type": "CIMSolidFill", "color": blue}],
        },
    }
    return _stylx(
        tmp_path / "test #%.stylx",
        [
            (1, "Red", red),
            (2, "Fixed", fixed),
            (2, "Random", random),
            (
                2,
                "Multipart",
                {
                    "type": "CIMMultipartColorRamp",
                    "colorRamps": [linear, algorithmic],
                    "weights": [1, 3],
                },
            ),
            (4, "Line", _line()),
            (4, "Line", _line()),
            (4, "Line (2)", _line()),
            (6, "Text", text),
            (
                11,
                "Grid",
                {"type": "CIMMeasuredGrid", "extra": {"type": "FutureGridPart"}},
            ),
        ],
    )


def test_stylx_and_xml(style_path):
    original = style_path.read_bytes()
    library = parse_stylx(str(style_path))
    assert isinstance(library, StyleLibrary)
    assert library.name == style_path.stem
    assert library.metadata == {"cim_version": "3.4.0", "binary_count": 1}
    assert library.skipped_items == ("Grid",)
    assert "CIMMeasuredGrid" in library.warnings[0]
    assert library.items == parse_stylx(original).items
    assert original == style_path.read_bytes()
    color, fixed, random, multipart, line, _, _, text = library.items
    assert (
        color.name,
        color.class_name,
        color.item_type,
        color.key,
        color.category,
        color.tags,
    ) == (
        "Red",
        "Color",
        "color",
        "key-1",
        "category",
        ("geological", "test"),
    )
    assert color.value == Color("RGB", (255, 0, 0))
    assert isinstance(fixed.value, PaletteColorRamp)
    assert [stop.offset for stop in fixed.value.stops] == [0, 0.5, 1]
    assert isinstance(random.value, PaletteColorRamp)
    for stop in random.value.stops:
        h, s, v = stop.color.values
        assert 0 <= h <= 120 and 30 <= s <= 40 and 45 <= v <= 50
        assert 0.55 <= stop.color.alpha <= 0.60
    assert isinstance(multipart.value, MultiPartColorRamp)
    assert [stop.offset for stop in multipart.value.stops] == [0, 0.25, 0.25, 1]
    assert [layer.width_pt for layer in line.value.layers] == [2, 1]
    assert isinstance(text.value, TextSymbol)
    assert text.value.font_family == "Tahoma"
    xml = to_qgis_style_xml(library)
    assert xml.startswith("<!DOCTYPE qgis_style>\n")
    root = ET.fromstring(xml)
    assert root.attrib == {"version": "2"}
    assert [node.tag for node in root] == [
        "symbols",
        "colorramps",
        "textformats",
        "labelsettings",
        "legendpatchshapes",
        "symbols3d",
        "materialsettings",
    ]
    assert [n.attrib["name"] for n in root.findall("./symbols/symbol")] == [
        "Line",
        "Line (3)",
        "Line (2)",
    ]
    assert len(root.findall("./symbols/symbol[@name='Line']/layer")) == 2
    for node in root.findall("./*/*"):
        assert node.get("tags") == "geological,test"


@pytest.mark.parametrize(
    ("kind", "components", "model"),
    [
        ("CIMGrayColor", [20, 90], "Gray"),
        ("CIMCMYKColor", [0, 25, 50, 75, 90], "CMYK"),
        ("CIMHSVColor", [180, 25, 50, 90], "HSV"),
        ("CIMLABColor", [60, 25, 50, 90], "Lab"),
        ("CIMLabColor", [60, 25, 50, 90], "Lab"),
    ],
)
def test_stylx_color_models(tmp_path, kind, components, model):
    value = {"type": kind, "values": components}
    path = _stylx(tmp_path / "color.stylx", [(1, model, value)])
    assert parse_stylx(path).items[0].value == Color(model, tuple(components[:-1]), 0.9)


def test_stylx_invalid_and_lenient(style_path, tmp_path):
    for data in (b"no sqlite database", style_path.read_bytes()[:512]):
        with pytest.raises(LyrFormatError, match="Invalid STYLX database"):
            parse_stylx(data, strict=False)
    path = _stylx(
        tmp_path / "bad.stylx",
        [
            (1, "bad JSON", b'{"type":'),
            (1, "unknown", {"type": "CIMFutureStyle"}),
            (1, "good", _rgb(1, 2, 3)),
        ],
    )
    with pytest.raises(LyrFormatError, match="bad JSON"):
        parse_stylx(path)
    library = parse_stylx(path, strict=False)
    assert [item.name for item in library.items] == ["good"]
    assert library.skipped_items == ("bad JSON", "unknown")


def _map(name="Main"):
    return {
        "type": "CIMMapDocument",
        "version": "3.4.0",
        "build": 1234,
        "mapDefinition": {"type": "CIMMap", "name": name, "layers": ["group", "first"]},
        "layerDefinitions": [
            {"type": "CIMFeatureLayer", "uRI": "first", "name": "First"},
            {
                "type": "CIMFeatureLayer",
                "uRI": "second",
                "name": "Second",
                "renderer": {"type": "CIMSimpleRenderer", "symbol": _line()},
            },
            {
                "type": "CIMGroupLayer",
                "uRI": "group",
                "name": "Group",
                "layers": ["second"],
            },
        ],
    }


def _map_bytes(root):
    return json.dumps(root).encode("utf-8-sig")


def _zip(entries):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, contents in entries:
            archive.writestr(name, contents)
    return data.getvalue()


def test_mapx(tmp_path):
    data = _map_bytes(_map())
    path = tmp_path / "map.MAPX"
    path.write_bytes(data)
    document = parse_mapx(data)
    assert document == parse_mapx(str(path)) == read_layer(path)
    other = tmp_path / "map.json"
    other.write_bytes(data)
    assert read_layer(other) == document
    assert (document.source_format, document.version, document.build) == (
        "mapx",
        "3.4.0",
        1234,
    )
    group, first = document.layers
    assert isinstance(group, GroupLayer)
    assert first.name == "First"
    assert group.layers[0].name == "Second"
    assert len(group.layers[0].renderer.symbol.layers) == 2


def test_mapx_malformed():
    for payload in (b'{"type":', b"[]"):
        with pytest.raises(LyrFormatError):
            parse_mapx(payload)
    root = _map()
    root["layerDefinitions"][2]["layers"] = ["missing"]
    with pytest.raises(LyrFormatError, match="Unresolved layer URI"):
        parse_mapx(_map_bytes(root))
    root["layerDefinitions"][2]["layers"] = ["group"]
    with pytest.raises(LyrFormatError, match="Cycle"):
        parse_mapx(_map_bytes(root))


def test_aprx(tmp_path):
    data = _zip(
        [
            ("maps/first.mapx", _map_bytes(_map())),
            ("manifest.json", b'{"type": "ProjectIndex"}'),
            ("elsewhere/second.json", _map_bytes(_map("Other"))),
            ("maps/standalone.json", _map_bytes({"type": "CIMMap", "name": "Empty"})),
        ]
    )
    path = tmp_path / "project.aprx"
    path.write_bytes(data)
    document = parse_aprx(data)
    assert document == parse_aprx(str(path)) == read_layer(path)
    assert document.source_format == "aprx"
    assert all(isinstance(group, GroupLayer) for group in document.layers)
    assert [group.name for group in document.layers] == ["Main", "Other", "Empty"]
    assert document.layers[0].layers == parse_mapx(_map_bytes(_map())).layers


@pytest.mark.parametrize(
    "name",
    [
        "../outside.txt",
        "maps/../../outside.mapx",
        r"maps\..\evil.json",
        "C" + ":\\outside",
        "/outside",
    ],
)
def test_aprx_rejects_zip_slip(name):
    with pytest.raises(LyrFormatError, match="Unsafe ZIP entry"):
        parse_aprx(_zip([(name, b"{}")]), strict=False)


def test_aprx_corruption_and_limits(monkeypatch):
    data = _zip([("map.mapx", _map_bytes(_map()))])
    for corrupt in (b"invalid ZIP", data[:-10]):
        with pytest.raises(LyrFormatError, match="Invalid ZIP project"):
            parse_aprx(corrupt)
    with pytest.raises(UnsupportedLyrFeatureError, match="No readable CIM map"):
        parse_aprx(_zip([("manifest.json", b"{}")]))
    mixed = _zip([("bad.mapx", b'{"type":'), ("map.mapx", _map_bytes(_map()))])
    with pytest.raises(LyrFormatError, match="bad.mapx"):
        parse_aprx(mixed)
    assert len(parse_aprx(mixed, strict=False).warnings) == 1
    monkeypatch.setattr("cartoport.pro_container._MAX_ENTRY_BYTES", 64)
    with pytest.raises(LyrFormatError, match="ZIP size limit"):
        parse_aprx(data)


def test_real_stylx():
    library = parse_stylx(_sample())
    assert Counter(item.class_name for item in library.items) == {
        "Color": 51,
        "Color Scheme": 24,
        "Point Symbol": 4,
        "Line Symbol": 11,
        "Polygon Symbol": 26,
        "Text Symbol": 11,
    }
    assert len(library.skipped_items) == len(library.warnings) == 11


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
@pytest.mark.parametrize("real", [False, True], ids=["synthetic", "dev-sample"])
def test_qgis_import_xml(tmp_path, style_path, real):
    xml = to_qgis_style_xml(parse_stylx(_sample() if real else style_path))
    (tmp_path / "styles.xml").write_text(xml, encoding="utf-8")
    script = tmp_path / "import_style.py"
    script.write_text(
        """
import json
import sys

from qgis.core import Qgis, QgsApplication, QgsStyle

app = QgsApplication([], False)
app.initQgis()
style = QgsStyle()
assert style.createMemoryDatabase()
assert style.importXml("styles.xml"), style.errorString()
entities = (
    (QgsStyle.SymbolEntity, style.symbolNames()),
    (QgsStyle.ColorrampEntity, style.colorRampNames()),
    (QgsStyle.TextFormatEntity, style.textFormatNames()),
)
expected = (41, 75, 11) if sys.argv[1] == "real" else (3, 4, 1)
counts = tuple(len(names) for _, names in entities)
assert counts == expected, (counts, expected)
if sys.argv[1] == "synthetic":
    ramp = style.colorRamp("Fixed")
    assert ramp.color(0.25).getRgb() == (255, 0, 0, 255)
    assert ramp.color(0.75).getRgb() == (0, 0, 255, 255)
    multipart = style.colorRamp("Multipart")
    assert multipart.color(0.249).blue() > 250
    assert multipart.color(0.251).red() > 250
    assert style.symbol("Line").symbolLayerCount() == 2
    assert style.textFormat("Text").size() == 13
print(json.dumps({
    "version": Qgis.QGIS_VERSION,
    "tags": [{name: style.tagsOfSymbol(entity, name) for name in names}
             for entity, names in entities],
}))
""",
        encoding="utf-8",
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME="")
    env.pop("PYTHONPATH", None)
    env["QGIS_CUSTOM_CONFIG_PATH"] = str(tmp_path / "qgis-profile")
    result = subprocess.run(
        [str(qgis_launcher()), str(script), "real" if real else "synthetic"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout.splitlines()[-1])
    print(f"QGIS {payload['version']}")
    root = ET.fromstring(xml)
    for tags, path in zip(
        payload["tags"], ("./symbols/*", "./colorramps/*", "./textformats/*")
    ):
        assert {name: sorted(values) for name, values in tags.items()} == {
            node.get("name"): sorted(set(node.get("tags").split(",")) - {""})
            for node in root.findall(path)
        }


def test_aprx_json_and_xml_references():
    xml = b"""<CIMFeatureLayer xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
        xmlns:c="http://www.esri.com/schemas/ArcGIS/2.9.0"
        xmlns:xs="http://www.w3.org/2001/XMLSchema">
        <Name>Parcel layer</Name><Visibility>false</Visibility>
        <FeatureTable xsi:type="c:CIMFeatureTable">
            <GeometryType>esriGeometryPolyline</GeometryType>
            <DataConnection xsi:type="c:CIMFeatureDatasetDataConnection">
                <Dataset>parcels</Dataset>
                <WorkspaceFactory>FileGDB</WorkspaceFactory>
                <WorkspaceConnectionString>DATABASE=survey.gdb</WorkspaceConnectionString>
            </DataConnection>
        </FeatureTable>
        <Renderer xsi:type="c:CIMSimpleRenderer">
            <Symbol xsi:type="c:CIMSymbolReference">
                <Symbol xsi:type="c:CIMLineSymbol">
                    <SymbolLayers>
                        <Item xsi:type="c:CIMSolidStroke">
                            <Width>3</Width>
                            <Color xsi:type="c:CIMRGBColor">
                                <Values><double>8</double><double>16</double>
                                    <double>24</double><double>50</double></Values>
                            </Color>
                        </Item>
                    </SymbolLayers>
                </Symbol>
            </Symbol>
        </Renderer>
    </CIMFeatureLayer>"""
    data = _zip(
        [
            (
                "map/map.xml",
                b"""<CIMMap xmlns="http://www.esri.com/schemas/ArcGIS/2.9.0">
            <Name>Map</Name><Layers><String>CIMPATH=map/group.json</String></Layers>
        </CIMMap>""",
            ),
            (
                "map/group.json",
                _map_bytes(
                    {
                        "type": "CIMGroupLayer",
                        "name": "Group",
                        "layers": ["CIMPATH=map/parcel.xml", "CIMPATH=map/road.xml"],
                    }
                ),
            ),
            ("map/parcel.xml", xml),
            ("map/road.xml", b'{"type":"CIMFeatureLayer","name":"Road"}'),
            (
                "map/unreferenced.json",
                b'{"type":"UnsupportedLayer","name":"Unreferenced"}',
            ),
        ]
    )
    document = parse_aprx(data)
    assert document.version == "2.9.0"
    parcel, road = document.layers[0].layers[0].layers
    assert (parcel.name, road.name) == ("Parcel layer", "Road")
    assert parcel.uri == "CIMPATH=map/parcel.xml"
    assert parcel.visibility is False
    assert (parcel.datasource.workspace, parcel.datasource.dataset) == (
        "survey.gdb",
        "parcels",
    )
    (stroke,) = parcel.renderer.symbol.layers
    assert stroke.width_pt == 3
    assert stroke.color.rgba == (8, 16, 24, 128)


@pytest.mark.parametrize(
    "uri, group, message",
    [
        ("CIMPATH=../outside.json", None, "Unsafe CIMPATH"),
        ("CIMPATH=missing.json", None, "Unresolved layer URI"),
        (
            "CIMPATH=group.json",
            {
                "type": "CIMGroupLayer",
                "name": "Cycle",
                "layers": ["CIMPATH=group.json"],
            },
            "Cycle",
        ),
    ],
)
def test_aprx_rejects_bad_references(uri, group, message):
    data = [("map.json", _map_bytes({"type": "CIMMap", "layers": [uri]}))]
    if group:
        data.append(("group.json", _map_bytes(group)))
    with pytest.raises(LyrFormatError, match=message):
        parse_aprx(_zip(data))


def test_aprx_rejects_xml_entities():
    data = _zip(
        [
            (
                "map.xml",
                b"""<!DOCTYPE CIMMap [<!ENTITY name "text">]>
        <CIMMap><Name>&name;</Name></CIMMap>""",
            ),
        ]
    )
    with pytest.raises(UnsupportedLyrFeatureError, match="No readable CIM map"):
        parse_aprx(data)
