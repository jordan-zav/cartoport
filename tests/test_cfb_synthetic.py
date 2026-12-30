"""Independent synthetic compound files and corruption cases."""

import struct

import pytest

from cartoport import LyrFormatError
from cartoport.cfb import END, FAT, FREE, MAGIC, MAX_DIR_DEPTH, CompoundFile


def entry(name, kind, start, size, child=FREE):
    raw = bytearray(128)
    encoded = (name + "\0").encode("utf-16-le")
    raw[: len(encoded)] = encoded
    struct.pack_into("<HBB3I", raw, 64, len(encoded), kind, 1, FREE, FREE, child)
    struct.pack_into("<IQ", raw, 116, start, size)
    return raw


def compound(payload, major=3):
    sector = 512 if major == 3 else 4096
    mini = len(payload) < 4096
    sectors = (
        (len(payload) + 63) // 64 if mini else (len(payload) + sector - 1) // sector
    )
    header = bytearray(sector)
    header[:8] = MAGIC
    struct.pack_into("<5H", header, 24, 62, major, 0xFFFE, 9 if major == 3 else 12, 6)
    struct.pack_into(
        "<9I",
        header,
        40,
        int(major == 4),
        1,
        1,
        0,
        4096,
        2 if mini else END,
        int(mini),
        END,
        0,
    )
    struct.pack_into("<109I", header, 76, 0, *([FREE] * 108))
    if mini:
        stream_sectors = (sectors * 64 + sector - 1) // sector
        fat = [FAT, END, END, *range(4, 3 + stream_sectors), END]
        directory = entry("Root Entry", 5, 3, sectors * 64, 1) + entry(
            "Layer", 2, 0, len(payload)
        )
        minis = [*range(1, sectors), END]
        data = struct.pack(
            f"<{sector // 4}I", *minis, *([FREE] * (sector // 4 - sectors))
        )
        data += payload.ljust(stream_sectors * sector, b"\0")
    else:
        fat = [FAT, END, *range(3, sectors + 2), END]
        directory = entry("Root Entry", 5, END, 0, 1) + entry(
            "Layer", 2, 2, len(payload)
        )
        data = payload.ljust(sectors * sector, b"\0")
    return (
        header
        + struct.pack(f"<{sector // 4}I", *fat, *([FREE] * (sector // 4 - len(fat))))
        + directory.ljust(sector, b"\0")
        + data
    )


@pytest.mark.parametrize("major", [3, 4])
@pytest.mark.parametrize(
    "payload", [bytes(range(80)), b"layer" * 1000], ids=["mini", "regular"]
)
def test_read_stream(major, payload):
    assert CompoundFile(compound(payload, major)).read_stream("lAyEr") == payload


@pytest.mark.parametrize(
    "damage", ["truncate", "fat_cycle", "mini_cycle", "directory_cycle", "out_of_range"]
)
def test_bad_compound_file(damage):
    raw = bytearray(compound(b"payload" * 10))
    if damage == "truncate":
        raw.pop()
    if damage == "fat_cycle":
        struct.pack_into("<I", raw, 512 + 4, 1)
    if damage == "mini_cycle":
        struct.pack_into("<I", raw, 1536, 0)
    if damage == "directory_cycle":
        struct.pack_into("<I", raw, 1024 + 128 + 68, 1)
    if damage == "out_of_range":
        struct.pack_into("<I", raw, 512 + 12, 999)
    with pytest.raises(LyrFormatError):
        CompoundFile(raw).read_stream("Layer")


def test_difat_chain():
    original = compound(b"layer" * 1000)
    raw = bytearray(original)
    difat_sector = len(raw) // 512 - 1
    struct.pack_into("<2I", raw, 68, difat_sector, 1)
    struct.pack_into("<I", raw, 76, FREE)
    struct.pack_into("<I", raw, 512 + 4 * difat_sector, 0xFFFFFFFC)
    raw.extend(struct.pack("<128I", 0, *([FREE] * 126), END))
    assert CompoundFile(raw).read_stream("Layer") == b"layer" * 1000


@pytest.mark.parametrize("role", ["minifat-root", "directory-root", "regular", "mini"])
def test_disjoint_sector_ownership(role):
    payload = b"payload" * (600 if role == "regular" else 10)
    raw = bytearray(compound(payload))
    directory = 1024
    if role in {"minifat-root", "directory-root"}:
        struct.pack_into("<I", raw, directory + 116, 2 if role == "minifat-root" else 1)
    else:
        other = entry("Other", 2, 2 if role == "regular" else 0, len(payload))
        raw[directory + 256 : directory + 384] = other
        struct.pack_into("<I", raw, directory + 128 + 72, 2)
    with pytest.raises(LyrFormatError, match="Overlapping"):
        CompoundFile(raw)


def test_rereading_the_same_stream_is_allowed():
    payload = b"layer" * 1000
    cfb = CompoundFile(compound(payload))
    assert cfb.read_stream("Layer") == cfb.read_stream("layer") == payload


@pytest.mark.parametrize("depth", [MAX_DIR_DEPTH, MAX_DIR_DEPTH + 1])
def test_directory_nesting_is_bounded(depth):
    sector = 4096
    raw = bytearray(compound(b"x" * sector, major=4)[: 2 * sector])
    entries = entry("Root Entry", 5, END, 0, 1)
    for index in range(1, depth):
        entries += entry("Folder", 1, END, 0, index + 1)
    entries += entry("Layer", 2, END, 0)
    count = (len(entries) + sector - 1) // sector
    struct.pack_into("<I", raw, 40, count)
    struct.pack_into(f"<{count}I", raw, sector + 4, *range(2, count + 1), END)
    raw.extend(entries.ljust(count * sector, b"\0"))
    if depth == MAX_DIR_DEPTH:
        assert (
            CompoundFile(raw).read_stream(
                "/".join(["Folder"] * (depth - 1) + ["Layer"])
            )
            == b""
        )
    else:
        with pytest.raises(LyrFormatError, match="Directory depth"):
            CompoundFile(raw)
