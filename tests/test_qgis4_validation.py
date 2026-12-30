"""Validate named styles and exact pixels using the QGIS Python runtime."""

import json

import pytest
from test_dev_samples import HAS_DEV_SAMPLES, SAMPLES

from cartoport import models as m
from cartoport import read_layer
from scripts.validation import qgis_launcher, run_qgis, style_specs


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_styles_roundtrip_and_pixels(tmp_path):
    manifest = []
    for index, source in enumerate(SAMPLES if HAS_DEV_SAMPLES else ()):
        doc = read_layer(source)
        case = tmp_path / str(index)
        case.mkdir()
        for roundtrip in (False, True):
            manifest.extend(style_specs(doc, source.name, case, roundtrip=roundtrip))
    for item in manifest:
        if item["id"] in ("terranes.lyr", "GeoStyler/terranes.lyr"):
            item["labels_enabled"] = True
    if HAS_DEV_SAMPLES:
        assert len(manifest) == 198

    vectors = (
        (
            "fill",
            m.Fill(m.Color("RGB", (220, 60, 40))),
            "POLYGON ((0 0, 2 0, 2 2, 0 2, 0 0))",
        ),
        ("line", m.Line(m.Color("RGB", (30, 140, 210)), 8), "LINESTRING (0 1, 2 1)"),
        (
            "marker",
            m.Marker(m.Color("RGB", (50, 180, 90)), 24, "square"),
            "POINT (1 1)",
        ),
    )
    for kind, layer, wkt in vectors:
        case = tmp_path / kind
        case.mkdir()
        doc = m.FeatureLayer(
            kind,
            geometry_type=kind,
            renderer=m.SimpleRenderer(m.Symbol(kind, (layer,))),
        )
        for roundtrip in (False, True):
            (item,) = style_specs(doc, kind, case, roundtrip=roundtrip)
            manifest.append(
                {**item, "wkt": wkt, "pixels": [(64, 64, layer.color.rgba[:3])]}
            )

    colors = [(255, 0, 128), (0, 200, 100), (64, 128, 255), (240, 200, 40)]
    raster = m.RasterLayer(
        "raster",
        renderer=m.RasterUniqueValueRenderer(
            tuple(
                m.RasterClass(index, m.Color("RGB", rgb), str(index))
                for index, rgb in enumerate(colors, 1)
            )
        ),
    )
    case = tmp_path / "raster"
    case.mkdir()
    for roundtrip in (False, True):
        (item,) = style_specs(raster, "raster", case, roundtrip=roundtrip)
        manifest.append(
            {
                **item,
                "pixels": [
                    (x, y, color)
                    for (x, y), color in zip(
                        ((32, 32), (96, 32), (32, 96), (96, 96)), colors
                    )
                ],
            }
        )

    results = run_qgis(manifest, tmp_path)
    assert results["qgis_version"].startswith("4.")
    assert len(results["styles"]) == len(manifest)
    failures = [item for item in results["styles"] if not item["ok"]]
    assert not failures, json.dumps(failures, indent=2)
    assert sum(len(item.get("pixels", ())) for item in results["styles"]) == 14


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_open_ranges_and_where_expression_in_qgis(tmp_path):
    symbol = m.Symbol("marker", (m.Marker(),))
    layer = m.FeatureLayer(
        "endpoints",
        geometry_type="marker",
        renderer=m.ClassBreaksRenderer(
            "n",
            (
                m.ClassBreak(1, 3, "Open", symbol, False, False),
                m.ClassBreak(5, 7, "Half-open", symbol, True, False),
            ),
        ),
        labels_enabled=True,
        labels=(
            m.LabelConfig(
                "Where",
                "[name]",
                where="[rock type] = 'A' AND ([n] > 2 OR [n] IS NULL)",
            ),
            m.LabelConfig("Quote", "[name]", where="[rock type] = 'O''Brien'"),
        ),
    )
    (style,) = style_specs(layer, "endpoints", tmp_path)
    assert style["renderer"] == "RuleRenderer"
    styles = [
        {
            **style,
            "expressions": {
                "source": "renderer",
                "fields": ["n"],
                "cases": [
                    ([1], [False, False]),
                    ([2], [True, False]),
                    ([3], [False, False]),
                    ([5], [False, True]),
                    ([6], [False, True]),
                    ([7], [False, False]),
                ],
            },
        },
        {
            **style,
            "id": "labels",
            "labels_enabled": True,
            "expressions": {
                "source": "labels",
                "fields": ["rock type", "n"],
                "cases": [
                    (["A", 2], [False, False]),
                    (["A", 3], [True, False]),
                    (["A", None], [True, False]),
                    (["B", 3], [False, False]),
                    (["O'Brien", 2], [False, True]),
                ],
            },
        },
    ]
    results = run_qgis(styles, tmp_path)
    assert results["qgis_version"] == "4.4.1-Auckland"
    assert all(item["ok"] for item in results["styles"]), results


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
def test_typed_multifield_categories_in_qgis(tmp_path):
    values = [
        None,
        "",
        1,
        "1",
        "\u2400",
        "\u24011",
        True,
        1.25,
        "\u241f",
        0.0001,
        1e5,
        -0.0,
    ]
    symbol = m.Symbol("marker", (m.Marker(),))
    layer = m.FeatureLayer(
        "categories",
        geometry_type="marker",
        renderer=m.UniqueValueRenderer(
            ("f", "g"),
            tuple(
                m.UniqueValueClass(((value, "x"),), str(index), symbol)
                for index, value in enumerate(values)
            ),
        ),
    )
    (style,) = style_specs(layer, "categories", tmp_path)
    style["expressions"] = {
        "source": "categories",
        "fields": ["f", "g"],
        "cases": [([value, "x"], [index]) for index, value in enumerate(values)],
    }
    results = run_qgis([style], tmp_path)
    assert results["styles"][0]["ok"], results
