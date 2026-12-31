//! Offset-aware little-endian reader and shared object table.
use crate::{clsid, model::*, Error};
use std::{collections::BTreeMap, sync::Arc};

pub(crate) const MAX_DEPTH: usize = 64;
pub(crate) const MAX_LAYERS: usize = 10_000;
const MAX_EXPANDED_BYTES: usize = 128 * 1024 * 1024;

#[derive(Clone)]
pub(crate) struct LegendClass {
    pub item: Object,
    pub label: String,
    pub description: String,
}

#[derive(Clone)]
pub(crate) struct LegendGroup {
    pub heading: String,
    pub entries: Vec<Arc<LegendClass>>,
}

#[derive(Clone)]
pub(crate) enum Object {
    Null,
    Unit,
    Color(Color),
    Symbol(SymbolRef),
    Ramp(RampRef),
    Renderer(Arc<Renderer>),
    Layer(LayerRef),
    Text(Arc<String>),
    Crs(Arc<SpatialReferenceInfo>),
    Source(Arc<DataSourceInfo>),
    LegendGroup(Arc<LegendGroup>),
    LegendClass(Arc<LegendClass>),
    Number(f64),
    Field(Arc<(String, u32)>),
    Labels(Arc<Vec<LabelConfig>>),
    Label(Arc<LabelConfig>),
    Font(Arc<(String, bool)>),
    TextOptions(Arc<(Color, String, f64, bool)>),
    Pattern(Arc<Vec<f64>>),
    Decoration(Arc<LineDecoration>),
    Decorations(Arc<Vec<LineDecoration>>),
}

pub(crate) struct Definition {
    guid: clsid::Guid,
    value: Object,
    size: usize,
    height: usize,
}

pub struct BinaryStreamReader<'a> {
    pub(crate) data: &'a [u8],
    pub(crate) end: usize,
    pub(crate) offset: usize,
    stream: &'static str,
    context: Option<(clsid::Guid, &'static str, Option<u32>)>,
    pub(crate) objects: BTreeMap<u32, Definition>,
    pub(crate) next_id: u32,
    pub(crate) in_map: bool,
    pub(crate) strict: bool,
    pub(crate) warnings: Vec<String>,
    pub(crate) skipped_objects: bool,
    pub(crate) layer_count: usize,
    pub(crate) raster_context: bool,
    pub(crate) bounded_weights: bool,
    pub(crate) feature_workspace: bool,
    expanded_bytes: usize,
    heights: Vec<usize>,
}

pub(crate) fn decode_utf16(bytes: &[u8]) -> Option<String> {
    if bytes.len() & 1 != 0 {
        return None;
    }
    char::decode_utf16(
        bytes
            .as_chunks::<2>()
            .0
            .iter()
            .copied()
            .map(u16::from_le_bytes),
    )
    .collect::<Result<String, _>>()
    .ok()
}

fn find_from(bytes: &[u8], needle: &[u8]) -> Option<usize> {
    bytes
        .windows(needle.len())
        .position(|window| window == needle)
}

impl<'a> BinaryStreamReader<'a> {
    pub fn new(data: &'a [u8], stream: &'static str) -> Self {
        Self {
            data,
            end: data.len(),
            offset: 0,
            stream,
            context: None,
            objects: BTreeMap::new(),
            next_id: 0,
            in_map: stream == "Maps",
            strict: true,
            warnings: Vec::new(),
            skipped_objects: false,
            layer_count: 0,
            raster_context: false,
            bounded_weights: false,
            feature_workspace: false,
            expanded_bytes: 0,
            heights: Vec::new(),
        }
    }

    pub fn position(&self) -> usize {
        self.offset
    }
    pub fn remaining(&self) -> usize {
        self.end - self.offset
    }

    pub(crate) fn fail(&self, message: impl Into<String>) -> Error {
        self.error_at(self.offset, message, false)
    }

    pub(crate) fn unsupported(&self, message: impl Into<String>) -> Error {
        self.error_at(self.offset, message, true)
    }

    fn error_at(&self, offset: usize, message: impl Into<String>, unsupported: bool) -> Error {
        let message = message.into();
        let message = match self.context {
            Some((guid, name, Some(version))) => {
                format!("{name} {} v{version}: {message}", clsid::format_guid(&guid))
            }
            Some((guid, name, None)) => format!("{name} {}: {message}", clsid::format_guid(&guid)),
            None => message,
        };
        Error::new(self.stream, offset, message, unsupported)
    }

    pub fn read(&mut self, size: usize) -> Result<&'a [u8], Error> {
        if size > self.remaining() {
            return Err(self.fail(format!("Truncated stream while reading {size} bytes")));
        }
        let start = self.offset;
        self.offset += size;
        Ok(&self.data[start..self.offset])
    }

    pub fn peek(&self, size: usize) -> &'a [u8] {
        &self.data[self.offset..self.offset + size.min(self.remaining())]
    }

    pub fn skip(&mut self, size: usize) -> Result<(), Error> {
        self.read(size).map(|_| ())
    }

    fn array<const N: usize>(&mut self) -> Result<[u8; N], Error> {
        let mut value = [0; N];
        value.copy_from_slice(self.read(N)?);
        Ok(value)
    }

    pub fn u8(&mut self) -> Result<u8, Error> {
        Ok(self.array::<1>()?[0])
    }
    pub fn u16(&mut self) -> Result<u16, Error> {
        Ok(u16::from_le_bytes(self.array()?))
    }
    pub fn u32(&mut self) -> Result<u32, Error> {
        Ok(u32::from_le_bytes(self.array()?))
    }
    pub fn u64(&mut self) -> Result<u64, Error> {
        Ok(u64::from_le_bytes(self.array()?))
    }
    pub fn i32(&mut self) -> Result<i32, Error> {
        Ok(i32::from_le_bytes(self.array()?))
    }
    pub fn guid(&mut self) -> Result<clsid::Guid, Error> {
        self.array()
    }

    pub fn f64(&mut self) -> Result<f64, Error> {
        let value = f64::from_le_bytes(self.array()?);
        if !value.is_finite() {
            return Err(self.error_at(self.offset - 8, "Non-finite number", false));
        }
        Ok(value)
    }

    pub(crate) fn doubles<const N: usize>(&mut self) -> Result<[f64; N], Error> {
        let mut values = [0.0; N];
        for value in &mut values {
            *value = self.f64()?;
        }
        Ok(values)
    }

    pub fn text(&mut self) -> Result<String, Error> {
        let size = self.u32()?;
        if matches!(size, 0 | u32::MAX) {
            return Ok(String::new());
        }
        self.terminated_text(size as usize)
    }

    pub(crate) fn terminated_text(&mut self, size: usize) -> Result<String, Error> {
        let start = self.offset;
        let raw = self.read(size)?;
        raw.strip_suffix(&[0, 0])
            .and_then(decode_utf16)
            .ok_or_else(|| self.error_at(start, "Malformed UTF-16LE string", false))
    }

    pub(crate) fn ascii(&mut self, size: usize) -> Result<String, Error> {
        let raw = self.read(size)?;
        if !raw.is_ascii() {
            return Err(self.unsupported("Expected ASCII text"));
        }
        Ok(raw.iter().copied().map(char::from).collect())
    }

    pub fn count(&mut self, minimum_size: usize) -> Result<usize, Error> {
        let count = self.u32()? as usize;
        if minimum_size == 0 || count > self.remaining() / minimum_size {
            return Err(self.fail("Array exceeds remaining stream"));
        }
        Ok(count)
    }

    pub(crate) fn peek_u32(&self, relative: usize) -> Option<u32> {
        let bytes: [u8; 4] = self
            .peek(self.remaining())
            .get(relative..relative.checked_add(4)?)?
            .try_into()
            .ok()?;
        Some(u32::from_le_bytes(bytes))
    }

    pub(crate) fn at_guid(&self, relative: usize, guid: &clsid::Guid) -> bool {
        self.peek(self.remaining())
            .get(relative..)
            .is_some_and(|data| data.starts_with(guid))
    }

    pub(crate) fn expect_guid(&mut self, guid: &clsid::Guid) -> Result<(), Error> {
        let start = self.offset;
        let found = self.guid()?;
        if found != *guid {
            return Err(self.error_at(
                start,
                format!("Unexpected embedded CLSID {}", clsid::format_guid(&found)),
                true,
            ));
        }
        Ok(())
    }

    pub(crate) fn find(&self, needle: &[u8], end: usize) -> Option<usize> {
        self.data
            .get(self.offset..end.min(self.end))
            .and_then(|data| find_from(data, needle))
            .map(|relative| self.offset + relative)
    }

    pub(crate) fn find_last(&self, needle: &[u8], end: usize) -> Option<usize> {
        self.data
            .get(self.offset..end.min(self.end))?
            .windows(needle.len())
            .rposition(|bytes| bytes == needle)
            .map(|relative| self.offset + relative)
    }

    pub(crate) fn metadata_object(&self, kinds: &[clsid::Guid], end: usize) -> Option<usize> {
        kinds.iter().filter_map(|kind| self.find(kind, end)).min()
    }

    pub(crate) fn resume_objects(&mut self, offset: usize) -> Result<(), Error> {
        if offset < self.offset || offset > self.end || self.end - offset < 20 {
            return Err(self.unsupported("Missing object after metadata"));
        }
        self.offset = offset;
        let id = self.u32_at_header()?;
        if !self.objects.contains_key(&id) {
            if id < self.next_id {
                return Err(self.fail("Invalid metadata object ID"));
            }
            self.next_id = id;
        }
        Ok(())
    }

    pub(crate) fn u32_at_header(&self) -> Result<u32, Error> {
        self.peek_u32(16)
            .ok_or_else(|| self.fail("Truncated stream reading object ID"))
    }

    pub(crate) fn advance_id(&mut self, id: u32, count: u32) -> Result<(), Error> {
        self.next_id = id
            .checked_add(count)
            .ok_or_else(|| self.fail("Object ID overflow"))?;
        Ok(())
    }

    pub(crate) fn record(&mut self, expected: &[clsid::Guid]) -> Result<Object, Error> {
        self.read_object(expected, false, false)
    }

    pub(crate) fn optional(&mut self, expected: &[clsid::Guid]) -> Result<Object, Error> {
        self.read_object(expected, true, false)
    }

    pub(crate) fn embedded(&mut self, expected: &[clsid::Guid]) -> Result<Object, Error> {
        self.read_object(expected, false, true)
    }

    pub(crate) fn charge(&mut self, bytes: usize, height: usize) -> Result<(), Error> {
        self.expanded_bytes = self.expanded_bytes.saturating_add(bytes);
        if self.expanded_bytes > MAX_EXPANDED_BYTES {
            return Err(self.fail("Expanded object table exceeds supported size"));
        }
        if self.heights.len() + height > MAX_DEPTH {
            return Err(self.fail("Object nesting exceeds supported depth"));
        }
        if let Some(parent) = self.heights.last_mut() {
            *parent = (*parent).max(height + 1);
        }
        Ok(())
    }

    fn read_object(
        &mut self,
        expected: &[clsid::Guid],
        nullable: bool,
        embedded: bool,
    ) -> Result<Object, Error> {
        let start = self.offset;
        let guid = self.guid()?;
        if nullable && guid == clsid::NULL {
            return Ok(Object::Null);
        }
        let Some(spec) = clsid::lookup(&guid) else {
            return Err(self.error_at(
                start,
                format!("Unknown CLSID {}", clsid::format_guid(&guid)),
                true,
            ));
        };
        let old_context = self.context.replace((guid, spec.name, None));
        let result = self.object_body(start, guid, spec, embedded, expected.contains(&guid));
        self.context = old_context;
        result
    }

    fn object_body(
        &mut self,
        start: usize,
        guid: clsid::Guid,
        spec: &clsid::ClassSpec,
        embedded: bool,
        expected: bool,
    ) -> Result<Object, Error> {
        let id = if embedded { None } else { Some(self.u32()?) };
        if let Some(id) = id {
            if let Some(definition) = self.objects.get(&id) {
                if definition.guid != guid {
                    return Err(self.fail("Object reference CLSID differs from its original"));
                }
                if !expected {
                    return Err(self.unsupported("Unexpected object reference"));
                }
                let (value, size, height) =
                    (definition.value.clone(), definition.size, definition.height);
                self.charge(size, height)?;
                return Ok(value);
            }
            if id != self.next_id {
                return Err(self.fail(format!("Expected object ID {}, found {id}", self.next_id)));
            }
            self.advance_id(id, 1)?;
        }
        let version = if spec.width == 2 {
            u32::from(self.u16()?)
        } else {
            self.u32()?
        };
        self.context = Some((guid, spec.name, Some(version)));
        if !spec.versions.contains(&version) {
            return Err(self.error_at(start, "Unsupported IPersistStream version", true));
        }
        if !expected {
            return Err(self.error_at(start, "Unsupported object in this position", true));
        }
        if self.heights.len() >= MAX_DEPTH {
            return Err(self.fail("Object nesting exceeds supported depth"));
        }
        let previous = self.expanded_bytes;
        let body_start = self.offset;
        self.heights.push(1);
        let result = self.decode(guid, version);
        let height = self.heights.pop().unwrap_or(1);
        let value = result?;
        let own_size = 64 + self.offset.saturating_sub(body_start);
        self.charge(own_size, height)?;
        if let Some(id) = id {
            self.objects.insert(
                id,
                Definition {
                    guid,
                    value: value.clone(),
                    size: self.expanded_bytes - previous,
                    height,
                },
            );
        }
        Ok(value)
    }
}

macro_rules! into_object {
    ($reader:expr, $value:expr, $variant:ident) => {
        match $value {
            Object::$variant(value) => value,
            _ => {
                return Err($reader.fail(concat!(
                    "Unexpected object value, expected ",
                    stringify!($variant)
                )))
            }
        }
    };
}
pub(crate) use into_object;
