"""Check the standalone bundle and exercise its Processing provider in QGIS."""

import json
import os
import subprocess
from zipfile import ZipFile

import pytest

from scripts.build_qgis_plugin import build_plugin
from scripts.validation import qgis_launcher
from scripts.verify_public_release import verify_plugin


def test_qgis_plugin_zip(tmp_path):
    first = build_plugin(tmp_path / "first")
    second = build_plugin(tmp_path / "second")
    assert first.name == "cartoport-0.1.0.zip"
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as archive:
        metadata = archive.read("cartoport/metadata.txt").decode("utf-8")
        assert "supportsQt6" not in metadata
        assert "icon=icon.svg" in metadata
        assert b"<svg" in archive.read("cartoport/icon.svg")
    verify_plugin(first)


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_qgis_processing_algorithms(tmp_path):
    bundle = build_plugin(tmp_path)
    with ZipFile(bundle) as archive:
        archive.extractall(tmp_path)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "mark.sld").write_text(
        """<StyledLayerDescriptor xmlns="http://www.opengis.net/sld" version="1.0.0"><NamedLayer><Name>Marks</Name>
        <UserStyle><FeatureTypeStyle><Rule><PointSymbolizer><Graphic><Mark>
        <WellKnownName>square</WellKnownName><Fill>
        <CssParameter name="fill">#336699</CssParameter>
        </Fill></Mark></Graphic></PointSymbolizer></Rule></FeatureTypeStyle>
        </UserStyle></NamedLayer></StyledLayerDescriptor>""",
        encoding="utf-8",
    )
    script = tmp_path / "verify_plugin.py"
    script.write_text(
        """
from pathlib import Path
from qgis.core import (
    Qgis, QgsApplication, QgsExpression, QgsExpressionContext, QgsFeature,
    QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsRuleBasedLabeling,
    QgsVectorLayer,
)
from cartoport import classFactory
from cartoport.cartoport import models as m, to_qml

assert Qgis.QGIS_VERSION.startswith("4."), Qgis.QGIS_VERSION
app = QgsApplication([], False)
app.initQgis()
plugin = classFactory(None)
plugin.initGui()
try:
    registry = QgsApplication.processingRegistry()
    project = QgsProject.instance()
    context = QgsProcessingContext()
    context.setProject(project)
    feedback = QgsProcessingFeedback()
    root = Path.cwd()
    source = root / "inputs" / "mark.sld"
    target = root / "mark.geostyler.json"

    def run(name, parameters):
        algorithm = registry.createAlgorithmById("cartoport:" + name)
        assert algorithm is not None, name
        result, ok = algorithm.run(parameters, context, feedback)
        assert ok, feedback.textLog()
        return result

    converted = run("convert_style", {
        "INPUT": str(source), "FORMAT": 1, "OUTPUT": str(target),
    })
    assert converted["LAYER_COUNT"] == 1
    assert target.is_file()

    for choice, extension in ((4, ".qgs"), (5, ".qgz")):
        project_path = root / ("project" + extension)
        converted = run("convert_style", {
            "INPUT": str(source), "FORMAT": choice, "OUTPUT": str(project_path),
        })
        assert converted["LAYER_COUNT"] == 1
        assert project_path.is_file()
        assert project.read(str(project_path))
        assert len(project.mapLayers()) == 1
        project.clear()

    layer = QgsVectorLayer("Point?crs=EPSG:4326", "target", "memory")
    project.addMapLayer(layer)
    applied = run("apply_style_to_layer", {
        "LAYER": layer.id(), "STYLE_FILE": str(target),
    })
    assert applied["OUTPUT"] == layer.id()
    assert applied["APPLIED_CHILD"] == "Marks"
    assert layer.renderer().symbol().color().name() == "#336699"

    batch = run("batch_convert_styles", {
        "INPUT_DIR": str(source.parent), "OUTPUT_DIR": str(root / "batch"),
    })
    assert batch["TOTAL_COUNT"] == batch["OK_COUNT"] == 1
    assert batch["UNSUPPORTED_COUNT"] == batch["ERROR_COUNT"] == 0
    assert (root / "batch" / "mark.qml").is_file()

    vector = QgsVectorLayer(
        "Point?crs=EPSG:4326&field=name:string&field=value:integer", "labels", "memory"
    )
    where = "(value >= 3 AND NOT (value = 4)) OR name = 'Always'"
    style = m.FeatureLayer(
        "Labels", labels_enabled=True,
        labels=(m.LabelConfig("Filtered", "[name]", where=where),),
        renderer=m.SimpleRenderer(m.Symbol("marker", (m.Marker(),))),
    )
    qml = root / "labels.qml"
    qml.write_text(to_qml(style), encoding="utf-8")
    assert vector.loadNamedStyle(str(qml))[1]
    assert vector.labelsEnabled() and isinstance(vector.labeling(), QgsRuleBasedLabeling)
    rule, = vector.labeling().rootRule().children()
    assert rule.filterExpression() == '"value" >= 3 AND NOT ("value" = 4) OR "name" = ' + repr("Always")
    assert rule.settings().fieldName == "name"
    expression = QgsExpression(rule.filterExpression())
    context = QgsExpressionContext()
    context.setFields(vector.fields())
    for name, value, expected in [("Other", 3, True), ("Other", 4, False), ("Always", 1, True)]:
        feature = QgsFeature(vector.fields())
        feature.setAttributes([name, value])
        context.setFeature(feature)
        assert bool(expression.evaluate(context)) == expected
finally:
    plugin.unload()
    assert registry.providerById("cartoport") is None
    project.clear()
""",
        encoding="utf-8",
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME="")
    env.pop("PYTHONPATH", None)
    env["QGIS_CUSTOM_CONFIG_PATH"] = str(tmp_path / "qgis-profile")
    result = subprocess.run(
        [str(qgis_launcher()), str(script)],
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
    summary = json.loads((tmp_path / "batch" / "batch_summary.json").read_text())
    assert summary["files"] == [
        {"file": "mark.sld", "outputs": ["mark.qml"], "status": "ok"}
    ]
