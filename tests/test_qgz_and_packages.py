"""Native QGIS projects and safe ArcGIS package extraction."""

import json
import os
import shutil
import struct
import subprocess
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo

import pytest
from test_cfb_synthetic import compound
from test_mxd_parser import container, map_record
from test_parser_synthetic import LINE, binary_feature, cim

from cartoport import (
    DataSourceInfo,
    GroupLayer,
    LabelConfig,
    LyrFormatError,
    RasterLayer,
    RasterStretchRenderer,
    ScaleRange,
    SpatialReferenceInfo,
    UnsupportedLyrFeatureError,
    parse_package,
    read_layer,
    to_qgs,
    write_qgz,
)
from cartoport.cli import main
from cartoport.exporters.common import label_field, named_layers
from cartoport.exporters.qml import to_qml
from scripts.validation import qgis_launcher

WKT = (
    'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
    'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","4326"]]'
)
QGIS = pytest.mark.skipif(
    qgis_launcher() is None, reason="QGIS Python launcher unavailable"
)


def _cim_layer(
    workspace="workspace", dataset="dataset.shp", workspace_type="Shapefile"
):
    return {
        "type": "CIMFeatureLayer",
        "name": "CIM roads",
        "transparency": 20,
        "minScale": 50000,
        "maxScale": 1000,
        "spatialReference": {"wkt": WKT},
        "featureTable": {
            "geometryType": "esriGeometryPolyline",
            "dataConnection": {
                "workspaceFactory": workspace_type,
                "workspaceConnectionString": "DATABASE=" + workspace,
                "dataset": dataset,
            },
            "definitionExpression": "name IS NOT NULL",
        },
        "renderer": {"type": "CIMSimpleRenderer", "symbol": {"symbol": LINE}},
    }


@pytest.fixture
def inputs(tmp_path):
    feature = binary_feature(17)
    bad_wkt = b"PROJCS[synthetic]"
    encoded = WKT.encode("ascii")
    key = struct.pack("<I", len(bad_wkt)) + bad_wkt
    feature = feature.replace(key, struct.pack("<I", len(encoded)) + encoded)
    # Patch the layer before framing it so the MXD envelope keeps its correct size.
    map_feature = binary_feature(17, 32).replace(
        key, struct.pack("<I", len(encoded)) + encoded
    )
    map_bytes = map_record(30, 47, "Survey", map_feature).replace(
        struct.pack("<I", 4) + b"WKT\0", struct.pack("<I", len(encoded)) + encoded, 1
    )
    cases = {
        "legacy.lyr": compound(feature),
        "modern.lyrx": cim(_cim_layer()),
        "map.mxd": container(struct.pack("<I", 1) + map_bytes),
    }
    for name, contents in cases.items():
        (tmp_path / name).write_bytes(contents)
    return [tmp_path / name for name in cases]


def test_projects_from_layer_and_map_files(inputs, tmp_path):
    for index, source in enumerate(inputs):
        doc = read_layer(source)
        qgs = to_qgs(doc, base_dir=source.parent, title="Roads & maps")
        root = ET.fromstring(qgs)
        assert root.attrib["version"] == "3.40.0"
        assert root.findtext("title") == "Roads & maps"
        assert root.findtext("projectCrs/spatialrefsys/wkt") == WKT
        (node,) = root.findall("./projectlayers/maplayer")
        assert node.get("type") == "vector"
        assert node.get("geometry") == "Line"
        assert (
            node.findtext("datasource").split("|subset=")[0]
            == (tmp_path / "workspace/dataset.shp").as_posix()
        )
        assert node.findtext("provider") == "ogr"
        assert node.findtext("subsetString") == "name IS NOT NULL"
        assert node.findtext("layerOpacity") == "0.8"
        assert node.find("renderer-v2").get("type") == "singleSymbol"
        assert node.get("minScale") == "50000.0"
        assert node.get("maxScale") == "1000.0"
        destination = tmp_path / f"roads-{index}.qgz"
        assert (
            write_qgz(doc, destination, base_dir=tmp_path, title="Roads & maps")
            == destination
        )
        with ZipFile(destination) as archive:
            assert archive.namelist() == [destination.stem + ".qgs"]
            assert archive.read(archive.namelist()[0]).decode() == qgs


def _zip(path, entries):
    with ZipFile(path, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)


@pytest.mark.parametrize("suffix", [".lpk", ".mpk", ".lpkx", ".mpkx", ".ppkx"])
def test_package_resolves_gdb_shape_and_raster(tmp_path, suffix):
    gdb = _cim_layer("old/Geology.gdb", "FeatureDataset/Bedrock", "FileGDB")
    shape = _cim_layer("old/shapes", "districts", "Shapefile")
    shape["name"] = "Districts"
    shape["uRI"] = "CIMPATH=districts"
    gdb["uRI"] = "CIMPATH=bedrock"
    raster = {
        "type": "CIMRasterLayer",
        "uRI": "CIMPATH=dem",
        "name": "DEM",
        "dataConnection": {
            "workspaceConnectionString": "DATABASE=old/images",
            "dataset": "dem.tif",
        },
    }
    root = {
        "type": "CIMMapDocument",
        "version": "3.4.0",
        "mapDefinition": {"layers": [gdb["uRI"], shape["uRI"], raster["uRI"]]},
        "layerDefinitions": [gdb, shape, raster],
    }
    source = tmp_path / ("geology" + suffix)
    _zip(
        source,
        [
            ("commondata/Geology.gdb/tables", b"table"),
            ("commondata/shapes/Districts.shp", b"shape"),
            ("commondata/shapes/Districts.dbf", b"records"),
            ("commondata/images/dem.tif", b"raster"),
            ("maps/geology.mapx", json.dumps(root)),
        ],
    )
    assert parse_package(source).layers[0].datasource.workspace == "old/Geology.gdb"
    destination = tmp_path / "data"
    (destination / "commondata").mkdir(parents=True)
    marker = destination / "commondata/existing.txt"
    marker.write_text("existing", encoding="ascii")
    doc = parse_package(source, extract_dir=destination)
    assert marker.read_text(encoding="ascii") == "existing"
    with pytest.raises(FileExistsError):
        parse_package(source, extract_dir=destination)
    nodes = ET.fromstring(to_qgs(doc)).findall("./projectlayers/maplayer")
    assert [node.findtext("datasource").split("|subset=")[0] for node in nodes] == [
        (destination / "commondata/Geology.gdb").as_posix() + "|layername=Bedrock",
        (destination / "commondata/shapes/Districts.shp").as_posix(),
        (destination / "commondata/images/dem.tif").as_posix(),
    ]
    assert (destination / "commondata/shapes/Districts.dbf").read_bytes() == b"records"
    assert nodes[-1].findtext("provider") == "gdal"


@pytest.mark.parametrize(
    "member",
    [
        "../escape",
        "data\\..\\escape",
        "/escape",
        "\\escape",
        "x:escape",
        "data/NUL.txt",
        "data/a.",
        "data/a:stream",
    ],
)
def test_zip_slip_is_rejected_even_without_extraction(tmp_path, member):
    path = tmp_path / "bad.lpkx"
    _zip(path, [("roads.lyrx", cim(_cim_layer())), (member, b"bad")])
    with pytest.raises(LyrFormatError, match="Unsafe archive entry"):
        parse_package(path)
    with pytest.raises(LyrFormatError, match="Unsafe archive entry"):
        parse_package(path, extract_dir=tmp_path / "data", strict=False)
    assert not (tmp_path / "data").exists()


def test_corrupt_and_link_packages(tmp_path):
    path = tmp_path / "bad.mpkx"
    path.write_bytes(b"PK\x03\x04broken")
    with pytest.raises(LyrFormatError, match="ZIP"):
        parse_package(path)
    _zip(path, [("map.mapx", b"bad")])
    with pytest.raises(LyrFormatError, match="Invalid CIM map"):
        parse_package(path, extract_dir=tmp_path / "data")
    assert not (tmp_path / "data").exists()

    _zip(path, [("layer.lyrx", cim(_cim_layer())), ("data/blob", b"check CRC")])
    path.write_bytes(path.read_bytes().replace(b"check CRC", b"check BAD"))
    with pytest.raises(LyrFormatError, match="CRC"):
        parse_package(path, extract_dir=tmp_path / "data")
    assert not (tmp_path / "data").exists()

    link = ZipInfo("shortcut")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    _zip(path, [("layer.lyrx", cim(_cim_layer())), (link, b"target")])
    with pytest.raises(LyrFormatError, match="Unsafe archive entry"):
        parse_package(path)


@pytest.mark.filterwarnings("ignore:Duplicate name:UserWarning:zipfile")
@pytest.mark.parametrize(
    ("entries", "message"),
    [
        (["data/roads.shp", "DATA/second.shp"], "Conflicting archive entry"),
        (["data", "data/roads.shp"], "file as its parent"),
        (["data/roads.shp", "data\\roads.shp"], "Duplicate archive entry"),
    ],
)
def test_archive_collisions(tmp_path, entries, message):
    package = tmp_path / "conflict.mpkx"
    _zip(
        package,
        [("roads.lyrx", cim(_cim_layer())), *((name, b"data") for name in entries)],
    )
    with pytest.raises(LyrFormatError, match=message):
        parse_package(package, extract_dir=tmp_path / "extracted")
    assert not (tmp_path / "extracted").exists()


def test_missing_seven_zip(tmp_path, monkeypatch):
    path = tmp_path / "map.mpk"
    path.write_bytes(bytes.fromhex("377abcaf271c"))
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(UnsupportedLyrFeatureError, match="7z executable on PATH"):
        parse_package(path)


@pytest.mark.skipif(shutil.which("7z") is None, reason="7z unavailable")
def test_seven_zip(tmp_path):
    (tmp_path / "Test Roads.lyrx").write_bytes(cim(_cim_layer()))
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace/dataset.shp").write_bytes(b"shape")
    archive = tmp_path / "data.lpk"
    subprocess.run(
        ["7z", "a", "-t7z", str(archive), "Test Roads.lyrx", "workspace"],
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )
    doc = parse_package(archive, extract_dir=tmp_path / "data")
    assert doc.layer.datasource.workspace.endswith("/data/workspace/dataset.shp")


def test_cli_projects(inputs, tmp_path, capsys):
    assert main(["convert", str(inputs[0]), "--format", "qgs"]) == 0
    assert (
        ET.fromstring(capsys.readouterr().out).find("projectlayers/maplayer")
        is not None
    )
    source = tmp_path / "roads.lpkx"
    _zip(
        source,
        [("roads.lyrx", inputs[1].read_bytes()), ("workspace/dataset.shp", b"shape")],
    )
    target = tmp_path / "roads.qgz"
    assert main(["convert", str(source), "--format", "qgz", "-o", str(target)]) == 0
    assert main(["convert", str(source), "--format", "qgz", "-o", str(target)]) == 2
    with ZipFile(target) as archive:
        node = ET.fromstring(archive.read("roads.qgs")).find("projectlayers/maplayer")
        assert (
            node.findtext("datasource").split("|subset=")[0]
            == (tmp_path / "roads.qgz.data/workspace/dataset.shp").as_posix()
        )
    batch = tmp_path / "batch"
    assert main(["convert", str(tmp_path), "--format", "qgz", "-o", str(batch)]) == 0
    assert {entry.name for entry in batch.glob("*.qgz")} == {
        "legacy.qgz",
        "map.qgz",
        "modern.qgz",
        "roads.qgz",
    }


_QGIS_SCRIPT = """
import json
import sys
from pathlib import Path

from osgeo import ogr, osr
from qgis.core import Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsProject

assert Qgis.QGIS_VERSION == "4.4.1-Auckland", Qgis.QGIS_VERSION
app = QgsApplication([], False)
app.initQgis()
root = Path.cwd()
crs = osr.SpatialReference()
crs.ImportFromEPSG(4326)
for name, kind, wkt in (
    ("dataset", ogr.wkbLineString, "LINESTRING (0 0, 1 1)"),
    ("points", ogr.wkbPoint, "POINT (1 1)"),
    ("polygons", ogr.wkbPolygon, "POLYGON ((0 0, 1 0, 1 1, 0 0))"),
):
    target = root / "workspace" / (name + ".shp")
    source = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(target))
    layer = source.CreateLayer(name, crs, kind)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetField("name", "One")
    feature.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
    layer.CreateFeature(feature)
    source = None

project = QgsProject.instance()
manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for case in manifest:
    path = case["path"]
    assert project.read(path), path
    tree = project.layerTreeRoot()
    assert len(tree.findGroups(True)) == case["groups"], path
    leaves = tree.findLayers()
    assert len(project.mapLayers()) == len(leaves) == len(case["layers"]), path
    assert [leaf.name() for leaf in leaves] == [item["name"] for item in case["layers"]], path
    if case["crs"]:
        assert project.crs() == QgsCoordinateReferenceSystem.fromWkt(case["crs"]), path
        assert project.crs().isValid(), path
    for leaf, expected in zip(leaves, case["layers"]):
        layer = leaf.layer()
        assert layer.isValid(), (path, layer.name(), layer.source())
        assert leaf.isVisible() == expected["visible"], (path, layer.name())
        assert layer.renderer() is not None, (path, layer.name())
        assert layer.renderer().type() == expected["renderer"], (path, layer.name())
        opacity = layer.opacity() if layer.type() == Qgis.LayerType.Vector else layer.renderer().opacity()
        assert abs(opacity - expected["opacity"]) < 1e-9, (path, layer.name(), opacity)
        assert layer.hasScaleBasedVisibility() == expected["scale_visibility"], path
        if expected["scale_visibility"]:
            assert layer.minimumScale() == expected["min"], (path, layer.minimumScale())
            assert layer.maximumScale() == expected["max"], (path, layer.maximumScale())
        if layer.type() == Qgis.LayerType.Vector:
            assert layer.labelsEnabled() == expected["labels"], (path, layer.name())
            if expected["labels"]:
                assert layer.labeling() is not None, path
            assert layer.subsetString() == expected["subset"], (path, layer.subsetString())
        if expected["crs"]:
            assert layer.crs() == QgsCoordinateReferenceSystem.fromWkt(expected["crs"]), (
                path, layer.name(), layer.crs().authid()
            )
    project.clear()
"""


def _count_groups(layers):
    return sum(
        1 + _count_groups(layer.layers)
        for layer in layers
        if isinstance(layer, GroupLayer)
    )


def _verify_in_qgis(tmp_path, documents):
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace/grid.asc").write_text(
        "ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2\n3 4\n",
        encoding="ascii",
    )
    manifest = []
    for index, document in enumerate(documents):
        qgs = tmp_path / f"case-{index}.qgs"
        contents = to_qgs(document, base_dir=tmp_path)
        qgs.write_text(contents, encoding="utf-8")
        qgz = write_qgz(document, qgs.with_suffix(".qgz"), base_dir=tmp_path)
        root = ET.fromstring(contents)
        expected = []
        for _, layer in named_layers(document):
            if isinstance(layer, RasterLayer) and layer.renderer is None:
                renderer = "singlebandgray"
            else:
                style = ET.fromstring(to_qml(layer))
                render_node = style.find("renderer-v2")
                if render_node is None:
                    render_node = style.find("pipe/rasterrenderer")
                renderer = render_node.get("type")
            expected.append(
                {
                    "name": layer.name,
                    "renderer": renderer,
                    "visible": layer.visibility,
                    "opacity": layer.opacity,
                    "scale_visibility": bool(
                        layer.scales.min_scale or layer.scales.max_scale
                    ),
                    "min": layer.scales.min_scale or 100000000,
                    "max": layer.scales.max_scale,
                    "labels": bool(
                        getattr(layer, "labels_enabled", False)
                        and any(
                            label.enabled and label_field(label.expression)
                            for label in layer.labels
                        )
                    ),
                    "subset": layer.datasource.definition_query,
                    "crs": layer.spatial_reference.wkt
                    if layer.spatial_reference
                    else "",
                }
            )
        for path in (qgs, qgz):
            manifest.append(
                {
                    "path": str(path),
                    "groups": _count_groups(document.layers),
                    "layers": expected,
                    "crs": root.findtext("projectCrs/spatialrefsys/wkt"),
                }
            )
    script = tmp_path / "verify_projects.py"
    script.write_text(_QGIS_SCRIPT, encoding="utf-8")
    data = tmp_path / "projects.json"
    data.write_text(json.dumps(manifest), encoding="utf-8")
    result = subprocess.run(
        [str(qgis_launcher()), str(script), str(data)],
        cwd=tmp_path,
        env=dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            QT_QPA_PLATFORMTHEME="",
            QGIS_CUSTOM_CONFIG_PATH=str(tmp_path / "qgis-profile"),
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=150,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@QGIS
def test_synthetic_projects_read_in_qgis(inputs, tmp_path):
    documents = [read_layer(source) for source in inputs]
    vector = replace(
        documents[1].layer,
        labels_enabled=True,
        labels=(LabelConfig("Names", "[name]"),),
    )
    raster = RasterLayer(
        "Grid",
        opacity=0.35,
        scales=ScaleRange(25000, 500),
        spatial_reference=SpatialReferenceInfo(WKT),
        datasource=DataSourceInfo(workspace="workspace", dataset="grid.asc"),
        renderer=RasterStretchRenderer(1, 4, band=1),
    )
    group = GroupLayer(
        "Geology",
        opacity=0.5,
        layers=(
            GroupLayer("Nested", visibility=False, layers=(raster,)),
            vector,
            replace(raster, name="Plain grid", renderer=None),
        ),
    )
    documents.append(
        replace(documents[1], layers=(group, replace(vector, name="Sibling")))
    )
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "Main"},
                "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
            }
        ],
    }
    package = tmp_path / "portable.lpkx"
    _zip(
        package,
        [
            (
                "maps/roads.lyrx",
                cim(_cim_layer("old/vectors", "roads.geojson", "File")),
            ),
            ("commondata/vectors/roads.geojson", json.dumps(geojson)),
        ],
    )
    documents.append(parse_package(package, extract_dir=tmp_path / "extracted"))
    _verify_in_qgis(tmp_path, documents)


@QGIS
@pytest.mark.parametrize("suffix", [".lyr", ".mxd"])
def test_development_projects_read_in_qgis(tmp_path, suffix):
    samples = Path(__file__).resolve().parents[1] / "samples"
    matches = sorted(samples.glob(f"dev*/**/*{suffix}"))
    matches.extend(sorted(samples.glob(f"v02_dev/mxd/*{suffix}")))
    preferred = "terranes.lyr" if suffix == ".lyr" else "QUEST_InterpMap_2015_015.mxd"
    if not matches:
        pytest.skip(f"Development {suffix} samples unavailable")
    sample = next((path for path in matches if path.name == preferred), matches[0])
    document = read_layer(sample)

    def with_fixture(layer):
        if isinstance(layer, GroupLayer):
            return replace(layer, layers=tuple(map(with_fixture, layer.layers)))
        if isinstance(layer, RasterLayer):
            dataset = "grid.asc"
        else:
            geometry = layer.geometry_type.lower().removeprefix("esrigeometry")
            dataset = {
                "marker": "points.shp",
                "point": "points.shp",
                "multipoint": "points.shp",
                "line": "dataset.shp",
                "polyline": "dataset.shp",
            }.get(geometry, "polygons.shp")
        return replace(
            layer, datasource=DataSourceInfo(workspace="workspace", dataset=dataset)
        )

    _verify_in_qgis(
        tmp_path, [replace(document, layers=tuple(map(with_fixture, document.layers)))]
    )


def test_package_prefers_highest_version_folder(tmp_path):
    legacy = cim(_cim_layer("old/vectors", "legacy", "Shapefile"))
    modern_layer = _cim_layer("old/vectors", "modern", "Shapefile")
    modern_layer["name"] = "Modern"
    modern = cim(modern_layer)
    package = tmp_path / "versioned.lpkx"
    _zip(
        package,
        [
            ("v10/roads.lyrx", legacy),
            ("v101/roads.lyrx", modern),
        ],
    )
    doc = parse_package(package)
    assert [layer.name for layer in doc.layers] == ["Modern"]
