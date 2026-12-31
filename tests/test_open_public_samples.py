"""Optional integration checks for all 14 open-public documents."""

import json
import os
import subprocess
from pathlib import Path
from textwrap import dedent

import pytest

from cartoport import parse_pagx, read_layer, to_qml, to_qpt, write_qgz
from cartoport.exporters.common import named_layers
from cartoport.models import FeatureLayer
from scripts.validation import qgis_launcher, spec

SAMPLES = Path(
    os.environ.get(
        "CARTOPORT_OPEN_PUBLIC_SAMPLES",
        Path(__file__).resolve().parents[1] / "samples" / "open_public",
    )
)
FILES = (
    "aprx/AddingLayers.aprx",
    "aprx/Chapter 1 Ex 1.aprx",
    "aprx/Chapter 1 Ex 1A.aprx",
    "lyr/AirC2_Airspace Control Means - Use.lyr",
    "lyr/NGD_Road.lyr",
    "lyrx/Buildings.lyrx",
    "lyrx/NGD_Road_stylesheet.lyrx",
    "lyrx/Water Lines by Size and Material.lyrx",
    "mapx/MilitaryAirTracks.mapx",
    "mapx/NewMap.mapx",
    "pagx/MapTemplateWithLegend.pagx",
    "pagx/ReportTemplate_Map.pagx",
    "pagx/ReportTemplate_Overflow.pagx",
    "pagx/ReportTemplate_OverflowLandscape.pagx",
)
pytestmark = pytest.mark.skipif(
    not SAMPLES.is_dir(), reason="Open-public samples unavailable"
)


def _lines(elements):
    return sum(
        len(element.properties["paths"])
        if element.kind == "line"
        else _lines(element.properties.get("elements", ()))
        for element in elements
    )


@pytest.fixture(params=FILES)
def public_document(request):
    path = SAMPLES / request.param
    assert path.is_file(), f"Missing corpus file {request.param}"
    if path.suffix == ".pagx":
        layout = parse_pagx(path, strict=True)
        assert layout.pages and _lines(layout.elements) and not layout.warnings
        return path, layout

    document = read_layer(path, strict=True)
    assert document.source_format == path.suffix[1:]
    assert any(isinstance(layer, FeatureLayer) for _, layer in named_layers(document))
    if path.suffix == ".aprx":
        assert len(document.layers) == (1 if path.stem == "AddingLayers" else 2)
        assert len(document.layers[0].layers) == (
            6 if path.stem == "AddingLayers" else 5
        )
    return path, document


def test_strict_open_public(public_document):
    path, document = public_document
    if path.suffix == ".lyr":
        assert any(layer.renderer for _, layer in named_layers(document))


def test_open_public_qgis(public_document, tmp_path):
    launcher = qgis_launcher()
    if launcher is None:
        pytest.skip("QGIS Python launcher unavailable")
    path, document = public_document
    payload = {"styles": []}
    if path.suffix == ".pagx":
        output = tmp_path / "layout.qpt"
        output.write_text(to_qpt(document), encoding="utf-8")
        payload.update(
            layout=str(output),
            pages=len(document.pages),
            lines=_lines(document.elements),
        )
    else:
        if path.suffix in {".aprx", ".mapx"}:
            output = tmp_path / "project.qgz"
            write_qgz(document, output)
            payload["project"] = str(output)
            payload["layer_names"] = sorted(
                layer.name for _, layer in named_layers(document)
            )
        for index, (name, layer) in enumerate(named_layers(document)):
            if isinstance(layer, FeatureLayer) and layer.renderer is not None:
                output = tmp_path / f"{index}.qml"
                output.write_text(to_qml(layer), encoding="utf-8")
                payload["styles"].append(spec(name, layer, output))
        # MilitaryAirTracks depends on a dictionary style and a remote tile service.
        if path.stem != "MilitaryAirTracks":
            assert payload["styles"] or "layout" in payload

    manifest = tmp_path / "input.json"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    run = tmp_path / "check_qgis.py"
    run.write_text(
        dedent("""
        import json
        import sys
        from pathlib import Path

        from qgis.PyQt.QtXml import QDomDocument
        from qgis.core import (
            Qgis, QgsApplication, QgsLayoutItemPolyline, QgsPathResolver,
            QgsPrintLayout, QgsProject, QgsReadWriteContext, QgsVectorLayer,
        )

        work = Path(sys.argv[1])
        app = QgsApplication([], False, str(work.parent / "profile"))
        app.initQgis()
        assert Qgis.QGIS_VERSION.split("-")[0] == "4.4.1", Qgis.QGIS_VERSION
        data = json.loads(work.read_text(encoding="utf-8"))
        project = QgsProject.instance()
        if "layout" in data:
            template = QDomDocument()
            assert template.setContent(Path(data["layout"]).read_text(encoding="utf-8"))[0]
            layout = QgsPrintLayout(project)
            context = QgsReadWriteContext()
            context.setPathResolver(QgsPathResolver(data["layout"]))
            items, ok = layout.loadFromTemplate(template, context)
            assert ok
            assert layout.pageCollection().pageCount() == data["pages"]
            lines = [item for item in items if isinstance(item, QgsLayoutItemPolyline)]
            assert len(lines) == data["lines"]
            assert all(len(item.nodes()) >= 2 for item in lines)
        if "project" in data:
            assert project.read(data["project"]), project.error()
            names = sorted(node.name() for node in project.layerTreeRoot().findLayers())
            assert names == data["layer_names"], names
        for item in data["styles"]:
            layer = QgsVectorLayer(item["geometry"], item["id"], "memory")
            assert layer.isValid(), item
            message, ok = layer.loadNamedStyle(item["qml"])
            assert ok, (item["id"], message)
            assert layer.renderer().type() == item["renderer"], item
        project.clear()
    """),
        encoding="utf-8",
    )
    command = [str(launcher), str(run), str(manifest)]
    result = subprocess.run(
        command,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME=""),
        capture_output=True,
        check=False,
        timeout=120,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr
