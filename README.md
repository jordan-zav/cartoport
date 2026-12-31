# cartoport

Convert ArcGIS Desktop `.lyr`, ArcMap `.mxd` and `.mxt`, ArcGIS Pro `.lyrx`, `.mapx` and `.aprx` (CIM JSON and XML), ArcGIS packages (`.lpk`, `.mpk`, `.lpkx`, `.mpkx`, `.ppkx`), `.style` / `.stylx` symbol libraries, `.pagx` print layouts, GeoStyler Style JSON, and OGC SLD through a shared Python model. The package supports Python 3.10 and later, has zero runtime dependencies, and is licensed under MIT. A companion pure-Rust clean-room crate lives in `rust/cartoport-lyr/`.

| Input | QGIS QML | GeoStyler JSON | SLD 1.0.0 / 1.1.0 | Model JSON | QGIS QGS / QGZ |
| --- | --- | --- | --- | --- | --- |
| ArcGIS Desktop .lyr | ✓ | ✓ | ✓ | ✓ | ✓ |
| ArcMap .mxd / .mxt | ✓ | ✓ | ✓ | ✓ | ✓ |
| ArcGIS Pro .lyrx | ✓ | ✓ | ✓ | ✓ | ✓ |
| ArcGIS Pro .mapx / .aprx | ✓ | ✓ | ✓ | ✓ | ✓ |
| ArcGIS packages .lpk / .mpk / .lpkx / .mpkx / .ppkx | ✓ | ✓ | ✓ | ✓ | ✓ |
| GeoStyler Style JSON | ✓ | ✓ | ✓ | ✓ | ✓ |
| OGC SLD 1.0.0 / SE 1.1.0 | ✓ | ✓ | ✓ | ✓ | ✓ |

ArcGIS Pro .pagx print layouts can be exported to QGIS .qpt templates or model JSON.

## Command line

~~~
python -m pip install .
cartoport inspect layer.lyrx
cartoport validate layer.lyr
cartoport validate layout.pagx
cartoport inspect layout.pagx
cartoport convert layout.pagx --format qpt -o layout.qpt
cartoport convert layout.pagx --format json -o layout.json
cartoport convert layer.lyr --format geostyler -o layer.geostyler.json
cartoport convert layer.geostyler.json --format qml -o layer.qml
cartoport convert layer.lyrx --format sld --sld-version 1.1.0 -o layer.sld
cartoport convert layer.sld --format qml -o layer.qml
cartoport convert map.mxd --format qgs -o map.qgs
cartoport convert map.mpkx --format qgz -o map.qgz
cartoport convert layers --format qml -o converted --recursive --report summary.json
~~~

Use `qml`, `geostyler`, `json`, `sld`, `qgs`, or `qgz` in batch mode. Batch conversion scans layer files, maps, projects, packages, GeoStyler JSON, and SLD, reproduces the input subdirectory structure, and writes one QML per leaf of a group into a numbered style directory. The optional report lists output files and totals for successful, unsupported, and failed inputs. Use `--recursive` to include nested input directories. Batch QPT conversion scans .pagx files. Batch JSON conversion includes .pagx alongside the other inputs.

Single-file text conversion writes to standard output by default. QGZ and package-to-project conversion require an output path. Package-to-project conversion extracts data into a sibling .data directory. Keep the extracted data available when opening the project. A group exported as QML or GeoStyler in single-file mode produces a JSON map keyed by layer path. The CLI creates outputs exclusively. Exit codes are 0 for success, 2 for malformed input or I/O errors, and 3 for unsupported content. In batch mode, errors take precedence over unsupported inputs.

## Python API

~~~python
from cartoport import parse_sld, read_layer, to_qml, to_sld

document = read_layer("layer.lyrx")
style = to_sld(document, version="1.1.0")
restored = parse_sld(style)
qml = to_qml(restored)
~~~

`read_layer` dispatches .mapx and .aprx by extension and detects binary .lyr/.mxd, CIM map JSON, GeoStyler JSON, and SLD by content. `parse_mapx` reads the ordered layers of a CIM map. `parse_aprx` reads ZIP projects with embedded .mapx or CIM map JSON files and returns one group per map. `parse_mxd` reads ArcMap .mxd and .mxt files, turning map frames into groups with inset maps nested inside their parent frame (use `strict=False` to keep readable layers and collect warnings for skipped layer records). Like `parse_lyr`, `parse_lyrx`, `parse_geostyler`, and `parse_sld`, all accept bytes or a file path. `parse_sld` also accepts XML text. Use `to_qml_layers` and `to_geostyler_layers` for groups or multiple roots. `parse_geostyler` also reads a serialized map from `to_geostyler_layers` and rebuilds groups from layer paths.

~~~python
from pathlib import Path

from cartoport import parse_package, to_qgs, write_qgz

document = parse_package("map.mpkx", extract_dir="map_data")
Path("map.qgs").write_text(to_qgs(document, title="Survey"), encoding="utf-8")
write_qgz(document, "map.qgz", title="Survey")
~~~

`to_qgs` returns project XML and `write_qgz` writes a ZIP containing a single .qgs file. Both accept a layer or a document, an optional project title, and a `base_dir` for resolving relative data source paths. The project keeps the layer tree and uses OGR for vector data and GDAL for rasters. The .qgz archive stores the project and references the original or extracted datasets on disk.

`parse_package` reads the embedded project, map, or layer using the existing document parsers. ZIP is built in. For 7-Zip archives, put the `7z` executable on PATH. Supply `extract_dir` to keep the package files and relink matching local data, including shapefiles, file geodatabases and rasters. Extraction refuses to overwrite existing files. Missing or ambiguous data references retain their original values. Without `extract_dir`, only the embedded document is read.

~~~python
from pathlib import Path

from cartoport import parse_stylx, to_qgis_style_xml

library = parse_stylx("library.stylx")
Path("styles.xml").write_text(to_qgis_style_xml(library), encoding="utf-8")
~~~

`parse_stylx` accepts bytes or a file path and returns a `StyleLibrary` with `StyleItem` entries, metadata, warnings, and the names of skipped items. Import the resulting XML through the QGIS Style Manager (or run `cartoport convert library.stylx --format qgis-style -o styles.xml`). Standalone colors become constant ramps, and text symbols become text formats.

For ArcMap .style libraries stored in unencrypted Jet 4 databases, use
`parse_style` with the same exporter.

```python
from cartoport import parse_style, to_qgis_style_xml

library = parse_style("library.style", strict=False)
xml = to_qgis_style_xml(library)
```

`parse_style` accepts a path or bytes. It reads fill, line, marker, and text
symbols, standalone colors, and algorithmic and multipart ramps. The library
reports skipped layout tables and, with `strict=False`, unsupported or malformed
style objects. Character markers retain their original font family. Install the
corresponding fonts in QGIS for the original glyphs.

`LyrFormatError` and `UnsupportedLyrFeatureError` provide format, stream, and object context when available. For CIM, GeoStyler, and SLD, `strict=False` collects warnings for recoverable cases. The reader preserves data-source references in the model without opening referenced datasets.

Cross-format conversions may simplify gradient fills and marker placement where style models differ. Both SLD exports preserve discrete raster classifications when read back by cartoport. Font markers require the corresponding font. See [format coverage](FORMAT.md) and the [evaluation report](REPORT.md).

### Print layouts

~~~python
from pathlib import Path

from cartoport import parse_pagx, to_qpt

layout = parse_pagx("layout.pagx", strict=False)
Path("layout.qpt").write_text(to_qpt(layout), encoding="utf-8")
~~~

`parse_pagx` accepts a file path or JSON bytes and returns a `LayoutDocument` with `LayoutPage` and `LayoutElement` entries. The dimensions and page-local positions are in millimetres, measured from the top-left corner. Lenient mode skips unsupported or malformed elements and records warnings. In lenient mode invalid JSON returns an empty model with a warning. QPT conversion requires a readable page.

Load the .qpt from the QGIS layout editor. Map frames and legends use layers in the receiving QGIS project. Keep relative image assets with the template. North arrows use a bundled QGIS SVG, and polygon graphics use a rectangular bounding box. The native import was tested with QGIS 4.4.1. See [layout coverage](FORMAT.md#disenos-de-impresion-pagx-y-plantillas-qpt).

## QGIS Processing plugin

Build the ZIP with `python scripts/build_qgis_plugin.py`. In QGIS 3.28 or later or QGIS 4, with Python 3.10 or later, open **Plugins → Manage and Install Plugins → Install from ZIP** and select `dist/cartoport-0.1.0.zip`. Enable **CartoPort** and open the Processing Toolbox. The ZIP bundles the reader and installs as a standalone plugin.

| Processing algorithm | Action |
| --- | --- |
| `cartoport:convert_style` | Convert a style file to any output in the matrix. Grouped QML exports have an index and a directory of individual styles. |
| `cartoport:apply_style_to_layer` | Apply a style to a loaded vector or raster layer. Choose a child layer by path or unique name for grouped reader inputs. QGIS loads native QML and SLD styles directly. |
| `cartoport:batch_convert_styles` | Convert a directory of styles, optionally including subdirectories, and write `batch_summary.json`. |

## Rust crate (`rust/cartoport-lyr`)

A standalone, zero-dependency, pure-Rust clean-room `.lyr` reader lives in [`rust/cartoport-lyr`](rust/cartoport-lyr/Cargo.toml) (`MIT`, `no_std`-friendly / `wasm32`-ready core with `std`), documented alongside the integration proposal in [`docs/RUSTGIS_RFC.md`](docs/RUSTGIS_RFC.md).

## Open-source ecosystem & interoperability

CartoPort is built to interoperate with and complement the open-source geospatial cartography stack:

- **[GeoCat/bridge-style](https://github.com/GeoCat/bridge-style)** (MIT) — mature Python style converter centered on QGIS ↔ GeoStyler ↔ SLD/MapLibre/Mapfile and `.lyrx` → GeoStyler/SLD. CartoPort complements it with standalone `.lyr`, `.mxd`/`.mxt`, `.mapx`/`.aprx`, `.lpk`/`.mpk`/`.lpkx`/`.mpkx`/`.ppkx`, `.style`/`.stylx`, `.pagx`, and bidirectional GeoStyler/SLD → QGIS QML without requiring an active QGIS runtime.
- **[GeoStyler](https://geostyler.org/)** (BSD-2-Clause) — open JSON cartographic interchange schema supported as both input and output.
- **[GDAL / OpenFileGDB](https://gdal.org/)** (MIT) — handles vector/raster data formats (including File Geodatabase `.gdb`), while CartoPort focuses on the cartographic styling, project, package, and layout layer.
- **[opengeos/RustGIS](https://github.com/opengeos/RustGIS)** (Apache-2.0) — target ecosystem for the standalone `cartoport-lyr` Rust crate.

See the [contribution guide](CONTRIBUTING.md) for tests and release checks.
