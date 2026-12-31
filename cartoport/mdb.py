"""Read local, unencrypted Microsoft Jet 4 tables with the standard library."""

from dataclasses import dataclass
from pathlib import Path
from struct import unpack
from uuid import UUID

from .exceptions import LyrFormatError, UnsupportedLyrFeatureError

PAGE_SIZE = 4096
_SIGNATURE = b"\x00\x01\x00\x00Standard Jet DB\x00"
# On-disk encoding field for an unencrypted Jet 4 database.
_UNENCRYPTED = b"\xfb\x8a\xbc\x4e"
_MAX_CHAIN = 65536
_DELETED = 0x8000
_OVERFLOW = 0x4000


def _bad(message, page=None):
    return LyrFormatError(
        message, stream_name="MDB", offset=None if page is None else page * PAGE_SIZE
    )


def _slice(data, offset, size):
    if offset < 0 or size < 0 or offset + size > len(data):
        raise _bad("Truncated Jet 4 structure")
    return data[offset : offset + size]


def _uint(data, offset, size=2):
    return int.from_bytes(_slice(data, offset, size), "little")


def _text(data):
    if data.startswith(b"\xff\xfe"):
        # Zero switches between single-byte characters and UTF-16 code units.
        raw = bytearray()
        index = 2
        compressed = True
        while index < len(data):
            if data[index] == 0:
                compressed = not compressed
                index += 1
            elif compressed:
                raw.extend((data[index], 0))
                index += 1
            else:
                raw.extend(_slice(data, index, 2))
                index += 2
        data = raw
    try:
        return data.decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise _bad("Malformed Jet 4 UTF-16 text") from exc


@dataclass(frozen=True)
class _Column:
    name: str
    kind: int
    number: int
    variable_index: int
    fixed: bool
    offset: int
    size: int


class MdbReader:
    """Open a Jet 4 path or byte string and read local tables by catalog name."""

    def __init__(self, source: Path | str | bytes):
        self._data = source if isinstance(source, bytes) else Path(source).read_bytes()
        if len(self._data) < 24 or not self._data.startswith(_SIGNATURE):
            raise _bad("Missing Microsoft Jet database header")
        if _uint(self._data, 20, 4) != 1:
            raise UnsupportedLyrFeatureError(
                "Only Jet 4 databases are supported", stream_name="MDB"
            )
        if len(self._data) % PAGE_SIZE or len(self._data) < 3 * PAGE_SIZE:
            raise _bad("Truncated Jet 4 database pages")
        if self._data[62:66] != _UNENCRYPTED:
            raise UnsupportedLyrFeatureError(
                "Encrypted Jet 4 databases are unsupported", stream_name="MDB"
            )
        self._catalog = {"msysobjects": ("MSysObjects", 2)}
        found_catalog = False
        for row in self._read_rows(2, {"Id", "Name", "Type"}):
            if row["Type"] != 1:
                continue
            name, page = row["Name"], row["Id"]
            if not isinstance(name, str) or not name or not isinstance(page, int):
                raise _bad("Invalid MSysObjects table entry", 2)
            self._page(page, b"\x02\x01")
            entry = (name, page)
            if self._catalog.get(name.casefold(), entry) != entry:
                raise _bad("Duplicate MSysObjects table name", 2)
            self._catalog[name.casefold()] = entry
            found_catalog |= entry == ("MSysObjects", 2)
        if not found_catalog:
            raise _bad("Missing MSysObjects catalog entry", 2)

    def table_names(self) -> tuple[str, ...]:
        """Return the names of local tables in catalog order."""
        return tuple(name for name, _ in self._catalog.values())

    def read_table(self, name: str) -> list[dict]:
        """Return live rows as dictionaries keyed by column name."""
        _, page = self._catalog[name.casefold()]
        return list(self._read_rows(page))

    def _page(self, number, kind):
        if not 0 < number < len(self._data) // PAGE_SIZE:
            raise _bad(f"Jet 4 page {number} is outside the database")
        start = number * PAGE_SIZE
        page = self._data[start : start + PAGE_SIZE]
        if page[: len(kind)] != kind:
            raise _bad("Unexpected Jet 4 page type", number)
        return page

    def _definition(self, number):
        first = self._page(number, b"\x02\x01")
        size = _uint(first, 8, 4)
        if not 63 <= size <= len(self._data):
            raise _bad("Invalid table definition length", number)
        data = bytearray(first[:size])
        seen = {number}
        next_page = _uint(first, 4, 4)
        while next_page:
            if next_page in seen or len(seen) >= _MAX_CHAIN or len(data) >= size:
                raise _bad("Invalid table definition chain", next_page)
            seen.add(next_page)
            page = self._page(next_page, b"\x02\x01")
            data.extend(page[8 : 8 + size - len(data)])
            next_page = _uint(page, 4, 4)
        if len(data) != size:
            raise _bad("Truncated table definition chain", number)
        count = _uint(data, 45)
        max_columns, max_variable = _uint(data, 41), _uint(data, 43)
        if not 0 < count <= max_columns or max_variable > max_columns:
            raise _bad("Invalid table column counts", number)
        start = 63 + 12 * _uint(data, 51, 4)
        offset = start + 25 * count
        columns = []
        names = set()
        numbers = set()
        variables = set()
        for i in range(count):
            entry = _slice(data, start + 25 * i, 25)
            size = _uint(data, offset)
            name = _text(_slice(data, offset + 2, size))
            offset += 2 + size
            column = _Column(
                name,
                entry[0],
                _uint(entry, 5),
                _uint(entry, 7),
                bool(entry[15] & 1),
                _uint(entry, 21),
                _uint(entry, 23),
            )
            if (
                not name
                or name.casefold() in names
                or column.number >= max_columns
                or column.number in numbers
            ):
                raise _bad("Invalid table column name or number", number)
            if not column.fixed:
                if (
                    column.variable_index >= max_variable
                    or column.variable_index in variables
                ):
                    raise _bad("Invalid variable column index", number)
                variables.add(column.variable_index)
            names.add(name.casefold())
            numbers.add(column.number)
            columns.append(column)
        return _uint(data, 55, 4), max_columns, max_variable, columns

    def _slots(self, number):
        page = self._page(number, b"\x01\x01")
        count = _uint(page, 12)
        floor = 14 + 2 * count
        if floor > PAGE_SIZE:
            raise _bad("Invalid data page row count", number)
        end = PAGE_SIZE
        rows = []
        for slot in range(count):
            entry = _uint(page, 14 + 2 * slot)
            start = entry & 0x0FFF
            flags = entry & 0xF000
            if start == 0 and flags & _DELETED:
                rows.append((flags, b""))
                continue
            if not floor <= start <= end or flags & 0x3000:
                raise _bad("Invalid data page row offset", number)
            rows.append((flags, page[start:end]))
            end = start
        return page[4:8], rows

    def _pointed_row(self, pointer):
        number, slot = pointer >> 8, pointer & 255
        owner, rows = self._slots(number)
        if slot >= len(rows) or not rows[slot][1]:
            raise _bad("Invalid page/row pointer", number)
        flags, data = rows[slot]
        return owner, flags, data

    def _used_pages(self, pointer):
        _, flags, data = self._pointed_row(pointer)
        if flags:
            raise _bad("Invalid usage map row", pointer >> 8)
        if data[0] == 0:
            maps = [(_uint(data, 1, 4), data[5:])]
        elif data[0] == 1:
            if (len(data) - 1) % 4:
                raise _bad("Invalid indirect usage map")
            maps = []
            seen = set()
            for offset in range(1, len(data), 4):
                number = _uint(data, offset, 4)
                if number:
                    if number in seen:
                        raise _bad("Repeated usage bitmap page", number)
                    seen.add(number)
                    base = ((offset - 1) // 4) * (PAGE_SIZE - 4) * 8
                    maps.append((base, self._page(number, b"\x05\x01")[4:]))
        else:
            raise _bad("Unknown usage map kind")
        for base, bitmap in maps:
            for index, byte in enumerate(bitmap):
                while byte:
                    bit = (byte & -byte).bit_length() - 1
                    yield base + 8 * index + bit
                    byte &= byte - 1

    def _read_rows(self, number, selected=None):
        map_pointer, max_columns, max_variable, columns = self._definition(number)
        if selected is not None:
            columns = [column for column in columns if column.name in selected]
            if {column.name for column in columns} != selected:
                raise _bad("Missing MSysObjects catalog columns", number)
        owner = number.to_bytes(4, "little")
        for page in self._used_pages(map_pointer):
            page_owner, rows = self._slots(page)
            if page_owner != owner:
                raise _bad("Data page belongs to a different table", page)
            for flags, data in rows:
                if flags & _DELETED:
                    continue
                if flags & _OVERFLOW:
                    data = self._overflow(data, owner)
                yield self._decode_row(data, max_columns, max_variable, columns)

    def _overflow(self, data, table):
        seen = set()
        while True:
            if len(data) != 4:
                raise _bad("Invalid overflow row pointer")
            pointer = _uint(data, 0, 4)
            if pointer in seen or len(seen) >= 64:
                raise _bad("Invalid overflow row chain", pointer >> 8)
            seen.add(pointer)
            owner, flags, data = self._pointed_row(pointer)
            if owner != table:
                raise _bad("Overflow row belongs to a different table", pointer >> 8)
            if not flags & _OVERFLOW:
                if not flags & _DELETED:
                    raise _bad("Unmarked overflow row target", pointer >> 8)
                return data

    def _decode_row(self, row, max_columns, max_variable, columns):
        count = _uint(row, 0)
        if count > max_columns:
            raise _bad("Invalid row column count")
        mask_start = len(row) - (count + 7) // 8
        offsets = []
        boundary = mask_start
        if max_variable:
            variable_count = _uint(row, mask_start - 2)
            boundary -= 4 + 2 * variable_count
            if variable_count > max_variable or boundary < 2:
                raise _bad("Invalid row variable column count")
            offsets = [
                _uint(row, mask_start - 4 - 2 * i) for i in range(variable_count + 1)
            ]
            if (
                offsets != sorted(offsets)
                or not 2 <= offsets[0] <= offsets[-1] <= boundary
            ):
                raise _bad("Invalid variable column boundaries")
            boundary = offsets[0]
        if boundary < 2:
            raise _bad("Invalid row null bitmap")
        result = {}
        for column in columns:
            present = column.number < count
            exists = present and bool(
                row[mask_start + column.number // 8] & (1 << (column.number % 8))
            )
            raw = None
            if column.kind == 1:
                result[column.name] = exists if present else None
                continue
            if exists and column.fixed:
                if column.offset + 2 + column.size > boundary:
                    raise _bad("Fixed column exceeds row bounds")
                raw = _slice(row, column.offset + 2, column.size)
            elif exists:
                index = column.variable_index
                if index + 1 >= len(offsets):
                    raise _bad("Missing variable column in row")
                raw = row[offsets[index] : offsets[index + 1]]
            result[column.name] = None if raw is None else self._value(column.kind, raw)
        return result

    def _value(self, kind, raw):
        if kind == 10:
            return _text(raw)
        if kind in (11, 12):
            value = self._long_value(raw)
            return _text(value) if kind == 12 else value
        if kind == 9:
            return raw
        if kind == 15:
            if len(raw) != 16:
                raise _bad("Invalid GUID value size")
            return UUID(bytes_le=raw)
        scalar = {2: "B", 3: "h", 4: "i", 5: "q", 6: "f", 7: "d", 8: "d"}.get(kind)
        if scalar is None:
            raise UnsupportedLyrFeatureError(
                f"Unsupported Jet 4 column type {kind}", stream_name="MDB"
            )
        widths = {"B": 1, "h": 2, "i": 4, "q": 8, "f": 4, "d": 8}
        if len(raw) != widths[scalar]:
            raise _bad("Invalid fixed-width value size")
        return unpack("<" + scalar, raw)[0]

    def _long_value(self, raw):
        header = _uint(raw, 0, 4)
        flags, length = header >> 30, header & 0x3FFFFFFF
        pointer = _uint(raw, 4, 4)
        _slice(raw, 8, 4)
        if flags == 2 and len(raw) == 12 + length:
            return raw[12:]
        if (
            flags not in (0, 1)
            or len(raw) != 12
            or length > len(self._data)
            or bool(pointer) != bool(length)
        ):
            raise _bad("Invalid long-value header")
        parts = bytearray()
        seen = set()
        while pointer:
            if pointer in seen or len(seen) >= _MAX_CHAIN:
                raise _bad("Invalid long-value chain", pointer >> 8)
            seen.add(pointer)
            owner, row_flags, data = self._pointed_row(pointer)
            if owner != b"LVAL" or row_flags:
                raise _bad("Invalid long-value page or row", pointer >> 8)
            if flags:
                pointer = 0
            else:
                pointer, data = _uint(data, 0, 4), data[4:]
            if not data or len(parts) + len(data) > length:
                raise _bad("Invalid long-value chunk length")
            parts.extend(data)
        if len(parts) != length:
            raise _bad("Truncated long-value chain")
        return bytes(parts)
