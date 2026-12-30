# cartoport

Convert ArcGIS Desktop .lyr, ArcGIS Pro .lyrx, GeoStyler Style JSON, and OGC SLD through a shared Python model. The package supports Python 3.10 and later, has zero runtime dependencies, and is licensed under MIT.

| Input | QGIS QML | GeoStyler JSON | SLD 1.0.0 / 1.1.0 | Model JSON |
| --- | --- | --- | --- | --- |
| ArcGIS Desktop .lyr | ✓ | ✓ | ✓ | ✓ |
| ArcGIS Pro .lyrx | ✓ | ✓ | ✓ | ✓ |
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

Use any of `qml`, `geostyler`, `json`, or `sld` in batch mode. Batch conversion scans .lyr, .lyrx, .json, and .sld files, reproduces the input subdirectory structure, and writes one QML per leaf of a group into a numbered style directory. The optional report lists output files and totals for successful, unsupported, and failed inputs. Use `--recursive` to include nested input directories.

Single-file conversion writes to standard output by default. A group exported as QML or GeoStyler in single-file mode produces a JSON map keyed by layer path. The CLI creates outputs exclusively. Exit codes are 0 for success, 2 for malformed input or I/O errors, and 3 for unsupported content. In batch mode, errors take precedence over unsupported inputs.

## Python API

~~~python
from cartoport import parse_sld, read_layer, to_qml, to_sld

document = read_layer("layer.lyrx")
style = to_sld(document, version="1.1.0")
restored = parse_sld(style)
qml = to_qml(restored)
~~~

`read_layer` detects the input format by content. `parse_lyr`, `parse_lyrx`, `parse_geostyler`, and `parse_sld` accept bytes or a file path. `parse_sld` also accepts XML text. Use `to_qml_layers` and `to_geostyler_layers` for groups or multiple roots. `parse_geostyler` also reads a serialized map from `to_geostyler_layers` and rebuilds groups from layer paths.

`LyrFormatError` and `UnsupportedLyrFeatureError` provide format, stream, and object context when available. For CIM, GeoStyler, and SLD, `strict=False` collects warnings for recoverable cases. The reader preserves data-source references in the model without opening referenced datasets.

Cross-format conversions may simplify gradient fills and marker placement where style models differ. Both SLD exports preserve discrete raster classifications when read back by cartoport. Font markers require the corresponding font. See [format coverage](FORMAT.md) and the [evaluation report](REPORT.md).

## QGIS Processing plugin

Build the ZIP with `python scripts/build_qgis_plugin.py`. In QGIS 3.28 or later or QGIS 4, with Python 3.10 or later, open **Plugins → Manage and Install Plugins → Install from ZIP** and select `dist/cartoport-0.1.0.zip`. Enable **CartoPort** and open the Processing Toolbox. The ZIP bundles the reader and installs as a standalone plugin.

| Processing algorithm | Action |
| --- | --- |
| `cartoport:convert_style` | Convert a style file to any output in the matrix. Grouped QML exports have an index and a directory of individual styles. |
| `cartoport:apply_style_to_layer` | Apply a style to a loaded vector or raster layer. Choose a child layer by path or unique name for grouped reader inputs. QGIS loads native QML and SLD styles directly. |
| `cartoport:batch_convert_styles` | Convert a directory of styles, optionally including subdirectories, and write `batch_summary.json`. |

See the [contribution guide](CONTRIBUTING.md) for tests and release checks.
