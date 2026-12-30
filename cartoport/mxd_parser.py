"""Read the observed ArcMap map-document layer stream through the LYR reader."""

from pathlib import Path
from uuid import UUID

from . import models as m
from .cfb import CompoundFile
from .lyr_parser import MAX_DEPTH, MAX_LAYERS, LayerStream, _check_hierarchy

MAP_CLSID = "E6BDAA76-4D35-11D0-98BE-00805F7CED21"
MAP_GUID = UUID(MAP_CLSID).bytes_le
GRAPHICS_CLSID = "9646BB83-9512-11D2-A2F6-080009B6F22B"
MAP_VERSION = 51

# v51 graphics and display metadata follow the layer array. The terminal
# fields precede the next map object, or a map back-reference in an inset.
MAP_END = b"\0" * 4 + b"\x01\0\0\0"
INSET_DISPLAY = bytes.fromhex("0000010000000000f87f")
EMPTY_DISPLAY_HEADER = bytes(52) + b"\x01" + bytes(19) + b"\xff\xff"
EMPTY_DISPLAY_FLAGS = b"\xff" * 4 + b"\x02" + bytes(5) + b"\xff\xff"
MIN_MAP_HEADER = 32


class MapsStream(LayerStream):
    def __init__(self, data, *, strict):
        super().__init__(data, stream_name="Maps", strict=strict)
        self.map_ids = set()

    def map_record(self, depth=0):
        start = self.offset
        clsid, obj_id, version = self.guid(), self.u32(), self.u16()
        with self.object_context(clsid, version, "map"):
            if clsid != MAP_CLSID or version != MAP_VERSION:
                raise self.error(
                    "Unsupported Map object", offset=start, unsupported=True
                )
            if obj_id < self.next_id:
                raise self.error(
                    "Map definition is out of object ID order", offset=start
                )
            if depth >= MAX_DEPTH:
                raise self.error("Map nesting exceeds supported depth")
            self.map_ids.add(obj_id)
            self.next_id = obj_id + 1
            name = self.text()
            if self.unpack("HI") != (2, 0):
                raise self.error(
                    "Unsupported Map spatial-reference header", unsupported=True
                )
            crs = self.record("coordinate_system")
            layers = []
            for _ in range(self.count(30)):
                tag, size, reserved = self.unpack("HII")
                if tag != 2 or reserved != 0:
                    raise self.error("Unsupported Map layer envelope", unsupported=True)
                layer = self.framed_layer(size)
                if layer is not None:
                    layers.append(layer)
            inset = self.map_footer(obj_id, depth)
            if inset is not None:
                layers.append(inset)
            return m.GroupLayer(name, spatial_reference=crs, layers=tuple(layers))

    def map_footer(self, map_id, depth):
        start = self.offset
        if self.u32() != 0xFFFFFFFF or self.guid() != GRAPHICS_CLSID:
            raise self.error(
                "Unsupported Map graphics footer", offset=start, unsupported=True
            )
        graphics_id, version, tag = self.unpack("IHI")
        if graphics_id < self.next_id or (version, tag) != (6, 1):
            raise self.error(
                "Unsupported Map graphics header", offset=start, unsupported=True
            )
        self.next_id = graphics_id + 1
        # Graphics objects do not have sizes. Identify the observed transition
        # from graphics to the next numbered Map, checking the boundary marker
        # or recognizing the inset's display block after the current Map ref.
        saw_map_surround = False
        while (at := self.data.find(MAP_GUID, self.offset, self.end)) != -1:
            self.graphics_coordinate_systems(at)
            ref_id = int.from_bytes(self.data[at + 16 : at + 20], "little")
            if ref_id == map_id:
                saw_map_surround = True
                self.offset = at
                self.map_reference()
                if self.read(len(INSET_DISPLAY)) != INSET_DISPLAY:
                    raise self.error(
                        "Unsupported inset display block", unsupported=True
                    )
                continue
            break
        if at == -1:
            self.finish_graphics(self.end)
            return None
        self.graphics_coordinate_systems(at)
        if self.data[at - len(MAP_END) : at] == MAP_END:
            self.finish_graphics(at)
            if ref_id in self.map_ids:
                if depth == 0:
                    raise self.error(
                        "Unexpected Map reference after root Map", unsupported=True
                    )
                self.map_reference()
                self.empty_display()
                if self.remaining and self.peek(16) != MAP_GUID:
                    raise self.error("Unexpected data after inset Map reference")
            return None
        if saw_map_surround:
            self.skip(at - self.offset)
            if int.from_bytes(self.peek(20)[16:], "little") in self.map_ids:
                self.map_reference()
            return self.map_record(depth + 1)
        raise self.error("Unsupported Map graphics terminator", unsupported=True)

    def graphics_coordinate_systems(self, end):
        # Numbered coordinate systems can be defined in the graphics block
        # and referenced by the layers in a later map.
        offset, outer_end = self.offset, self.end
        self.end = end
        try:
            while (at := self.metadata_object("coordinate_system")) >= 0:
                self.offset = at
                identifier = int.from_bytes(self.peek(20)[16:], "little")
                header = self.peek(30)
                if (
                    identifier >= self.next_id
                    and header[20:22] == b"\x06\0"
                    and header[26:30] == b"PROJ"
                ):
                    self.resume_objects(at)
                    self.record("coordinate_system")
                else:
                    self.skip(16)
        finally:
            self.offset, self.end = offset, outer_end

    def finish_graphics(self, end):
        if self.data[end - len(MAP_END) : end] != MAP_END or end - self.offset < 8:
            raise self.error("Unsupported Map graphics terminator", unsupported=True)
        self.offset = end

    def map_reference(self):
        start = self.offset
        if self.read(16) != MAP_GUID or self.u32() not in self.map_ids:
            raise self.error("Invalid Map reference", offset=start)

    def empty_display(self):
        # A Map reference after an inset carries the default display block.
        if self.read(len(EMPTY_DISPLAY_HEADER)) != EMPTY_DISPLAY_HEADER:
            raise self.error(
                "Unsupported Map reference display header", unsupported=True
            )
        if self.count(8) != 10:
            raise self.error("Unsupported display scale count", unsupported=True)
        scales = tuple(self.f64() for _ in range(10))
        if scales[0] <= 0 or tuple(sorted(scales)) != scales:
            raise self.error("Unsupported display scale list", unsupported=True)
        if (
            self.read(88) != bytes(88)
            or self.read(len(EMPTY_DISPLAY_FLAGS)) != EMPTY_DISPLAY_FLAGS
        ):
            raise self.error(
                "Unsupported Map reference display settings", unsupported=True
            )
        if self.u32() != 10 or self.read(26) != bytes(26) or self.u32() != 2:
            raise self.error(
                "Unsupported Map reference display settings", unsupported=True
            )
        if (
            self.read(18) != bytes(18)
            or self.u16() not in (0, 0xFFFF)
            or self.read(24) != bytes(24)
        ):
            raise self.error("Unsupported Map reference display tail", unsupported=True)


def _parse_mxd(compound: CompoundFile, *, strict: bool) -> m.LayerDocument:
    reader = MapsStream(compound.read_stream("Maps"), strict=strict)
    count = reader.count(MIN_MAP_HEADER)
    if count > MAX_LAYERS:
        raise reader.error("Map count exceeds supported limit")
    try:
        layers = tuple(reader.map_record() for _ in range(count))
        if reader.remaining:
            raise reader.error("Unrecognized Maps stream tail", unsupported=True)
        _check_hierarchy(reader, layers)
    except RecursionError as exc:
        raise reader.error("Map object nesting exceeds supported depth") from exc
    return m.LayerDocument(
        layers, "mxd", MAP_VERSION if count else None, warnings=tuple(reader.warnings)
    )


def parse_mxd(source: Path | str | bytes, *, strict: bool = True) -> m.LayerDocument:
    """Read ArcMap MXD or MXT layers without opening their data sources.

    Map frames become group layers. In lenient mode invalid or unsupported
    layer payloads are skipped at their record boundaries and reported in
    the document warnings.
    """
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    return _parse_mxd(CompoundFile(data), strict=strict)
