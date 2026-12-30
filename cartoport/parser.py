"""Unified, signature-based layer file reader."""

import json
import re
from pathlib import Path

from .cfb import MAGIC, CompoundFile
from .exceptions import LyrFormatError
from .geostyler_parser import is_geostyler, parse_geostyler
from .lyr_parser import parse_layer_stream
from .lyrx_parser import parse_lyrx
from .models import LayerDocument
from .mxd_parser import _parse_mxd
from .pro_container import parse_aprx, parse_mapx
from .sld_parser import parse_sld

SLD_SIGNATURE = re.compile(
    rb"^(?:<\?xml[^?]*\?>\s*|<!--.*?-->\s*)*"
    rb"<(?:[A-Za-z_][\w.-]*:)?StyledLayerDescriptor(?=[\s/>])",
    re.DOTALL,
)


def read_layer(path: str | Path, *, strict: bool = True) -> LayerDocument:
    """Read a layer document without following its data-source references."""
    path = Path(path)
    if path.suffix.lower() == ".aprx":
        return parse_aprx(path, strict=strict)
    if path.suffix.lower() == ".mapx":
        return parse_mapx(path, strict=strict)
    data = path.read_bytes()
    if data.startswith(MAGIC) or (data and MAGIC.startswith(data)):
        compound = CompoundFile(data)
        if ("maps",) in compound.streams and ("layer",) not in compound.streams:
            return _parse_mxd(compound, strict=strict)
        return parse_layer_stream(compound.read_stream("Layer"))
    stripped = data.removeprefix(b"\xef\xbb\xbf").lstrip()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        # The XML parser validates the BOM, declaration and root element.
        return parse_sld(data, strict=strict)
    if SLD_SIGNATURE.match(stripped):
        return parse_sld(data, strict=strict)
    if stripped.startswith((b"{", b"[")):
        try:
            root = json.loads(data.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            root = None
        if isinstance(root, dict) and root.get("type") in ("CIMMapDocument", "CIMMap"):
            return parse_mapx(data, strict=strict)
        is_cim = isinstance(root, dict) and (
            root.get("type") == "CIMLayerDocument" or "layerDefinitions" in root
        )
        if not is_cim and is_geostyler(root):
            return parse_geostyler(data, strict=strict)
        return parse_lyrx(data, strict=strict)
    raise LyrFormatError(
        "Expected OLE2 signature, CIM JSON, GeoStyler JSON, or SLD XML",
        stream_name="file",
        offset=0,
        feature="signature",
    )
