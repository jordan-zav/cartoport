"""Prepare and run a batch of QGIS checks from a standard Python process."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from cartoport import models as m
from cartoport import parse_geostyler, to_geostyler_layers, to_qml_layers
from cartoport.exporters.common import named_layers, parts

DEFAULT_SESSION = Path(tempfile.gettempdir())


def qgis_launcher() -> Path | None:
    launcher = os.environ.get("LYR_QGIS_PYTHON") or shutil.which("python-qgis.bat")
    if launcher and (path := Path(launcher)).is_file():
        return path.resolve()
    return None


def spec(identifier, document, qml_path):
    layer = document.layer if isinstance(document, m.LayerDocument) else document
    renderer = layer.renderer
    classes = None
    if isinstance(layer, m.FeatureLayer):
        geometry = layer.geometry_type.casefold()
        geometry = (
            "Point"
            if geometry
            in {"marker", "point", "esrigeometrypoint", "esrigeometrymultipoint"}
            else "LineString"
            if geometry in {"line", "polyline", "esrigeometrypolyline"}
            else "Polygon"
        )
        if isinstance(renderer, m.UniqueValueRenderer):
            name = "categorizedSymbol"
            classes = sum(len(item.values) for item in renderer.classes) + int(
                renderer.default_symbol is not None
            )
        elif isinstance(renderer, m.ClassBreaksRenderer):
            name, classes = "graduatedSymbol", len(renderer.classes)
        else:
            name = "singleSymbol"
    else:
        geometry = "raster"
        if isinstance(renderer, m.RasterClassifyRenderer):
            name, classes = "singlebandpseudocolor", len(renderer.classes)
        elif isinstance(renderer, m.RasterUniqueValueRenderer):
            name = (
                "paletted"
                if all(float(item.value).is_integer() for item in renderer.classes)
                else "singlebandpseudocolor"
            )
            classes = len(renderer.classes)
        elif isinstance(renderer, m.RasterStretchRenderer):
            name = "singlebandpseudocolor" if renderer.ramp else "singlebandgray"
            classes = len(renderer.ramp.stops) if renderer.ramp else None
        else:
            name = "multibandcolor"
    result = {
        "id": identifier,
        "geometry": geometry,
        "qml": str(qml_path),
        "renderer": name,
        "classes": classes,
        "opacity": layer.opacity,
    }
    if isinstance(layer, m.FeatureLayer):
        symbols = [entry.symbol for entry in getattr(renderer, "classes", ())]
        symbols.extend(
            filter(
                None,
                (
                    getattr(renderer, "symbol", None),
                    getattr(renderer, "default_symbol", None),
                ),
            )
        )
        glyphs = {
            part.character
            for symbol in symbols
            for part in parts(symbol.layers)
            if isinstance(part, m.FontMarker)
        }
        if glyphs:
            result["font_marker_characters"] = sorted(glyphs)
    return result


def style_specs(document, identifier, directory, *, roundtrip=False):
    prefix = "geostyler" if roundtrip else "source"
    styles = to_qml_layers(document)
    if roundtrip:
        encoded = json.dumps(to_geostyler_layers(document), allow_nan=False).encode(
            "utf-8"
        )
        document = parse_geostyler(encoded)
        restored = to_qml_layers(document)
        if restored.keys() != styles.keys():
            raise ValueError("GeoStyler round trip changed the layer paths")
        styles = restored
    layers = dict(named_layers(document))
    specs = []
    for index, (path, qml) in enumerate(styles.items()):
        target = directory / f"{prefix}-{index:04d}.qml"
        target.write_text(qml, encoding="utf-8")
        name = identifier if len(styles) == 1 else f"{identifier}/{path}"
        item = spec(
            name if not roundtrip else f"GeoStyler/{name}", layers[path], target
        )
        if item["renderer"] == "graduatedSymbol":
            render = ET.fromstring(qml).find("renderer-v2")
            item["renderer"] = render.get("type")
        specs.append(item)
    return specs


def run_qgis(specs, directory):
    launcher = qgis_launcher()
    if launcher is None:
        raise RuntimeError("Set LYR_QGIS_PYTHON to the QGIS Python launcher")
    manifest = directory / "qgis-input.json"
    output = directory / "qgis-results.json"
    manifest.write_text(json.dumps(specs, ensure_ascii=False), encoding="utf-8")
    script = Path(__file__).with_name("qgis_validate.py").resolve()
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        QT_QPA_PLATFORMTHEME="",
        QGIS_CUSTOM_CONFIG_PATH=str(directory / "qgis-profile"),
    )
    result = subprocess.run(
        [str(launcher), str(script), str(manifest), str(output)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    if result.returncode or not output.exists():
        raise RuntimeError(
            f"QGIS batch exited {result.returncode}: {result.stderr[-3000:]}"
        )
    return json.loads(output.read_text(encoding="utf-8"))
