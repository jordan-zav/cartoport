//! Typed style model and deterministic JSON serialization.
use std::{fmt::Write, sync::Arc};

trait Json {
    fn json(&self, out: &mut String);
}

impl Json for str {
    fn json(&self, out: &mut String) {
        out.push('"');
        for character in self.chars() {
            match character {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                c if c <= '\u{1f}' => {
                    let _ = write!(out, "\\u{:04x}", c as u32);
                }
                c => out.push(c),
            }
        }
        out.push('"');
    }
}

impl Json for String {
    fn json(&self, out: &mut String) {
        self.as_str().json(out);
    }
}
impl Json for f64 {
    fn json(&self, out: &mut String) {
        if self.is_finite() {
            let _ = write!(out, "{self:?}");
        } else {
            out.push_str("null");
        }
    }
}
macro_rules! scalar {
    ($($ty:ty),+) => { $(impl Json for $ty {
        fn json(&self, out: &mut String) { let _ = write!(out, "{self}"); }
    })+ };
}
scalar!(u8, u32, bool);
impl<T: Json> Json for Arc<T> {
    fn json(&self, out: &mut String) {
        (**self).json(out);
    }
}
impl<T: Json> Json for Option<T> {
    fn json(&self, out: &mut String) {
        match self {
            Some(value) => value.json(out),
            None => out.push_str("null"),
        }
    }
}
impl<T: Json> Json for [T] {
    fn json(&self, out: &mut String) {
        out.push('[');
        for (i, value) in self.iter().enumerate() {
            if i != 0 {
                out.push(',');
            }
            value.json(out);
        }
        out.push(']');
    }
}
impl<T: Json> Json for Vec<T> {
    fn json(&self, out: &mut String) {
        self.as_slice().json(out);
    }
}
impl<T: Json, const N: usize> Json for [T; N] {
    fn json(&self, out: &mut String) {
        self.as_slice().json(out);
    }
}

fn field(out: &mut String, name: &str, value: &(impl Json + ?Sized)) {
    if !out.ends_with('{') {
        out.push(',');
    }
    name.json(out);
    out.push(':');
    value.json(out);
}

macro_rules! record {
    ($(#[$attr:meta])* $ty:ident $(($kind:literal))? { $($key:ident: $value:ty),* $(,)? }) => {
        $(#[$attr])*
        #[derive(Clone, Debug, PartialEq)]
        pub struct $ty { $(pub $key: $value),* }

        impl Json for $ty {
            fn json(&self, out: &mut String) {
                out.push('{');
                $(field(out, "kind", $kind);)?
                $(field(out, record!(@key $key), &self.$key);)*
                out.push('}');
            }
        }
    };
    (@key r#type) => { "type" };
    (@key r#where) => { "where" };
    (@key $key:ident) => { stringify!($key) };
}

macro_rules! variants {
    ($(#[$attr:meta])* $ty:ident { $($variant:ident($record:ty)),* $(,)? }) => {
        $(#[$attr])*
        #[derive(Clone, Debug, PartialEq)]
        pub enum $ty { $($variant($record)),* }
        impl Json for $ty {
            fn json(&self, out: &mut String) {
                match self { $(Self::$variant(record) => record.json(out)),* }
            }
        }
    };
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum ColorModel {
    Rgb([f64; 3]),
    Lab([f64; 3]),
    Cmyk([f64; 4]),
    Hsv([f64; 3]),
    Gray(f64),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Color {
    pub model: ColorModel,
    pub alpha: f64,
}

impl Color {
    /// Convert the stored color to 8-bit sRGB and alpha.
    pub fn rgba(self) -> [u8; 4] {
        let rgb = match self.model {
            ColorModel::Rgb(values) => values,
            ColorModel::Cmyk([c, m, y, k]) => {
                [c, m, y].map(|v| 255.0 * (1.0 - v / 100.0) * (1.0 - k / 100.0))
            }
            ColorModel::Gray(v) => [v * 255.0 / 100.0; 3],
            ColorModel::Hsv([h, s, v]) => {
                let h = h.rem_euclid(360.0) / 60.0;
                let s = s / 100.0;
                let v = v / 100.0;
                let fraction = h.fract();
                let (p, q, t) = (
                    v * (1.0 - s),
                    v * (1.0 - s * fraction),
                    v * (1.0 - s * (1.0 - fraction)),
                );
                let rgb = match (h as u8) % 6 {
                    0 => [v, t, p],
                    1 => [q, v, p],
                    2 => [p, v, t],
                    3 => [p, q, v],
                    4 => [t, p, v],
                    _ => [v, p, q],
                };
                rgb.map(|channel| channel * 255.0)
            }
            ColorModel::Lab([l, a, b]) => {
                let y = (l + 16.0) / 116.0;
                let delta: f64 = 6.0 / 29.0;
                let convert = |v: f64| {
                    if v > delta {
                        v.powi(3)
                    } else {
                        3.0 * delta.powi(2) * (v - 4.0 / 29.0)
                    }
                };
                let (x, y, z) = (
                    0.95047 * convert(y + a / 500.0),
                    convert(y),
                    1.08883 * convert(y - b / 200.0),
                );
                [
                    3.2404542 * x - 1.5371385 * y - 0.4985314 * z,
                    -0.9692660 * x + 1.8760108 * y + 0.0415560 * z,
                    0.0556434 * x - 0.2040259 * y + 1.0572252 * z,
                ]
                .map(|v| {
                    255.0
                        * if v <= 0.0031308 {
                            12.92 * v
                        } else {
                            1.055 * v.powf(1.0 / 2.4) - 0.055
                        }
                })
            }
        };
        [rgb[0], rgb[1], rgb[2], self.alpha * 255.0]
            .map(|v| v.clamp(0.0, 255.0).round_ties_even() as u8)
    }
}

impl Json for Color {
    fn json(&self, out: &mut String) {
        let (name, values): (&str, &[f64]) = match &self.model {
            ColorModel::Rgb(v) => ("RGB", v),
            ColorModel::Lab(v) => ("Lab", v),
            ColorModel::Cmyk(v) => ("CMYK", v),
            ColorModel::Hsv(v) => ("HSV", v),
            ColorModel::Gray(v) => ("Gray", std::slice::from_ref(v)),
        };
        out.push('{');
        field(out, "model", name);
        field(out, "values", values);
        field(out, "alpha", &self.alpha);
        field(out, "rgba", &self.rgba());
        out.push('}');
    }
}

pub type SymbolRef = Arc<SymbolLayer>;
pub type LayerRef = Arc<Layer>;
pub type RampRef = Arc<ColorRamp>;

record!(Line("line") {
    color: Color, width_pt: f64, style: String, dash_pattern_pt: Vec<f64>,
    offset_pt: f64, decorations: Vec<LineDecoration>,
});
record!(HashLine("hash_line") {
    color: Color, width_pt: f64, style: String, dash_pattern_pt: Vec<f64>,
    offset_pt: f64, decorations: Vec<LineDecoration>, hash_angle: f64,
    hash_interval_pt: f64, hash_symbol: SymbolRef,
});
record!(Fill("fill") { color: Color, outline: Option<SymbolRef>, style: String });
record!(Marker("marker") {
    color: Color, size_pt: f64, shape: String, angle: f64,
    outline: Option<Line>, offset_pt: [f64; 2], width_pt: Option<f64>,
});
record!(FontMarker("font_marker") {
    character: String, font_family: String, font_style: String, color: Color,
    size_pt: f64, angle: f64, offset_pt: [f64; 2], outline: Option<Line>, scale: [f64; 2],
});
record!(MarkerLine("marker_line") {
    marker: SymbolRef, interval_pt: f64, pattern_pt: Vec<f64>, decorations: Vec<LineDecoration>,
    offset_along_line_pt: f64, offset_pt: f64, angle_to_line: bool,
});
record!(MultiLayer("multilayer") {
    layers: Vec<SymbolRef>, symbol_type: String, size_pt: Option<f64>, angle: f64, offset_pt: [f64; 2],
});
record!(LineDecoration { marker: SymbolRef, positions: Vec<f64> });
record!(LineFill("line_fill") {
    line: SymbolRef, angle: f64, offset_pt: f64, separation_pt: f64,
    outline: Option<SymbolRef>, color: Option<Color>,
});
record!(MarkerFill("marker_fill") {
    marker: SymbolRef, style: String, offset_pt: [f64; 2], separation_pt: [f64; 2],
    outline: Option<SymbolRef>, color: Option<Color>,
});
record!(GradientFill("gradient_fill") {
    ramp: RampRef, angle: f64, percentage: f64, intervals: u32, style: String,
    outline: Option<SymbolRef>, color: Option<Color>,
});
variants!(SymbolLayer {
    Line(Line), HashLine(HashLine), Fill(Fill), Marker(Marker), FontMarker(FontMarker),
    MarkerLine(MarkerLine), MultiLayer(MultiLayer), LineFill(LineFill), MarkerFill(MarkerFill),
    GradientFill(GradientFill),
});

impl SymbolLayer {
    pub fn symbol_type(&self) -> &str {
        match self {
            Self::MultiLayer(layer) => &layer.symbol_type,
            Self::Line(_) | Self::HashLine(_) | Self::MarkerLine(_) => "line",
            Self::Marker(_) | Self::FontMarker(_) => "marker",
            _ => "fill",
        }
    }
}

record!(Symbol { r#type: String, layers: Vec<SymbolRef> });
impl From<SymbolRef> for Symbol {
    fn from(layer: SymbolRef) -> Self {
        Self {
            r#type: layer.symbol_type().into(),
            layers: vec![layer],
        }
    }
}

record!(ColorStop {
    offset: f64,
    color: Color
});
record!(AlgorithmicRamp("algorithmic") { name: String, stops: Vec<ColorStop> });
record!(MultipartRamp("multipart") { name: String, stops: Vec<ColorStop>, parts: Vec<RampRef> });
variants!(ColorRamp { Algorithmic(AlgorithmicRamp), Multipart(MultipartRamp) });
impl ColorRamp {
    pub fn stops(&self) -> &[ColorStop] {
        match self {
            Self::Algorithmic(ramp) => &ramp.stops,
            Self::Multipart(ramp) => &ramp.stops,
        }
    }
}
record!(UniqueValueClass {
    values: Vec<Vec<String>>, label: String, symbol: Symbol, group: String, description: String,
});
record!(ClassBreak {
    lower: f64,
    upper: f64,
    label: String,
    symbol: Symbol,
    include_lower: bool,
    include_upper: bool,
});
record!(RasterClass {
    value: f64,
    color: Color,
    label: String
});

record!(SimpleRenderer("single") { symbol: Symbol, label: String });
record!(UniqueValueRenderer("unique_value") {
    fields: Vec<String>, classes: Vec<UniqueValueClass>, default_symbol: Option<Symbol>, default_label: String,
    ramp_name: String, rotation_field: String, rotation_type: u32, expression_field: String,
    style_path: String, random_ramp_name: String,
});
record!(ClassBreaksRenderer("class_breaks") {
    field: String, classes: Vec<ClassBreak>, normalization_field: String, exclusion_clause: String,
    minimum: Option<f64>,
});
record!(RasterStretchRenderer("raster_stretch") {
    minimum: f64, maximum: f64, ramp: Option<RampRef>, band: u32, nodata_color: Option<Color>, inverted: bool,
});
record!(RasterClassifyRenderer("raster_classify") {
    minimum: Option<f64>, classes: Vec<RasterClass>, band: u32,
    nodata_color: Option<Color>, heading: String, ramp_name: String,
    thresholds_belong_to: String, overflow_color: Option<Color>,
});
record!(RasterRgbRenderer("raster_rgb") {
    red_band: u32, green_band: u32, blue_band: u32, nodata_color: Option<Color>,
});
variants!(Renderer {
    Simple(SimpleRenderer), UniqueValue(UniqueValueRenderer), ClassBreaks(ClassBreaksRenderer),
    RasterStretch(RasterStretchRenderer), RasterClassify(RasterClassifyRenderer), RasterRgb(RasterRgbRenderer),
});
impl Renderer {
    pub(crate) fn set_nodata(&mut self, color: Color) {
        match self {
            Self::RasterStretch(renderer) => renderer.nodata_color = Some(color),
            Self::RasterClassify(renderer) => renderer.nodata_color = Some(color),
            Self::RasterRgb(renderer) => renderer.nodata_color = Some(color),
            _ => {}
        }
    }
}
record!(LabelConfig {
    name: String,
    expression: String,
    enabled: bool,
    font_family: String,
    size_pt: f64,
    color: Color,
    bold: bool,
    r#where: String,
});
record!(
    #[derive(Default)]
    ScaleRange {
        min_scale: f64,
        max_scale: f64
    }
);
record!(
    #[derive(Default)]
    DataSourceInfo {
        r#type: String,
        workspace: String,
        dataset: String,
        connection_string: String,
        geometry_field: String,
        definition_query: String,
    }
);
record!(SpatialReferenceInfo { wkt: String, wkid: Option<u32>, latest_wkid: Option<u32> });
record!(FieldInfo {
    name: String,
    alias: String,
    version: u32
});

#[derive(Clone, Debug, PartialEq)]
pub struct LayerProperties {
    pub name: String,
    pub visibility: bool,
    pub opacity: f64,
    pub scales: ScaleRange,
    pub datasource: Option<DataSourceInfo>,
    pub spatial_reference: Option<SpatialReferenceInfo>,
    pub extent: Option<[f64; 4]>,
    pub uri: String,
}

impl LayerProperties {
    pub(crate) fn new(name: String) -> Self {
        Self {
            name,
            visibility: true,
            opacity: 1.0,
            scales: ScaleRange::default(),
            datasource: None,
            spatial_reference: None,
            extent: None,
            uri: String::new(),
        }
    }

    fn fields(&self, out: &mut String) {
        field(out, "name", &self.name);
        field(out, "visibility", &self.visibility);
        field(out, "opacity", &self.opacity);
        field(out, "scales", &self.scales);
        field(out, "datasource", &self.datasource);
        field(out, "spatial_reference", &self.spatial_reference);
        field(out, "extent", &self.extent);
        field(out, "uri", &self.uri);
    }
}

macro_rules! layer {
    ($ty:ident, $kind:literal, $($key:ident: $value:ty),+ $(,)?) => {
        #[derive(Clone, Debug, PartialEq)]
        pub struct $ty { pub properties: LayerProperties, $(pub $key: $value),+ }
        impl Json for $ty {
            fn json(&self, out: &mut String) {
                out.push('{');
                field(out, "kind", $kind);
                self.properties.fields(out);
                $(field(out, stringify!($key), &self.$key);)+
                out.push('}');
            }
        }
    };
}
layer!(FeatureLayer, "feature",
    geometry_type: String, renderer: Arc<Renderer>, labels: Vec<LabelConfig>,
    labels_enabled: bool, display_field: String, hyperlink_field: String, fields: Vec<FieldInfo>,
    description: String, html_description: String, rotation_expression: String, rotation_type: String,
);
layer!(RasterLayer, "raster", renderer: Arc<Renderer>);
layer!(GroupLayer, "group", layers: Vec<LayerRef>);
variants!(
    // LayerRef already allocates once. Inline the payload to keep feature layers
    // in that same allocation.
    #[allow(clippy::large_enum_variant)]
    Layer { Feature(FeatureLayer), Raster(RasterLayer), Group(GroupLayer) }
);

impl Layer {
    pub fn properties(&self) -> &LayerProperties {
        match self {
            Self::Feature(layer) => &layer.properties,
            Self::Raster(layer) => &layer.properties,
            Self::Group(layer) => &layer.properties,
        }
    }
}
record!(LayerDocument {
    layers: Vec<LayerRef>, source_format: String, version: Option<u32>,
    build: Option<u32>, warnings: Vec<String>,
});

impl LayerDocument {
    pub fn layer(&self) -> Option<&Layer> {
        match self.layers.as_slice() {
            [layer] => Some(layer),
            _ => None,
        }
    }

    /// Serialize with deterministic field and array ordering. Non-finite
    /// numbers in manually constructed models become JSON null.
    pub fn to_json(&self) -> String {
        let mut output = String::new();
        self.json(&mut output);
        output.push('\n');
        output
    }
}
