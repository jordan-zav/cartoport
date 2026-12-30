"""Unified, signature-based layer file reader."""

import json
import re
from pathlib import Path

from .cfb import MAGIC
from .exceptions import LyrFormatError
from .geostyler_parser import is_geostyler, parse_geostyler
from .lyr_parser import parse_lyr
from .lyrx_parser import parse_lyrx
from .models import LayerDocument
from .sld_parser import parse_sld

SLD_SIGNATURE = re.compile(
    rb"^(?:<\?xml[^?]*\?>\s*|<!--.*?-->\s*)*"
    rb"<(?:[A-Za-z_][\w.-]*:)?StyledLayerDescriptor(?=[\s/>])",
    re.DOTALL,
)


def read_layer(path: str | Path, *, strict: bool = True) -> LayerDocument:
    """Read a layer document without following its data-source references."""
    data = Path(path).read_bytes()
    if data.startswith(MAGIC) or (data and MAGIC.startswith(data)):
        return parse_lyr(data)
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
