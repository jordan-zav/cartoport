import json
import os
import subprocess
from collections import Counter
from pathlib import Path
from struct import pack, pack_into
from xml.etree import ElementTree as ET

import pytest

from cartoport import (
    LyrFormatError,
    UnsupportedLyrFeatureError,
    parse_style,
    to_qgis_style_xml,
)
from cartoport.clsid import GUIDS
from cartoport.mdb import PAGE_SIZE, MdbReader
from scripts.validation import qgis_launcher

_CATALOG = ((4, "Id", 4), (3, "Type", 2), (10, "Name", 0))
_STYLE = (
    (4, "ID", 4),
    (10, "Name", 0),
    (10, "Category", 0),
    (11, "Object", 0),
    (10, "Tags", 0),
)
_ZERO_GUID = bytes(16)


def _row(fixed, fields, columns, mask=None):
    prefix = pack("<H", columns) + fixed
    mask = ((1 << columns) - 1 if mask is None else mask).to_bytes(
        (columns + 7) // 8, "little"
    )
    if not fields:
        return prefix + mask
    offsets = [len(prefix)]
    for field in fields:
        offsets.append(offsets[-1] + len(field))
    directory = pack("<" + "H" * len(offsets), *reversed(offsets))
    return prefix + b"".join(fields) + directory + pack("<H", len(fields)) + mask


def _data_page(owner, rows):
    page = bytearray(PAGE_SIZE)
    page[:2] = b"\x01\x01"
    page[4:8] = owner
    pack_into("<H", page, 12, len(rows))
    end = PAGE_SIZE
    for index, (flags, data) in enumerate(rows):
        start = end - len(data)
        pack_into("<H", page, 14 + index * 2, start | flags)
        page[start:end] = data
        end = start
    assert end >= 14 + len(rows) * 2
    return page


def _record(name, body, version=1):
    return GUIDS[name] + pack("<H", version) + body


def _color(luminosity):
    return _record("rgb_lab", pack("<3x3d2B", luminosity, 0, 0, 0, 255))


def _inline(data):
    return pack("<III", len(data) | 0x80000000, 0, 0) + data


def _reference(data, flags, page, slot=0):
    return pack("<III", len(data) | flags, (page << 8) | slot, 0)


def _style_row(index, name, blob):
    return _row(pack("<i", index), (name, b"", blob, b"\xff\xfeone; two"), 5)


def _catalog_row(index, name):
    return _row(pack("<ih", index, 1), (name.encode("utf-16-le"),), 3)


class _Database:
    def __init__(self):
        self.pages = [bytearray(PAGE_SIZE) for _ in range(3)]
        self.pages[0][:24] = b"\0\1\0\0Standard Jet DB\0\1\0\0\0"
        self.pages[0][62:66] = b"\xfb\x8a\xbc\x4e"
        self.tables = {"MSysObjects": 2}
        self.data_pages = {}
        self.map_pages = {}
        self.continuations = {}

    def allocate(self, page=None):
        number = len(self.pages)
        self.pages.append(bytearray(PAGE_SIZE) if page is None else page)
        return number

    def table(self, name, columns, rows, *, indirect=False):
        number = self.tables[name] if name in self.tables else self.allocate()
        self.tables[name] = number
        data_page = self.allocate(_data_page(pack("<I", number), rows))
        self.data_pages[name] = data_page
        if indirect:
            bitmap = bytearray(PAGE_SIZE)
            bitmap[:2] = b"\x05\x01"
            bitmap[4 + data_page // 8] = 1 << (data_page % 8)
            usage = b"\x01" + pack("<I", self.allocate(bitmap))
        else:
            usage = pack("<BIB", 0, data_page, 1)
        map_page = self.allocate(_data_page(bytes(4), [(0, usage)]))
        self.map_pages[name] = map_page

        tdef = bytearray(63 + 25 * len(columns))
        tdef[:2] = b"\x02\x01"
        variable_count = sum(size == 0 for _, _, size in columns)
        pack_into("<HHHII", tdef, 41, len(columns), variable_count, len(columns), 0, 0)
        pack_into("<I", tdef, 55, map_page << 8)
        fixed_offset = variable_index = 0
        for index, (kind, column, size) in enumerate(columns):
            offset = 63 + 25 * index
            tdef[offset] = kind
            pack_into("<HH", tdef, offset + 5, index, variable_index)
            tdef[offset + 15] = int(bool(size))
            pack_into("<HH", tdef, offset + 21, fixed_offset, size)
            fixed_offset += size
            variable_index += size == 0
            label = column.encode("utf-16-le")
            tdef.extend(pack("<H", len(label)) + label)
        pack_into("<I", tdef, 8, len(tdef))
        if len(tdef) > PAGE_SIZE:
            continuation = self.allocate()
            pack_into("<I", tdef, 4, continuation)
            tail = tdef[PAGE_SIZE:]
            assert len(tail) <= PAGE_SIZE - 8
            self.pages[continuation][:2] = b"\x02\x01"
            self.pages[continuation][8 : 8 + len(tail)] = tail
            self.continuations[name] = continuation
        self.pages[number][: min(len(tdef), PAGE_SIZE)] = tdef[:PAGE_SIZE]
        return number

    def finish(self):
        catalog = [(0, _catalog_row(page, name)) for name, page in self.tables.items()]
        self.table("MSysObjects", _CATALOG, catalog)
        return self.bytes()

    def bytes(self):
        return b"".join(self.pages)


@pytest.fixture
def synthetic_db():
    database = _Database()
    color = _color(50)
    line = _record("line", color + pack("<dI8x", 1.25, 0))
    fill = _record("fill", _ZERO_GUID + color + pack("<III", 0, 0, 0))
    ramp = _record("algorithmic", pack("<IHI", 0, 0, 0) + _color(0) + _color(100))
    tail = database.allocate(_data_page(b"LVAL", [(0, bytes(4) + ramp[30:])]))
    head = database.allocate(
        _data_page(b"LVAL", [(0, pack("<I", tail << 8) + ramp[:30])])
    )
    external = database.allocate(_data_page(b"LVAL", [(0, fill)]))
    database.table(
        "Fill Symbols",
        _STYLE,
        [
            (
                0,
                _style_row(
                    2,
                    b"\xff\xfeCaf\xe9 \x00\xb2\x03\x00!",
                    _reference(fill, 0x40000000, external),
                ),
            )
        ],
        indirect=True,
    )
    database.table(
        "Line Symbols",
        _STYLE,
        [(0, _style_row(3, "Road".encode("utf-16-le"), _inline(line)))],
    )
    database.table(
        "Colors",
        _STYLE,
        [(0, _style_row(1, b"\xff\xfeGray", _inline(color)))],
    )
    database.table(
        "Color Ramps",
        _STYLE,
        [
            (0, _style_row(4, b"\xff\xfeRamp", _reference(ramp, 0, head))),
            (
                0,
                _style_row(
                    5,
                    b"\xff\xfeMultipart",
                    _inline(_record("multipart", pack("<IHI", 0, 0, 2) + ramp + ramp)),
                ),
            ),
        ],
    )
    database.table("Borders", _STYLE, [])
    database.finish()
    return database, head, tail


def test_synthetic_style_to_xml(synthetic_db, tmp_path):
    database, _, _ = synthetic_db
    path = tmp_path / "library.style"
    path.write_bytes(database.bytes())
    reader = MdbReader(str(path))
    assert reader.table_names() == (
        "MSysObjects",
        "Fill Symbols",
        "Line Symbols",
        "Colors",
        "Color Ramps",
        "Borders",
    )
    (row,) = reader.read_table("fill symbols")
    assert row["Name"] == "Café β!"
    assert row["Category"] == ""
    assert row["Object"].startswith(GUIDS["fill"])
    assert [item.name for item in parse_style(database.bytes()).items] == [
        "Café β!",
        "Road",
        "Gray",
        "Ramp",
        "Multipart",
    ]
    library = parse_style(path, strict=False)
    assert library.name == "library"
    assert library.skipped_items == ("Borders",)
    assert library.warnings == ("Borders: skipped unsupported style table",)
    assert all(item.tags == ("one", "two") for item in library.items)
    xml = ET.fromstring(to_qgis_style_xml(library))
    assert [node.get("type") for node in xml.findall("./symbols/symbol")] == [
        "fill",
        "line",
    ]
    assert [node.get("name") for node in xml.findall("./colorramps/colorramp")] == [
        "Gray",
        "Ramp",
        "Multipart",
    ]


def test_definition_chain_overflow_deleted_and_memo():
    db = _Database()
    # A wide schema puts column names on the continuation page.
    columns = [(4, f"Number{i}", 4) for i in range(140)] + [(12, "Memo", 0)]
    row = _row(bytes(4 * 140), (_inline(b"\xff\xfeMemo"),), len(columns))
    number = db.table("Wide", columns, [])
    target = db.allocate(_data_page(pack("<I", number), [(0x8000, row)]))
    source = db.data_pages["Wide"]
    db.pages[source] = _data_page(
        pack("<I", number), [(0x4000, pack("<I", target << 8)), (0x8000, b"")]
    )
    # Overflow storage can also be in the table's usage map.
    db.pages[db.map_pages["Wide"]][-1] |= 1 << (target - source)
    assert MdbReader(db.finish()).read_table("Wide") == [
        {**dict.fromkeys((column[1] for column in columns[:-1]), 0), "Memo": "Memo"}
    ]
    pack_into("<I", db.pages[db.continuations["Wide"]], 4, number)
    with pytest.raises(LyrFormatError, match="definition chain"):
        MdbReader(db.bytes()).read_table("Wide")


@pytest.mark.parametrize(
    "offset,value,error,match",
    [
        (0, b"\xff", LyrFormatError, "database header"),
        (20, b"\x00", UnsupportedLyrFeatureError, "Only Jet 4"),
        (62, b"\x00", UnsupportedLyrFeatureError, "Encrypted Jet 4"),
    ],
)
def test_invalid_header(synthetic_db, offset, value, error, match):
    database, _, _ = synthetic_db
    database.pages[0][offset : offset + len(value)] = value
    with pytest.raises(error, match=match):
        parse_style(database.bytes())


def test_invalid_page_and_long_value_chain(synthetic_db):
    database, head, tail = synthetic_db
    with pytest.raises(LyrFormatError, match="Truncated Jet 4 database"):
        parse_style(database.bytes()[:-1])
    # The last chunk's next pointer refers back to the first.
    tail_page = database.pages[tail]
    start = int.from_bytes(tail_page[14:16], "little")
    pack_into("<I", tail_page, start, head << 8)
    with pytest.raises(LyrFormatError, match="long-value chain"):
        parse_style(database.bytes())
    source = database.data_pages["Color Ramps"]
    pack_into("<H", database.pages[source], 14, PAGE_SIZE)
    with pytest.raises(LyrFormatError, match="row offset"):
        parse_style(database.bytes())


@pytest.mark.parametrize(
    "blob,error", [(b"bad", LyrFormatError), (b"?" * 18, UnsupportedLyrFeatureError)]
)
def test_lenient_reports_bad_objects(blob, error):
    db = _Database()
    db.table(
        "Colors",
        _STYLE,
        [
            (0, _style_row(1, b"\xff\xfeBad", _inline(blob))),
            (0, _style_row(2, b"\xff\xfeGood", _inline(_color(25)))),
        ],
    )
    data = db.finish()
    with pytest.raises(error, match=r"Colors\[1\] Bad"):
        parse_style(data)
    library = parse_style(data, strict=False)
    assert [item.name for item in library.items] == ["Good"]
    assert library.skipped_items == ("Bad",)
    assert library.warnings[0].startswith("Colors[1] Bad: ")


_DEV = {
    "BCGS_GF2005-01.style": {
        "Colors": 7,
        "Fill Symbols": 7,
        "Line Symbols": 9,
        "Marker Symbols": 1,
        "Text Symbols": 13,
    },
    "GSC_SymbolStandard.style": {
        "Fill Symbols": 554,
        "Line Symbols": 121,
        "Marker Symbols": 100,
        "Text Symbols": 15,
    },
}


def _dev_style(filename):
    samples = Path(
        os.environ.get(
            "CARTOPORT_SAMPLES", Path(__file__).resolve().parents[1] / "samples"
        )
    )
    path = samples / "v02_dev" / "style" / filename
    if not path.is_file():
        pytest.skip("ArcMap development style sample unavailable")
    return path


@pytest.mark.parametrize("filename", _DEV)
def test_dev_style(filename):
    path = _dev_style(filename)
    library = parse_style(path)
    assert Counter(item.class_name for item in library.items) == _DEV[filename]
    assert sum(
        warning.endswith("skipped unsupported style table")
        for warning in library.warnings
    ) == len(library.skipped_items)
    assert "Borders" in library.skipped_items
    assert library == parse_style(path, strict=False)


@pytest.mark.skipif(qgis_launcher() is None, reason="QGIS Python launcher unavailable")
@pytest.mark.parametrize("filename", [None, *_DEV], ids=["synthetic", "BCGS", "GSC"])
def test_qgis_import_style(filename, synthetic_db, tmp_path):
    source = _dev_style(filename) if filename else synthetic_db[0].bytes()
    xml = to_qgis_style_xml(parse_style(source))
    (tmp_path / "styles.xml").write_text(xml, encoding="utf-8")
    script = tmp_path / "check_style.py"
    script.write_text(
        """
import json
from qgis.core import Qgis, QgsApplication, QgsStyle

app = QgsApplication([], False)
app.initQgis()
style = QgsStyle()
assert style.createMemoryDatabase()
assert style.importXml("styles.xml"), style.errorString()
entities = (
    (QgsStyle.SymbolEntity, style.symbolNames()),
    (QgsStyle.ColorrampEntity, style.colorRampNames()),
    (QgsStyle.TextFormatEntity, style.textFormatNames()),
)
if "Ramp" in style.colorRampNames():
    assert style.colorRamp("Ramp").color(0).lightness() == 0
    assert style.colorRamp("Ramp").color(1).lightness() == 255
print(json.dumps({
    "version": Qgis.QGIS_VERSION,
    "entities": [{name: style.tagsOfSymbol(entity, name) for name in names}
                 for entity, names in entities],
}))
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
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    imported = json.loads(result.stdout.splitlines()[-1])
    print(f"QGIS {imported['version']}")
    root = ET.fromstring(xml)
    for actual, path in zip(
        imported["entities"], ("./symbols/*", "./colorramps/*", "./textformats/*")
    ):
        assert {name: set(tags) for name, tags in actual.items()} == {
            node.get("name"): set(node.get("tags").split(",")) - {""}
            for node in root.findall(path)
        }
