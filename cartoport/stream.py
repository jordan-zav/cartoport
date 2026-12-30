"""Offset-aware primitives and object references for the Layer stream."""

import math
import struct
from contextlib import contextmanager
from uuid import UUID

from .exceptions import LyrFormatError, UnsupportedLyrFeatureError


class BinaryStreamReader:
    def __init__(self, data: bytes, stream_name: str = "Layer"):
        self.data = data
        self.end = len(data)
        self.stream_name = stream_name
        self.offset = 0
        self.context = (None, None, None)
        self.objects = {}
        self.next_id = 0

    @property
    def remaining(self):
        return self.end - self.offset

    def error(self, message, *, offset=None, unsupported=False):
        clsid, version, feature = self.context
        error_type = UnsupportedLyrFeatureError if unsupported else LyrFormatError
        return error_type(
            message,
            stream_name=self.stream_name,
            offset=self.offset if offset is None else offset,
            clsid=clsid,
            version=version,
            feature=feature,
        )

    @contextmanager
    def object_context(self, clsid, version, feature):
        old = self.context
        self.context = clsid, version, feature
        try:
            yield
        finally:
            self.context = old

    def read(self, size):
        if not 0 <= size <= self.remaining:
            raise self.error(f"Truncated stream while reading {size} bytes")
        start = self.offset
        self.offset += size
        return self.data[start : self.offset]

    def peek(self, size):
        return self.data[self.offset : min(self.offset + size, self.end)]

    def skip(self, size):
        self.read(size)

    def unpack(self, fmt):
        fmt = "<" + fmt
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))

    def u8(self):
        return self.unpack("B")[0]

    def u16(self):
        return self.unpack("H")[0]

    def u32(self):
        return self.unpack("I")[0]

    def i32(self):
        return self.unpack("i")[0]

    def f64(self):
        value = self.unpack("d")[0]
        if not math.isfinite(value):
            raise self.error("Non-finite number", offset=self.offset - 8)
        return value

    def guid(self):
        return str(UUID(bytes_le=self.read(16))).upper()

    def text(self):
        start = self.offset
        size = self.u32()
        if size in (0, 0xFFFFFFFF):
            return ""
        raw = self.read(size)
        if size % 2 or raw[-2:] != b"\0\0":
            raise self.error("Malformed UTF-16LE string", offset=start)
        try:
            return raw[:-2].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise self.error("Invalid UTF-16LE string", offset=start) from exc

    def wkt(self):
        size = self.u32()
        start = self.offset
        try:
            return self.read(size).decode("ascii").rstrip("\0")
        except UnicodeDecodeError as exc:
            raise self.error("Invalid ASCII WKT", offset=start) from exc

    def count(self, minimum_item_size):
        count = self.u32()
        if count > self.remaining // minimum_item_size:
            raise self.error("Array exceeds remaining stream", offset=self.offset - 4)
        return count

    @contextmanager
    def independent_objects(self):
        previous = self.objects, self.next_id
        self.objects, self.next_id = {}, 0
        try:
            yield
        finally:
            self.objects, self.next_id = previous

    def reference(self, clsid, obj_id):
        if obj_id in self.objects:
            original, value = self.objects[obj_id]
            if clsid != original:
                raise self.error("Object reference CLSID does not match its original")
            return True, value
        if obj_id != self.next_id:
            raise self.error(f"Expected object ID {self.next_id}, found {obj_id}")
        self.next_id += 1
        return False, None
