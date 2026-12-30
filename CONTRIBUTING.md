# Contributing

Use Python 3.10 or later from the repository root.

~~~
python -m pip install build pytest ruff
python -m ruff check
python -m ruff format --check
python -m pytest tests
python -m build
python scripts/build_qgis_plugin.py
python scripts/verify_public_release.py
~~~

Stage new files before running the release audit so Git includes them in the scan. The audit checks tracked files for local drive paths and private project references. It also checks punctuation in the Spanish format and evaluation documents, validates the wheel metadata and file hashes, and compares the plugin ZIP with its sources.

Synthetic fixtures run in a clean checkout. Development-sample regression tests require the optional development fixtures. Set the `LYR_QGIS_PYTHON` environment variable to your QGIS 4 Python launcher to run the headless integration tests. If it is unset, the tests look for `python-qgis.bat` on PATH and skip when no launcher is available. The plugin test installs the contents of the built ZIP in a temporary directory and exercises all three Processing algorithms using a synthetic style.

Keep local data and machine-specific paths out of commits. Preserve the version and blind evaluation artifacts when working on ecosystem integration.
