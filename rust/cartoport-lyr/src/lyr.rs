//! Observed IPersistStream layer records, ported from Cartoport's Python reader.
use crate::{
    clsid::{self as g, Guid},
    model::*,
    stream::{into_object, BinaryStreamReader, Object, MAX_DEPTH, MAX_LAYERS},
    Error,
};
use std::sync::Arc;

const COLOR: &[Guid] = &[g::RGB_LAB, g::HSV_LAB, g::CMYK, g::GRAY];
const MARKER: &[Guid] = &[
    g::SIMPLE_MARKER,
    g::MULTIMARKER,
    g::CHARACTER_MARKER,
    g::ARROW_MARKER,
];
const LINE: &[Guid] = &[
    g::LINE,
    g::MULTILINE,
    g::CARTOGRAPHIC_LINE,
    g::MARKER_LINE,
    g::HASH_LINE,
];
const SYMBOL: &[Guid] = &[
    g::FILL,
    g::MULTIFILL,
    g::LINE_FILL,
    g::MARKER_FILL,
    g::GRADIENT_FILL,
    g::LINE,
    g::MULTILINE,
    g::CARTOGRAPHIC_LINE,
    g::MARKER_LINE,
    g::HASH_LINE,
    g::SIMPLE_MARKER,
    g::MULTIMARKER,
    g::CHARACTER_MARKER,
    g::ARROW_MARKER,
];
const LAYER: &[Guid] = &[g::FEATURE_LAYER, g::RASTER_LAYER, g::GROUP_LAYER];
const DISPLAY_FIELD: &[Guid] = &[
    g::DISPLAY_FIELD,
    g::DISPLAY_FIELD_SIMPLE,
    g::DISPLAY_FIELD_ALT,
    g::DISPLAY_FIELD_ALT2,
    g::DISPLAY_FIELD_ALT3,
    g::DISPLAY_FIELD_ALT4,
];
const CRS: &[Guid] = &[g::COORDINATE_SYSTEM, g::GEOGRAPHIC_CRS, g::UNKNOWN_CRS];
const VECTOR_RENDERER: &[Guid] = &[g::UNIQUE, g::SIMPLE, g::CLASS_BREAKS];
const RAMP: &[Guid] = &[g::ALGORITHMIC, g::MULTIPART];

macro_rules! required {
    ($reader:expr, $kinds:expr, $variant:ident) => {
        into_object!($reader, $reader.record($kinds)?, $variant)
    };
}

macro_rules! optional {
    ($reader:expr, $value:expr, $variant:ident) => {
        match $value {
            Object::Null => None,
            Object::$variant(value) => Some(value),
            _ => {
                return Err($reader.fail(concat!(
                    "Unexpected optional object, expected ",
                    stringify!($variant)
                )))
            }
        }
    };
}

mod feature;
mod raster;
mod renderers;
mod symbols;

impl BinaryStreamReader<'_> {
    pub(crate) fn decode(&mut self, guid: Guid, version: u32) -> Result<Object, Error> {
        match guid {
            g::FEATURE_LAYER => self.feature_layer(version),
            g::RASTER_LAYER => self.raster_layer(version),
            g::GROUP_LAYER => self.group_layer(version),
            g::LINE
            | g::FILL
            | g::MULTIFILL
            | g::LINE_FILL
            | g::MARKER_FILL
            | g::GRADIENT_FILL
            | g::SIMPLE_MARKER
            | g::MULTIMARKER
            | g::CHARACTER_MARKER
            | g::ARROW_MARKER
            | g::MULTILINE
            | g::CARTOGRAPHIC_LINE
            | g::HASH_LINE
            | g::MARKER_LINE => Ok(Object::Symbol(Arc::new(self.symbol_layer(guid, version)?))),
            g::RGB_LAB | g::HSV_LAB | g::CMYK | g::GRAY => {
                Ok(Object::Color(self.read_color(guid)?))
            }
            g::SIMPLE | g::UNIQUE | g::CLASS_BREAKS => self.vector_renderer(guid, version),
            g::STRETCH | g::CLASSIFY | g::RASTER_RGB => self.raster_renderer(guid, version),
            g::ALGORITHMIC | g::MULTIPART => self.color_ramp(guid, version),
            g::LEGEND_GROUP => self.legend_group(),
            g::LEGEND_CLASS => self.legend_class(version),
            g::WORKSPACE => self.workspace(),
            g::FILEGDB_DATASET | g::SHAPEFILE_DATASET => self.feature_dataset(guid),
            g::RASTER_DATASET => self.raster_dataset(version),
            g::SHAPEFILE_FACTORY => self.shapefile_factory(),
            g::TABLE_NAME => self.table_name(),
            g::MEMORY_RELATIONSHIP_CLASS => self.memory_relationship_class(),
            g::FIELD_INFO => self.field_info(version),
            g::ANNOTATION => self.annotation(),
            g::LABEL_ENGINE | g::EXTENDED_LABEL => self.label_engine(version),
            g::TEXT_OPTIONS => self.text_options(version),
            g::FONT => self.font(),
            g::BALLOON_CALLOUT => self.balloon_callout(),
            g::POINT_GEOMETRY => {
                let size = self.u32()? as usize;
                self.skip(size)?;
                self.optional(&[g::COORDINATE_SYSTEM])?;
                Ok(Object::Unit)
            }
            g::OVERPOSTER => {
                self.skip(18)?;
                self.record(&[g::PLACEMENT])?;
                Ok(Object::Unit)
            }
            g::TEMPLATES => {
                self.skip(76)?;
                self.record(&[g::TEMPLATE])
            }
            g::TEMPLATE => self.template(),
            g::EDITOR_STATE => self.editor_state(),
            g::RANDOM_RAMP => {
                let name = self.ramp_text()?;
                self.skip(22)?;
                Ok(Object::Text(Arc::new(name)))
            }
            g::DISPLAY_EXPRESSION => Ok(Object::Text(Arc::new(self.text()?))),
            g::PROJECTED_CRS => {
                self.skip(36)?;
                self.record(CRS)
            }
            g::COORDINATE_SYSTEM | g::GEOGRAPHIC_CRS => self.coordinate_system(guid, version),
            g::UNKNOWN_CRS => Ok(Object::Null),
            g::SERVER_EXTENSION => self.record(&[g::SHAPEFILE_FACTORY]),
            g::LINE_PROPERTIES | g::LINE_DECORATION | g::DECORATION_ELEMENT => {
                self.line_design(guid)
            }
            g::RASTER_SWATCH => {
                let color = self.record(COLOR)?;
                self.skip(12)?;
                Ok(color)
            }
            g::RASTER_RAMP => {
                self.record(COLOR)?;
                self.skip(12)?;
                let ramp = self.record(RAMP)?;
                self.skip(6)?;
                Ok(ramp)
            }
            g::HISTOGRAM => {
                let count = self.count(28)?;
                self.skip(count * 28)?;
                Ok(Object::Unit)
            }
            g::STATISTICS => self.statistics(version),
            g::FILEGDB_FACTORY => self.opaque(4),
            g::RASTER_FACTORY => self.opaque(6),
            g::PLACEMENT => self.opaque(32),
            g::POPUP_PROPERTIES => self.opaque(74),
            g::EXTENSION => self.opaque(26),
            g::MAPLEX_PLACEMENT => self.opaque(60),
            g::LABEL_PROPERTIES => self.opaque(50),
            g::NUMERIC_FORMAT => self.opaque(if self.raster_context { 66 } else { 22 }),
            g::MAPLEX_SETTINGS | g::PRECISION | g::PROPERTY_SET => Ok(Object::Unit),
            _ => Err(self.unsupported("Unsupported object layout")),
        }
    }

    fn opaque(&mut self, size: usize) -> Result<Object, Error> {
        self.skip(size)?;
        Ok(Object::Unit)
    }

    fn coordinate_system(&mut self, guid: Guid, version: u32) -> Result<Object, Error> {
        let size = self.u32()? as usize;
        let wkt = self.ascii(size)?;
        let tail = match (guid, version) {
            (g::GEOGRAPHIC_CRS, _) => 115,
            (_, 2) => 17,
            (_, 3) => 73,
            _ => 99,
        };
        self.skip(tail)?;
        Ok(Object::Crs(Arc::new(SpatialReferenceInfo {
            wkt: wkt.trim_end_matches('\0').into(),
            wkid: None,
            latest_wkid: None,
        })))
    }

    fn layer_record(&mut self) -> Result<LayerRef, Error> {
        self.layer_count += 1;
        if self.layer_count > MAX_LAYERS {
            return Err(self.fail("Layer count exceeds supported limit"));
        }
        Ok(required!(self, LAYER, Layer))
    }

    pub(crate) fn framed_layer(&mut self, size: u64) -> Result<Option<LayerRef>, Error> {
        if size < 20 || size > self.remaining() as u64 {
            return Err(self.fail("Layer size exceeds its enclosing record or header"));
        }
        let outer_end = self.end;
        self.end = self.offset + size as usize;
        let first_id = self.next_id;
        let id = self.u32_at_header()?;
        if self.skipped_objects && id >= self.next_id {
            self.next_id = id;
            self.skipped_objects = false;
        }
        let warning_count = self.warnings.len();
        let result = self.layer_record().and_then(|layer| {
            if self.remaining() == 0 {
                Ok(layer)
            } else {
                Err(self.unsupported("Unrecognized framed layer tail"))
            }
        });
        let result = match result {
            Err(error) if !self.strict => {
                self.objects.split_off(&first_id);
                self.next_id = first_id;
                self.skipped_objects = true;
                self.warnings.truncate(warning_count);
                self.warnings.push(error.to_string());
                self.offset = self.end;
                Ok(None)
            }
            result => result.map(Some),
        };
        self.end = outer_end;
        result
    }

    fn group_layer(&mut self, version: u32) -> Result<Object, Error> {
        let mut properties = LayerProperties::new(self.text()?);
        properties.visibility = self.u16()? != 0;
        self.skip(2)?;
        properties.scales = self.scales()?;
        self.skip(2)?;
        let mut layers = Vec::new();
        for _ in 0..self.count(if version == 9 { 20 } else { 28 })? {
            if version == 9 {
                layers.push(self.layer_record()?);
            } else {
                let size = self.u64()?;
                if let Some(layer) = self.framed_layer(size)? {
                    layers.push(layer);
                }
            }
        }
        self.skip(18)?;
        properties.opacity = if self.in_map && self.peek(8) == 200.0_f64.to_le_bytes() {
            self.skip(8)?;
            1.0
        } else {
            self.opacity(true)?
        };
        if version == 9 {
            self.skip(4)?;
        } else {
            for _ in 0..self.count(14)? {
                self.layer_extension()?;
            }
        }
        self.text()?;
        self.skip(if version == 9 { 20 } else { 42 })?;
        if self.in_map && version == 12 && self.remaining() == 18 {
            if self.u32()? != self.next_id || self.u16()? != 1 || self.u16()? != 128 {
                return Err(self.unsupported("Unsupported map group footer"));
            }
            self.advance_id(self.next_id, 1)?;
            self.skip(10)?;
        }
        Ok(Object::Layer(Arc::new(Layer::Group(GroupLayer {
            properties,
            layers,
        }))))
    }

    fn opacity(&mut self, allow_unset: bool) -> Result<f64, Error> {
        let raw = self.f64()?;
        if allow_unset && raw == -1.0 {
            return Ok(1.0);
        }
        if !(0.0..=100.0).contains(&raw) {
            return Err(self.fail("Layer opacity outside supported range"));
        }
        Ok(raw / 100.0)
    }

    fn scales(&mut self) -> Result<ScaleRange, Error> {
        let [max_scale, min_scale] = self.doubles()?;
        if max_scale < 0.0 || min_scale < 0.0 {
            return Err(self.fail("Negative layer scale"));
        }
        Ok(ScaleRange {
            min_scale,
            max_scale,
        })
    }

    fn layer_extension(&mut self) -> Result<(), Error> {
        if self.u32()? != 68 || self.u32()? != 0 {
            return Err(self.unsupported("Unsupported layer extension envelope"));
        }
        self.embedded(&[g::SERVER_EXTENSION])?;
        Ok(())
    }

    pub(crate) fn check_hierarchy(&self, layers: &[LayerRef]) -> Result<(), Error> {
        let mut pending = vec![layers.iter()];
        let mut count = 0;
        while let Some(siblings) = pending.last_mut() {
            let Some(layer) = siblings.next() else {
                pending.pop();
                continue;
            };
            count += 1;
            if pending.len() > MAX_DEPTH || count > MAX_LAYERS {
                return Err(self.fail("Layer hierarchy exceeds supported size or depth"));
            }
            if let Layer::Group(group) = &**layer {
                if !group.layers.is_empty() {
                    pending.push(group.layers.iter());
                }
            }
        }
        Ok(())
    }
}

/// Decode an already extracted Layer stream.
pub fn parse_layer_stream(data: &[u8]) -> Result<LayerDocument, Error> {
    let mut reader = BinaryStreamReader::new(data, "Layer");
    let layer = reader.layer_record()?;
    if reader.remaining() != 0 {
        return Err(reader.unsupported("Unrecognized root layer tail"));
    }
    let version = match data
        .get(..16)
        .and_then(|raw| <&Guid>::try_from(raw).ok())
        .and_then(g::lookup)
    {
        Some(spec) if spec.width == 4 => {
            u32::from_le_bytes([data[20], data[21], data[22], data[23]])
        }
        _ => u32::from(u16::from_le_bytes([data[20], data[21]])),
    };
    let layers = vec![layer];
    reader.check_hierarchy(&layers)?;
    Ok(LayerDocument {
        layers,
        source_format: "lyr".into(),
        version: Some(version),
        build: None,
        warnings: reader.warnings,
    })
}
