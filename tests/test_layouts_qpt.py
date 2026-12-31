"""Synthetic CIM layouts and native QGIS template loading."""

import json
import os
import subprocess
import xml.etree.ElementTree as ET
from textwrap import dedent

import pytest

from cartoport import (
    LayoutDocument,
    LayoutElement,
    LayoutPage,
    LyrFormatError,
    UnsupportedLyrFeatureError,
    parse_pagx,
    to_qpt,
)
from cartoport.cli import main
from scripts.validation import qgis_launcher


def _rect(x, y, w, h):
    return {"rings": [[[x, y], [x, y + h], [x + w, y + h], [x + w, y], [x, y]]]}


def _element(kind, name, x, y, w, h, **props):
    return {"type": kind, "name": name, "frame": _rect(x, y, w, h), **props}


def _bytes(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


@pytest.fixture
def pagx():
    return {
        "type": "CIMLayoutDocument",
        "mapDefinitions": [
            {
                "type": "CIMMap",
                "URI": "CIMPATH=map.xml",
                "spatialReference": {"wkid": 3857},
            }
        ],
        "layoutDefinition": {
            "type": "CIMLayout",
            "name": "Survey & fieldwork",
            "page": {"type": "CIMPage", "units": "Inch", "width": 8.5, "height": 11},
            "elements": [
                _element(
                    "CIMMapFrame",
                    "Main",
                    1,
                    3,
                    4,
                    3,
                    URI="CIMPATH=layout/map.xml",
                    rotation=5,
                    autoCamera={
                        "extent": {"xmin": 100, "ymin": 200, "xmax": 500, "ymax": 500}
                    },
                    view={
                        "viewableObjectPath": "CIMPATH=map.xml",
                        "camera": {"scale": 4000, "heading": 12},
                    },
                ),
                _element(
                    "CIMLegend",
                    "Legend",
                    5,
                    4,
                    2,
                    2,
                    title="Map key",
                    mapFrame="CIMPATH=layout/map.xml",
                ),
                _element(
                    "CIMScaleLine",
                    "Distance",
                    1,
                    2,
                    3,
                    1,
                    divisions=2,
                    division=100,
                    units="Meter",
                    unitLabel="m",
                    mapFrame="Main",
                ),
                _element(
                    "CIMMarkerNorthArrow",
                    "North",
                    7,
                    7,
                    1,
                    1,
                    mapFrame="Main",
                    northType="TrueNorth",
                ),
                _element(
                    "CIMGroupElement",
                    "Annotations",
                    1,
                    7,
                    6,
                    2,
                    elements=[
                        {
                            "type": "CIMGraphicElement",
                            "name": "Heading",
                            "visible": False,
                            "graphic": {
                                "type": "CIMParagraphTextGraphic",
                                "frame": _rect(1, 8, 5, 1),
                                "text": "Álbum & <map>\nsecond line",
                                "symbol": {
                                    "symbol": {"fontFamilyName": "Arial", "height": 15}
                                },
                            },
                        },
                        {
                            "type": "CIMGraphicElement",
                            "name": "Box",
                            "graphic": {
                                "type": "CIMPolygonGraphic",
                                "polygon": _rect(6, 7, 1, 2),
                            },
                        },
                    ],
                ),
                _element(
                    "CIMPictureElement", "Logo", 6, 1, 1, 1, pictureURL="logo.png"
                ),
            ],
        },
    }


def test_parse_and_export(pagx):
    layout = parse_pagx(b"\xef\xbb\xbf" + _bytes(pagx))
    assert isinstance(layout, LayoutDocument)
    assert layout.name == "Survey & fieldwork"
    assert layout.source_format == "pagx"
    assert layout.warnings == ()
    (page,) = layout.pages
    assert isinstance(page, LayoutPage)
    assert (page.width_mm, page.height_mm) == pytest.approx((215.9, 279.4))
    assert page.orientation == "Portrait"
    frame, legend, scale, north, group, picture = layout.elements
    assert isinstance(frame, LayoutElement)
    assert frame.kind == "map_frame"
    assert (frame.x_mm, frame.y_mm, frame.width_mm, frame.height_mm) == pytest.approx(
        (25.4, 127, 101.6, 76.2)
    )
    assert frame.rotation == 5
    assert frame.properties["extent"] == (100, 200, 500, 500)
    assert frame.properties["scale"] == 4000
    assert frame.properties["map_rotation"] == -12
    assert frame.properties["wkid"] == 3857
    assert legend.properties["title"] == "Map key"
    assert scale.properties["style"] == "Line Ticks Middle"
    assert north.properties["true_north"]
    heading, box = group.properties["elements"]
    assert not heading.visible
    assert heading.properties["font_size_pt"] == 15
    assert box.properties["shape"] == "rectangle"
    assert picture.properties["path"] == "logo.png"

    exported = to_qpt(layout)
    assert exported == to_qpt(layout)
    root = ET.fromstring(exported)
    assert root.tag == "Layout"
    assert root.get("units") == "mm"
    assert root.find("PageCollection/LayoutItem").get("type") == "65638"
    items = {item.get("id"): item for item in root.findall("LayoutItem")}
    assert [item.get("type") for item in items.values()] == [
        "65639",
        "65642",
        "65646",
        "65640",
        "65637",
        "65641",
        "65643",
        "65640",
    ]
    assert items["Main"].find("Extent").get("xmax") == "500"
    uid = items["Main"].get("uuid")
    assert items["Legend"].get("map_uuid") == uid
    assert items["Distance"].get("mapUuid") == uid
    assert items["North"].get("mapUuid") == uid
    assert items["Heading"].get("labelText") == "Álbum & <map>\nsecond line"
    assert items["Heading"].get("groupUuid") == items["Annotations"].get("uuid")
    assert items["Box"].find("symbol/layer").get("class") == "SimpleFill"


@pytest.mark.parametrize(
    ("units", "factor"),
    [
        ("Inch", 25.4),
        ("Millimeter", 1),
        ("Centimeter", 10),
        ("Point", 25.4 / 72),
        ({"type": "CIMLinearUnit", "uwkid": 1025}, 1),
    ],
)
def test_page_units(units, factor):
    layout = parse_pagx(
        _bytes(
            {
                "type": "CIMLayout",
                "page": {
                    "width": 5,
                    "height": 10,
                    "units": units,
                    "orientation": "Landscape",
                },
                "elements": [
                    _element("CIMTextElement", "Label", 1, 1, 2, 2, text="test")
                ],
            }
        )
    )
    (page,) = layout.pages
    assert (page.width_mm, page.height_mm) == pytest.approx((10 * factor, 5 * factor))
    assert page.orientation == "Landscape"
    (label,) = layout.elements
    assert (label.x_mm, label.y_mm, label.width_mm, label.height_mm) == pytest.approx(
        (factor, 2 * factor, 2 * factor, 2 * factor)
    )


@pytest.mark.parametrize(
    "data",
    [
        b"[]",
        b'{"type": "CIMMap"}',
        b'{"type":"CIMLayout","page":{"width":0,"height":1}}',
    ],
)
def test_invalid_document(data):
    for strict in (True, False):
        with pytest.raises(LyrFormatError):
            parse_pagx(data, strict=strict)


@pytest.mark.parametrize(
    "data",
    [
        b"{",
        b"\xff",
        b'{"type":"CIMLayout","page":{"width":NaN,"height":1}}',
        b'{"type":"CIMLayout","page":{"width":1e999,"height":1}}',
    ],
)
def test_invalid_json(data):
    with pytest.raises(LyrFormatError, match="Invalid layout JSON"):
        parse_pagx(data)
    layout = parse_pagx(data, strict=False)
    assert layout.pages == layout.elements == ()
    assert "Invalid layout JSON" in layout.warnings[0]
    with pytest.raises(LyrFormatError, match="without pages"):
        to_qpt(layout)


def test_camera_scale_supplies_missing_extent(pagx):
    frame = pagx["layoutDefinition"]["elements"][0]
    del frame["autoCamera"]
    frame["view"]["camera"].update(x=300, y=400)
    root = ET.fromstring(to_qpt(parse_pagx(_bytes(pagx))))
    extent = root.find("LayoutItem/Extent")
    assert {key: float(value) for key, value in extent.attrib.items()} == pytest.approx(
        {
            "xmin": 96.8,
            "xmax": 503.2,
            "ymin": 247.6,
            "ymax": 552.4,
        }
    )


def test_recoverable_elements(pagx):
    elements = pagx["layoutDefinition"]["elements"]
    elements[4]["elements"].append({"type": "CIMUnknown"})
    with pytest.raises(UnsupportedLyrFeatureError, match="CIMUnknown"):
        parse_pagx(_bytes(pagx))
    elements.insert(0, {"type": "CIMTextElement", "width": "invalid"})
    with pytest.raises(LyrFormatError, match="width"):
        parse_pagx(_bytes(pagx))
    layout = parse_pagx(_bytes(pagx), strict=False)
    assert len(layout.elements) == 6
    assert len(layout.elements[4].properties["elements"]) == 2
    assert len(layout.warnings) == 2
    assert "width" in layout.warnings[0]
    assert "CIMUnknown" in layout.warnings[1]


def test_cli(pagx, tmp_path, capsys):
    source = tmp_path / "layout.pagx"
    source.write_bytes(_bytes(pagx))
    assert main(["validate", str(source)]) == 0
    assert "1 pages" in capsys.readouterr().out
    assert main(["inspect", str(source)]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["source_format"] == "pagx"
    assert main(["convert", str(source), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == inspected
    target = tmp_path / "layout.qpt"
    assert main(["convert", str(source), "--format", "qpt", "-o", str(target)]) == 0
    assert ET.parse(target).getroot().tag == "Layout"
    assert main(["convert", str(source), "--format", "qml"]) == 3
    assert "qpt or json" in capsys.readouterr().err


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_qgis_loads_template(pagx, tmp_path):
    definition = pagx["layoutDefinition"]
    definition["pages"] = [
        definition.pop("page"),
        {"width": 200, "height": 100, "units": "Millimeter"},
    ]
    definition["elements"][-1]["pageIndex"] = 1
    (tmp_path / "logo.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        '<rect width="10" height="10" fill="black"/></svg>',
        encoding="utf-8",
    )
    definition["elements"][-1]["pictureURL"] = "logo.svg"
    template = tmp_path / "import.qpt"
    template.write_text(to_qpt(parse_pagx(_bytes(pagx))), encoding="utf-8")
    script = tmp_path / "load_template.py"
    script.write_text(
        dedent("""
        import math
        import sys
        from pathlib import Path

        from qgis.core import (
            QgsApplication, QgsLayoutItemGroup, QgsLayoutItemLabel, QgsLayoutItemLegend,
            QgsLayoutItemMap, QgsLayoutItemPicture, QgsLayoutItemScaleBar,
            QgsLayoutItemShape, QgsPathResolver, QgsPrintLayout, QgsProject,
            QgsReadWriteContext,
        )
        from qgis.PyQt.QtXml import QDomDocument

        app = QgsApplication([], False)
        app.initQgis()
        path = Path(sys.argv[1])
        dom = QDomDocument()
        assert dom.setContent(path.read_text(encoding="utf-8"))
        layout = QgsPrintLayout(QgsProject.instance())
        context = QgsReadWriteContext()
        context.setPathResolver(QgsPathResolver(str(path)))
        items, ok = layout.loadFromTemplate(dom, context)
        assert ok and layout.name() == "Survey & fieldwork"
        pages = layout.pageCollection()
        assert pages.pageCount() == 2
        for index, expected in enumerate(((215.9, 279.4), (200, 100))):
            size = pages.page(index).pageSize()
            assert math.isclose(size.width(), expected[0])
            assert math.isclose(size.height(), expected[1])
        by_name = {item.id(): item for item in items}
        classes = {
            "Main": QgsLayoutItemMap, "Legend": QgsLayoutItemLegend,
            "Distance": QgsLayoutItemScaleBar, "North": QgsLayoutItemPicture,
            "Annotations": QgsLayoutItemGroup, "Heading": QgsLayoutItemLabel,
            "Box": QgsLayoutItemShape, "Logo": QgsLayoutItemPicture,
        }
        for name, cls in classes.items():
            assert isinstance(by_name[name], cls), name
        frame = by_name["Main"]
        assert frame.crs().isValid() and frame.crs().authid() == "EPSG:3857"
        assert frame.extent().xMinimum() == 100 and frame.extent().yMaximum() == 500
        assert frame.mapRotation() == -12 and frame.itemRotation() == 5
        assert math.isclose(frame.positionWithUnits().x(), 25.4)
        assert math.isclose(frame.positionWithUnits().y(), 127)
        assert by_name["Legend"].linkedMap() == frame
        assert by_name["Legend"].title() == "Map key"
        assert by_name["Distance"].linkedMap() == frame
        assert by_name["Distance"].unitsPerSegment() == 100
        assert by_name["North"].linkedMap() == frame
        assert Path(by_name["North"].picturePath()).is_file()
        assert Path(by_name["Logo"].picturePath()).is_file()
        assert by_name["Logo"].page() == 1
        group = by_name["Annotations"]
        assert {item.id() for item in group.items()} == {"Heading", "Box"}
        assert by_name["Heading"].text() == "Álbum & <map>\\nsecond line"
        assert not by_name["Heading"].isVisible()
        assert by_name["Heading"].textFormat().size() == 15
        print("Template loaded and verified", flush=True)
    """),
        encoding="utf-8",
    )
    launcher = qgis_launcher()
    assert launcher is not None
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "QGIS_CUSTOM_CONFIG_PATH": str(tmp_path / "profile"),
        "PYTHONUTF8": "1",
    }
    result = subprocess.run(
        [str(launcher), str(script), str(template)],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Template loaded and verified" in result.stdout


def test_line_graphic_uses_native_polylines(pagx):
    pagx["layoutDefinition"]["elements"] = [
        {
            "type": "CIMGraphicElement",
            "name": "Line",
            "graphic": {
                "type": "CIMLineGraphic",
                "line": {"paths": [[[1, 2, None], [3, 4, None]], [[4, 5], [7, 5]]]},
                "symbol": {
                    "symbol": {
                        "type": "CIMLineSymbol",
                        "symbolLayers": [
                            {
                                "type": "CIMSolidStroke",
                                "width": 2,
                                "color": {
                                    "type": "CIMRGBColor",
                                    "values": [5, 10, 20, 50],
                                },
                            }
                        ],
                    }
                },
            },
        }
    ]
    document = parse_pagx(_bytes(pagx))
    (line,) = document.elements
    assert line.kind == "line"
    assert line.x_mm == pytest.approx(25.4)
    assert line.y_mm == pytest.approx(document.pages[0].height_mm - 127)
    assert line.properties["paths"][0][0] == pytest.approx((0, 76.2))
    items = ET.fromstring(to_qpt(document)).findall("LayoutItem")
    assert [item.get("type") for item in items] == ["65645", "65645"]
    assert [len(item.findall("nodes/node")) for item in items] == [2, 2]
    options = items[0].find("symbol/layer/Option")
    assert (
        options.find("Option[@name='line_color']")
        .get("value")
        .startswith("5,10,20,128,")
    )
    assert float(
        options.find("Option[@name='line_width']").get("value")
    ) == pytest.approx(2 * 25.4 / 72)
