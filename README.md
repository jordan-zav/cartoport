# cartoport

Convert ArcGIS Desktop .lyr, ArcMap .mxd and .mxt, ArcGIS Pro .lyrx, .mapx and supported .aprx projects, GeoStyler Style JSON, and OGC SLD through a shared Python model. Use the Python API or CLI to export ArcGIS Pro .stylx libraries to QGIS styles.xml. The package supports Python 3.10 and later, has zero runtime dependencies, and is licensed under MIT.

| Input | QGIS QML | GeoStyler JSON | SLD 1.0.0 / 1.1.0 | Model JSON |
| --- | --- | --- | --- | --- |
| ArcGIS Desktop .lyr | ✓ | ✓ | ✓ | ✓ |
| ArcMap .mxd / .mxt | ✓ | ✓ | ✓ | ✓ |
| ArcGIS Pro .lyrx | ✓ | ✓ | ✓ | ✓ |
| ArcGIS Pro .mapx / .aprx with embedded CIM map JSON | ✓ | ✓ | ✓ | ✓ |
| GeoStyler Style JSON | ✓ | ✓ | ✓ | ✓ |
| OGC SLD 1.0.0 / SE 1.1.0 | ✓ | ✓ | ✓ | ✓ |

## Command line

~~~
python -m pip install .
cartoport inspect layer.lyrx
cartoport validate layer.lyr
cartoport convert layer.lyr --format geostyler -o layer.geostyler.json
cartoport convert layer.geostyler.json --format qml -o layer.qml
cartoport convert layer.lyrx --format sld --sld-version 1.1.0 -o layer.sld
cartoport convert layer.sld --format qml -o layer.qml
cartoport convert layers --format qml -o converted --recursive --report summary.json
~~~

Use any of `qml`, `geostyler`, `json`, or `sld` in batch mode. Batch conversion scans .lyr, .lyrx, .mapx, .aprx, .json, and .sld files, reproduces the input subdirectory structure, and writes one QML per leaf of a group into a numbered style directory. The optional report lists output files and totals for successful, unsupported, and failed inputs. Use `--recursive` to include nested input directories.

Single-file conversion writes to standard output by default. A group exported as QML or GeoStyler in single-file mode produces a JSON map keyed by layer path. The CLI creates outputs exclusively. Exit codes are 0 for success, 2 for malformed input or I/O errors, and 3 for unsupported content. In batch mode, errors take precedence over unsupported inputs.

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

from cartoport import parse_stylx, to_qgis_style_xml

library = parse_stylx("library.stylx")
Path("styles.xml").write_text(to_qgis_style_xml(library), encoding="utf-8")
~~~

`parse_stylx` accepts bytes or a file path and returns a `StyleLibrary` with `StyleItem` entries, metadata, warnings, and the names of skipped items. Import the resulting XML through the QGIS Style Manager (or run `cartoport convert library.stylx --format qgis-style -o styles.xml`). Standalone colors become constant ramps, and text symbols become text formats.

`LyrFormatError` and `UnsupportedLyrFeatureError` provide format, stream, and object context when available. For CIM, GeoStyler, and SLD, `strict=False` collects warnings for recoverable cases. The reader preserves data-source references in the model without opening referenced datasets.

Cross-format conversions may simplify gradient fills and marker placement where style models differ. Both SLD exports preserve discrete raster classifications when read back by cartoport. Font markers require the corresponding font. See [format coverage](FORMAT.md) and the [evaluation report](REPORT.md).

## QGIS Processing plugin

Build the ZIP with `python scripts/build_qgis_plugin.py`. In QGIS 3.28 or later or QGIS 4, with Python 3.10 or later, open **Plugins → Manage and Install Plugins → Install from ZIP** and select `dist/cartoport-0.2.0.zip`. Enable **CartoPort** and open the Processing Toolbox. The ZIP bundles the reader and installs as a standalone plugin.

| Processing algorithm | Action |
| --- | --- |
| `cartoport:convert_style` | Convert a style file to any output in the matrix. Grouped QML exports have an index and a directory of individual styles. |
| `cartoport:apply_style_to_layer` | Apply a style to a loaded vector or raster layer. Choose a child layer by path or unique name for grouped reader inputs. QGIS loads native QML and SLD styles directly. |
| `cartoport:batch_convert_styles` | Convert a directory of styles, optionally including subdirectories, and write `batch_summary.json`. |

See the [contribution guide](CONTRIBUTING.md) for tests and release checks.
