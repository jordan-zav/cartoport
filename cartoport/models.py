"""Typed, renderer-independent layer model."""

from __future__ import annotations

import colorsys
from dataclasses import dataclass, field
from typing import Any, ClassVar

Scalar = str | int | float | bool | None


@dataclass(frozen=True)
class Color:
    model: str
    values: tuple[float, ...]
    alpha: float = 1.0

    @property
    def rgba(self) -> tuple[int, int, int, int]:
        if self.model == "RGB":
            rgb = self.values
        elif self.model == "CMYK":
            c, m, y, k = self.values
            rgb = tuple(
                255 * (1 - channel / 100) * (1 - k / 100) for channel in (c, m, y)
            )
        elif self.model == "HSV":
            h, s, v = self.values
            rgb = tuple(
                255 * channel
                for channel in colorsys.hsv_to_rgb(h % 360 / 360, s / 100, v / 100)
            )
        elif self.model == "Gray":
            rgb = (self.values[0] * 255 / 100,) * 3
        elif self.model == "Lab":
            lightness, a, b = self.values
            y = (lightness + 16) / 116
            f = (y + a / 500, y, y - b / 200)
            x, y, z = (
                white * (v**3 if v > 6 / 29 else 3 * (6 / 29) ** 2 * (v - 4 / 29))
                for v, white in zip(f, (0.95047, 1.0, 1.08883))
            )
            linear = (
                3.2404542 * x - 1.5371385 * y - 0.4985314 * z,
                -0.9692660 * x + 1.8760108 * y + 0.0415560 * z,
                0.0556434 * x - 0.2040259 * y + 1.0572252 * z,
            )
            rgb = tuple(
                255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)
                for v in linear
            )
        else:
            raise ValueError(f"Unknown color model {self.model}")
        return tuple(round(max(0, min(255, v))) for v in (*rgb, self.alpha * 255))

    @property
    def hex_rgb(self) -> str:
        return "#{:02x}{:02x}{:02x}".format(*self.rgba[:3])


BLACK = Color("RGB", (0, 0, 0))
WHITE = Color("RGB", (255, 255, 255))


@dataclass(frozen=True)
class SymbolLayer:
    kind: ClassVar[str]


@dataclass(frozen=True)
class Line(SymbolLayer):
    kind: ClassVar[str] = "line"
    color: Color = BLACK
    width_pt: float = 1
    style: str = "solid"
    dash_pattern_pt: tuple[float, ...] = ()
    offset_pt: float = 0
    decorations: tuple[Marker | LineDecoration, ...] = ()


@dataclass(frozen=True)
class Fill(SymbolLayer):
    kind: ClassVar[str] = "fill"
    color: Color = BLACK
    outline: Line | MultiLayer | None = None
    style: str = "solid"


@dataclass(frozen=True)
class Marker(SymbolLayer):
    kind: ClassVar[str] = "marker"
    color: Color = BLACK
    size_pt: float = 4
    shape: str = "circle"
    angle: float = 0
    outline: Line | None = None
    offset_pt: tuple[float, float] = (0, 0)
    width_pt: float | None = None


@dataclass(frozen=True)
class FontMarker(SymbolLayer):
    kind: ClassVar[str] = "font_marker"
    character: str
    font_family: str
    font_style: str = "Regular"
    color: Color = BLACK
    size_pt: float = 4
    angle: float = 0
    offset_pt: tuple[float, float] = (0, 0)
    outline: Line | None = None
    scale: tuple[float, float] = (1, 1)


@dataclass(frozen=True)
class MarkerGraphic:
    path: str  # SVG path commands with the vertical axis pointing down.
    symbol: Symbol
    closed: bool


@dataclass(frozen=True)
class VectorMarker(SymbolLayer):
    kind: ClassVar[str] = "vector_marker"
    graphics: tuple[MarkerGraphic, ...]
    frame: tuple[float, float, float, float]
    size_pt: float = 4
    angle: float = 0
    offset_pt: tuple[float, float] = (0, 0)


@dataclass(frozen=True)
class MarkerLine(SymbolLayer):
    kind: ClassVar[str] = "marker_line"
    marker: MultiLayer | Marker | FontMarker | VectorMarker
    interval_pt: float
    pattern_pt: tuple[float, ...] = ()
    decorations: tuple[Marker | LineDecoration, ...] = ()
    offset_along_line_pt: float = 0
    offset_pt: float = 0
    angle_to_line: bool = True


@dataclass(frozen=True)
class MultiLayer(SymbolLayer):
    kind: ClassVar[str] = "multilayer"
    layers: tuple[SymbolLayer, ...] = ()
    symbol_type: str = ""
    size_pt: float | None = None
    angle: float = 0
    offset_pt: tuple[float, float] = (0, 0)


@dataclass(frozen=True)
class LineDecoration:
    marker: Marker | FontMarker | MultiLayer | VectorMarker
    positions: tuple[float, ...] = ()


@dataclass(frozen=True)
class HashLine(Line):
    kind: ClassVar[str] = "hash_line"
    hash_angle: float = 90
    hash_interval_pt: float = 0
    hash_symbol: Line | MultiLayer | MarkerLine | None = None


@dataclass(frozen=True)
class LineFill(SymbolLayer):
    kind: ClassVar[str] = "line_fill"
    line: Line | MultiLayer | MarkerLine
    angle: float = 0
    offset_pt: float = 0
    separation_pt: float = 0
    outline: Line | MultiLayer | None = None
    color: Color | None = None


@dataclass(frozen=True)
class MarkerFill(SymbolLayer):
    kind: ClassVar[str] = "marker_fill"
    marker: Marker | FontMarker | MultiLayer | VectorMarker
    style: str = "grid"
    offset_pt: tuple[float, float] = (0, 0)
    separation_pt: tuple[float, float] = (0, 0)
    outline: Line | MultiLayer | None = None
    color: Color | None = None


@dataclass(frozen=True)
class GradientFill(SymbolLayer):
    kind: ClassVar[str] = "gradient_fill"
    ramp: ColorRamp
    angle: float = 0
    percentage: float = 1
    intervals: int = 5
    style: str = "linear"
    outline: Line | MultiLayer | None = None
    color: Color | None = None


@dataclass(frozen=True)
class Symbol:
    type: str
    layers: tuple[SymbolLayer, ...]


@dataclass(frozen=True)
class ColorStop:
    offset: float
    color: Color


@dataclass(frozen=True)
class ColorRamp:
    stops: tuple[ColorStop, ...]
    name: str = ""
    kind: ClassVar[str] = "ramp"


@dataclass(frozen=True)
class AlgorithmicColorRamp(ColorRamp):
    kind: ClassVar[str] = "algorithmic"


@dataclass(frozen=True)
class MultiPartColorRamp(ColorRamp):
    kind: ClassVar[str] = "multipart"
    parts: tuple[ColorRamp, ...] = ()


@dataclass(frozen=True)
class UniqueValueClass:
    values: tuple[tuple[Scalar, ...], ...]
    label: str
    symbol: Symbol
    group: str = ""
    description: str = ""


@dataclass(frozen=True)
class ClassBreak:
    lower: float
    upper: float
    label: str
    symbol: Symbol
    include_lower: bool = True
    include_upper: bool = True


@dataclass(frozen=True)
class RasterClass:
    value: float
    color: Color
    label: str = ""


@dataclass(frozen=True)
class SimpleRenderer:
    kind: ClassVar[str] = "single"
    symbol: Symbol
    label: str = ""


@dataclass(frozen=True)
class UniqueValueRenderer:
    kind: ClassVar[str] = "unique_value"
    fields: tuple[str, ...]
    classes: tuple[UniqueValueClass, ...]
    default_symbol: Symbol | None = None
    default_label: str = ""
    ramp_name: str = ""
    rotation_field: str = ""
    rotation_type: int = 0
    expression_field: str = ""
    style_path: str = ""
    random_ramp_name: str = ""


@dataclass(frozen=True)
class ClassBreaksRenderer:
    kind: ClassVar[str] = "class_breaks"
    field: str
    classes: tuple[ClassBreak, ...]
    normalization_field: str = ""
    exclusion_clause: str = ""
    minimum: float | None = None


@dataclass(frozen=True)
class RasterStretchRenderer:
    kind: ClassVar[str] = "raster_stretch"
    minimum: float
    maximum: float
    ramp: ColorRamp | None = None
    band: int = 1
    nodata_color: Color | None = None
    inverted: bool = False


@dataclass(frozen=True)
class RasterClassifyRenderer:
    kind: ClassVar[str] = "raster_classify"
    minimum: float | None
    classes: tuple[RasterClass, ...]
    band: int = 1
    nodata_color: Color | None = None
    heading: str = ""
    ramp_name: str = ""
    thresholds_belong_to: str = "preceding"
    overflow_color: Color | None = None


@dataclass(frozen=True)
class RasterUniqueValueRenderer:
    kind: ClassVar[str] = "raster_paletted"
    classes: tuple[RasterClass, ...]
    band: int = 1
    nodata_color: Color | None = None


@dataclass(frozen=True)
class RasterRgbRenderer:
    kind: ClassVar[str] = "raster_rgb"
    red_band: int = 1
    green_band: int = 2
    blue_band: int = 3
    nodata_color: Color | None = None


VectorRenderer = SimpleRenderer | UniqueValueRenderer | ClassBreaksRenderer
RasterRenderer = (
    RasterStretchRenderer
    | RasterClassifyRenderer
    | RasterUniqueValueRenderer
    | RasterRgbRenderer
)


@dataclass(frozen=True)
class LabelConfig:
    name: str
    expression: str
    enabled: bool = True
    font_family: str | None = None
    size_pt: float | None = None
    color: Color | None = None
    bold: bool = False
    where: str = ""


@dataclass(frozen=True)
class ScaleRange:
    min_scale: float = 0
    max_scale: float = 0


@dataclass(frozen=True)
class DataSourceInfo:
    type: str = ""
    workspace: str = ""
    dataset: str = ""
    connection_string: str = ""
    geometry_field: str = ""
    definition_query: str = ""


@dataclass(frozen=True)
class SpatialReferenceInfo:
    wkt: str = ""
    wkid: int | None = None
    latest_wkid: int | None = None


@dataclass(frozen=True)
class Layer:
    name: str
    visibility: bool = True
    opacity: float = 1.0
    scales: ScaleRange = field(default_factory=ScaleRange)
    datasource: DataSourceInfo | None = None
    spatial_reference: SpatialReferenceInfo | None = None
    extent: tuple[float, float, float, float] | None = None
    uri: str = ""


@dataclass(frozen=True)
class FieldInfo:
    name: str
    alias: str
    version: int


@dataclass(frozen=True)
class FeatureLayer(Layer):
    kind: ClassVar[str] = "feature"
    geometry_type: str = ""
    renderer: VectorRenderer | None = None
    labels: tuple[LabelConfig, ...] = ()
    labels_enabled: bool = False
    display_field: str = ""
    hyperlink_field: str = ""
    fields: tuple[FieldInfo, ...] = ()
    description: str = ""
    html_description: str = ""
    rotation_expression: str = ""
    rotation_type: str = "Arithmetic"


@dataclass(frozen=True)
class RasterLayer(Layer):
    kind: ClassVar[str] = "raster"
    renderer: RasterRenderer | None = None


@dataclass(frozen=True)
class GroupLayer(Layer):
    kind: ClassVar[str] = "group"
    layers: tuple[Layer, ...] = ()


@dataclass(frozen=True)
class LayerDocument:
    layers: tuple[Layer, ...]
    source_format: str
    version: str | int | None = None
    build: int | None = None
    warnings: tuple[str, ...] = ()

    @property
    def layer(self) -> Layer:
        if len(self.layers) != 1:
            raise ValueError("The document does not have exactly one root layer")
        return self.layers[0]


@dataclass(frozen=True)
class PaletteColorRamp(ColorRamp):
    kind: ClassVar[str] = "palette"


@dataclass(frozen=True)
class TextSymbol(Symbol):
    font_family: str = ""
    font_style: str = ""
    size_pt: float = 10
    halo_layers: tuple[SymbolLayer, ...] = ()
    halo_size_pt: float = 0


@dataclass(frozen=True)
class StyleItem:
    name: str
    category: str
    tags: tuple[str, ...]
    key: str
    class_name: str
    item_type: str
    value: Color | ColorRamp | Symbol | None


@dataclass(frozen=True)
class StyleLibrary:
    name: str
    items: tuple[StyleItem, ...]
    metadata: dict[str, Any]
    warnings: tuple[str, ...] = ()
    skipped_items: tuple[str, ...] = ()


@dataclass(frozen=True)
class LayoutPage:
    """A print page with dimensions in millimetres."""

    name: str
    width_mm: float
    height_mm: float
    orientation: str


@dataclass(frozen=True)
class LayoutElement:
    """A layout item in page-local, top-left millimetre coordinates."""

    kind: str
    name: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    visible: bool
    rotation: float
    properties: dict[str, Any]


@dataclass(frozen=True)
class LayoutDocument:
    """An ordered collection of print pages and layout elements."""

    name: str
    pages: tuple[LayoutPage, ...]
    elements: tuple[LayoutElement, ...]
    source_format: str
    warnings: tuple[str, ...] = ()
