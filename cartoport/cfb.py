"""Read-only MS-CFB sector and stream reader."""

import struct
from dataclasses import dataclass

from .exceptions import LyrFormatError

MAGIC = bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")
FREE, END, FAT, DIFAT = range(0xFFFFFFFF, 0xFFFFFFFB, -1)
MAX_DIR_DEPTH = 64


@dataclass(frozen=True)
class DirectoryEntry:
    name: str
    kind: int
    left: int
    right: int
    child: int
    start: int
    size: int


class CompoundFile:
    def __init__(self, data: bytes):
        self.data = data
        if len(data) < 512 or data[:8] != MAGIC:
            self._error("Missing or truncated compound file header", 0)
        _, major, order, shift, mini_shift = struct.unpack_from("<5H", data, 24)
        if (
            (major, shift) not in {(3, 9), (4, 12)}
            or order != 0xFFFE
            or mini_shift != 6
        ):
            self._error("Invalid version, byte order or sector size", 26)
        self.sector_size = 1 << shift
        if len(data) < self.sector_size or len(data) % self.sector_size:
            self._error("Truncated sector", len(data))
        self.sector_count = len(data) // self.sector_size - 1
        dirs, fat_count, directory, _, cutoff, mini, mini_count, difat, difat_count = (
            struct.unpack_from("<9I", data, 40)
        )
        if cutoff != 4096 or (major == 3 and dirs) or not fat_count:
            self._error("Invalid directory, FAT or mini stream header", 40)
        fat_ids = list(struct.unpack_from("<109I", data, 76))
        difat_ids = set()
        for _ in range(difat_count):
            if difat in difat_ids:
                self._error("DIFAT cycle", 68)
            difat_ids.add(difat)
            *entries, difat = self._words(self._sector(difat))
            fat_ids.extend(entries)
        if difat != END:
            self._error("DIFAT chain length mismatch", 68)
        fat_ids = [sid for sid in fat_ids if sid != FREE]
        if len(fat_ids) != fat_count or len(set(fat_ids)) != fat_count:
            self._error("Invalid FAT sector list", 44)
        self.fat = self._words(b"".join(self._sector(sid) for sid in fat_ids))
        if len(self.fat) < self.sector_count:
            self._error("FAT does not cover all sectors", 44)
        for sid, marker in [(sid, FAT) for sid in fat_ids] + [
            (sid, DIFAT) for sid in difat_ids
        ]:
            if self.fat[sid] != marker:
                self._error("Incorrect sector allocation marker", self._offset(sid))
        if difat_ids.intersection(fat_ids):
            self._error("FAT overlaps DIFAT")
        self._claimed = difat_ids.union(fat_ids)
        raw = self._regular(directory, count=dirs if major == 4 else None)
        self.entries = [self._entry(raw, i, major) for i in range(0, len(raw), 128)]
        if not self.entries or self.entries[0].kind != 5:
            self._error("Missing root directory entry")
        root = self.entries[0]
        self.mini_fat = self._words(self._regular(mini, count=mini_count))
        self.mini_stream = self._regular(root.start, size=root.size)
        self.streams = self._directory(root.child)
        self._stream_sectors = {}
        mini_claimed = set()
        for path, entry in self.streams.items():
            name = "/".join(path)
            if not entry.size:
                if entry.start != END:
                    self._error("Empty stream has allocated sectors", stream=name)
                sectors = ()
            elif entry.size >= 4096:
                count = (entry.size + self.sector_size - 1) // self.sector_size
                sectors = tuple(self._regular_sectors(entry.start, count, name))
            else:
                count = (entry.size + 63) // 64
                sectors = tuple(
                    self._chain(
                        entry.start,
                        self.mini_fat,
                        len(self.mini_stream) // 64,
                        count,
                        name,
                        mini_claimed,
                    )
                )
            self._stream_sectors[path] = sectors

    @staticmethod
    def _error(message, offset=None, stream="MS-CFB"):
        raise LyrFormatError(
            message, stream_name=stream, offset=offset, feature="MS-CFB"
        )

    @staticmethod
    def _words(data):
        return struct.unpack(f"<{len(data) // 4}I", data)

    def _offset(self, sid):
        return (sid + 1) * self.sector_size

    def _sector(self, sid):
        if sid >= self.sector_count:
            self._error(f"Sector index out of range: {sid}")
        start = self._offset(sid)
        return self.data[start : start + self.sector_size]

    def _chain(self, start, table, limit, count, name, claimed):
        seen = set()
        sid = start
        while sid != END:
            if sid >= min(limit, len(table)) or sid in seen:
                self._error(f"Invalid or cyclic sector chain at {sid}", len(seen), name)
            if count is not None and len(seen) == count:
                self._error("Sector chain exceeds declared length", len(seen), name)
            if sid in claimed:
                self._error(f"Overlapping sector chain at {sid}", len(seen), name)
            seen.add(sid)
            claimed.add(sid)
            yield sid
            sid = table[sid]
        if count is not None and len(seen) != count:
            self._error("Truncated sector chain", len(seen), name)

    def _regular_sectors(self, start, count, name):
        return self._chain(
            start, self.fat, self.sector_count, count, name, self._claimed
        )

    def _regular(self, start, *, count=None, size=None, name="MS-CFB"):
        if size is not None:
            count = (size + self.sector_size - 1) // self.sector_size
        sectors = self._regular_sectors(start, count, name)
        return b"".join(map(self._sector, sectors))[:size]

    def _entry(self, raw, offset, major):
        length, kind = struct.unpack_from("<HB", raw, offset + 64)
        if kind == 0:
            return DirectoryEntry("", 0, FREE, FREE, FREE, END, 0)
        if kind not in {1, 2, 5} or not 2 <= length <= 64 or length % 2:
            self._error("Invalid directory entry", offset)
        name = raw[offset : offset + length]
        if name[-2:] != b"\0\0":
            self._error("Unterminated directory name", offset)
        try:
            decoded = name[:-2].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise LyrFormatError(
                "Invalid directory name",
                stream_name="MS-CFB",
                offset=offset,
                feature="directory",
            ) from exc
        if not decoded or "\0" in decoded:
            self._error("Invalid directory name", offset)
        left, right, child = struct.unpack_from("<3I", raw, offset + 68)
        start, size = struct.unpack_from("<IQ", raw, offset + 116)
        return DirectoryEntry(
            decoded,
            kind,
            left,
            right,
            child,
            start,
            size & 0xFFFFFFFF if major == 3 else size,
        )

    def _directory(self, child):
        streams = {}
        seen = {0}
        names = set()
        pending = [(child, ())]
        while pending:
            index, parent = pending.pop()
            if index == FREE:
                continue
            if index in seen or index >= len(self.entries):
                self._error("Invalid or cyclic directory tree", index * 128)
            if len(parent) >= MAX_DIR_DEPTH:
                self._error("Directory depth exceeds limit", index * 128)
            seen.add(index)
            entry = self.entries[index]
            path = (*parent, entry.name.casefold())
            if path in names or entry.kind not in {1, 2}:
                self._error("Invalid or duplicate directory entry", index * 128)
            names.add(path)
            pending.extend(((entry.left, parent), (entry.right, parent)))
            if entry.kind == 1:
                pending.append((entry.child, path))
            elif entry.child == FREE:
                streams[path] = entry
            else:
                self._error("Stream has directory children", index * 128)
        return streams

    def read_stream(self, name):
        path = tuple(part.casefold() for part in name.split("/"))
        if path not in self.streams:
            self._error("Stream not found", stream=name)
        entry = self.streams[path]
        sectors = self._stream_sectors[path]
        if entry.size >= 4096:
            return b"".join(map(self._sector, sectors))[: entry.size]
        return b"".join(self.mini_stream[i * 64 : (i + 1) * 64] for i in sectors)[
            : entry.size
        ]
