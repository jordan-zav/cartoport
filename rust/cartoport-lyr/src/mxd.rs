//! Observed ArcMap v51 Maps stream, including framed layer recovery and insets.
use crate::{
    clsid::{self as g, Guid},
    model::{GroupLayer, Layer, LayerDocument, LayerProperties, LayerRef},
    stream::{into_object, BinaryStreamReader, Object, MAX_DEPTH, MAX_LAYERS},
    Error,
};
use std::{collections::BTreeSet, sync::Arc};

pub const MAP_GUID: Guid = [
    0x76, 0xaa, 0xbd, 0xe6, 0x35, 0x4d, 0xd0, 0x11, 0x98, 0xbe, 0, 0x80, 0x5f, 0x7c, 0xed, 0x21,
];
pub const GRAPHICS_GUID: Guid = [
    0x83, 0xbb, 0x46, 0x96, 0x12, 0x95, 0xd2, 0x11, 0xa2, 0xf6, 8, 0, 9, 0xb6, 0xf2, 0x2b,
];
const MAP_VERSION: u16 = 51;
const MAP_END: &[u8] = &[0, 0, 0, 0, 1, 0, 0, 0];
const INSET_DISPLAY: &[u8] = &[0, 0, 1, 0, 0, 0, 0, 0, 0xf8, 0x7f];

struct Maps<'a> {
    reader: BinaryStreamReader<'a>,
    map_ids: BTreeSet<u32>,
}

impl Maps<'_> {
    fn map(&mut self, depth: usize) -> Result<LayerRef, Error> {
        let reader = &mut self.reader;
        if depth >= MAX_DEPTH {
            return Err(reader.fail("Map nesting exceeds supported depth"));
        }
        let guid = reader.guid()?;
        let id = reader.u32()?;
        let version = reader.u16()?;
        if guid != MAP_GUID || version != MAP_VERSION {
            return Err(reader.unsupported(format!(
                "Unsupported Map object {} v{version}",
                g::format_guid(&guid)
            )));
        }
        if id < reader.next_id {
            return Err(reader.fail("Map definition is out of object ID order"));
        }
        self.map_ids.insert(id);
        reader.advance_id(id, 1)?;
        let mut properties = LayerProperties::new(reader.text()?);
        if reader.u16()? != 2 || reader.u32()? != 0 {
            return Err(reader.unsupported("Unsupported Map spatial-reference header"));
        }
        properties.spatial_reference =
            Some((*into_object!(reader, reader.record(&[g::COORDINATE_SYSTEM])?, Crs)).clone());
        let mut layers = Vec::new();
        for _ in 0..reader.count(30)? {
            let tag = reader.u16()?;
            let size = reader.u32()?;
            if tag != 2 || reader.u32()? != 0 {
                return Err(reader.unsupported("Unsupported Map layer envelope"));
            }
            if let Some(layer) = reader.framed_layer(size.into())? {
                layers.push(layer);
            }
        }
        if let Some(inset) = self.footer(id, depth)? {
            layers.push(inset);
        }
        Ok(Arc::new(Layer::Group(GroupLayer { properties, layers })))
    }

    fn footer(&mut self, map_id: u32, depth: usize) -> Result<Option<LayerRef>, Error> {
        let reader = &mut self.reader;
        if reader.u32()? != u32::MAX || reader.guid()? != GRAPHICS_GUID {
            return Err(reader.unsupported("Unsupported Map graphics footer"));
        }
        let id = reader.u32()?;
        if id < reader.next_id || reader.u16()? != 6 || reader.u32()? != 1 {
            return Err(reader.unsupported("Unsupported Map graphics header"));
        }
        reader.advance_id(id, 1)?;
        let mut saw_surround = false;
        loop {
            let Some(at) = self.reader.find(&MAP_GUID, self.reader.end) else {
                self.finish_graphics(self.reader.end)?;
                return Ok(None);
            };
            self.graphics_coordinate_systems(at)?;
            let ref_id = self
                .reader
                .peek_u32(at - self.reader.offset + 16)
                .ok_or_else(|| self.reader.fail("Truncated Map reference"))?;
            if ref_id == map_id {
                saw_surround = true;
                self.reader.offset = at;
                self.map_reference()?;
                if self.reader.read(INSET_DISPLAY.len())? != INSET_DISPLAY {
                    return Err(self.reader.unsupported("Unsupported inset display block"));
                }
                continue;
            }
            if self.reader.data[..at].ends_with(MAP_END) {
                self.finish_graphics(at)?;
                if self.map_ids.contains(&ref_id) {
                    if depth == 0 {
                        return Err(self
                            .reader
                            .unsupported("Unexpected Map reference after root Map"));
                    }
                    self.map_reference()?;
                    self.empty_display()?;
                    if self.reader.remaining() != 0 && !self.reader.at_guid(0, &MAP_GUID) {
                        return Err(self
                            .reader
                            .fail("Unexpected data after inset Map reference"));
                    }
                }
                return Ok(None);
            }
            if saw_surround {
                self.reader.offset = at;
                if self.map_ids.contains(&ref_id) {
                    self.map_reference()?;
                }
                return self.map(depth + 1).map(Some);
            }
            return Err(self
                .reader
                .unsupported("Unsupported Map graphics terminator"));
        }
    }

    fn graphics_coordinate_systems(&mut self, end: usize) -> Result<(), Error> {
        let reader = &mut self.reader;
        let (offset, outer) = (reader.offset, reader.end);
        reader.end = end;
        let result = Self::read_graphics_coordinate_systems(reader);
        reader.end = outer;
        reader.offset = offset;
        result
    }

    fn read_graphics_coordinate_systems(reader: &mut BinaryStreamReader<'_>) -> Result<(), Error> {
        while let Some(at) = reader.find(&g::COORDINATE_SYSTEM, reader.end) {
            reader.offset = at;
            let def = reader.peek_u32(16).is_some_and(|id| id >= reader.next_id);
            let header = reader.peek(30);
            if def && header.get(20..22) == Some(&[6, 0]) && header.get(26..30) == Some(b"PROJ") {
                reader.resume_objects(at)?;
                reader.record(&[g::COORDINATE_SYSTEM])?;
            } else {
                reader.skip(16)?;
            }
        }
        Ok(())
    }

    fn finish_graphics(&mut self, end: usize) -> Result<(), Error> {
        if !self.reader.data[self.reader.offset..end].ends_with(MAP_END) {
            return Err(self
                .reader
                .unsupported("Unsupported Map graphics terminator"));
        }
        self.reader.offset = end;
        Ok(())
    }

    fn map_reference(&mut self) -> Result<(), Error> {
        if self.reader.guid()? != MAP_GUID || !self.map_ids.contains(&self.reader.u32()?) {
            return Err(self.reader.fail("Invalid Map reference"));
        }
        Ok(())
    }

    fn empty_display(&mut self) -> Result<(), Error> {
        let reader = &mut self.reader;
        if reader.read(52)? != [0; 52]
            || reader.u8()? != 1
            || reader.read(19)? != [0; 19]
            || reader.u16()? != u16::MAX
        {
            return Err(reader.unsupported("Unsupported Map reference display header"));
        }
        if reader.count(8)? != 10 {
            return Err(reader.unsupported("Unsupported display scale count"));
        }
        let scales: [f64; 10] = reader.doubles()?;
        if scales[0] <= 0.0 || scales.windows(2).any(|pair| pair[0] > pair[1]) {
            return Err(reader.unsupported("Unsupported display scale list"));
        }
        if reader.read(88)? != [0; 88]
            || reader.read(12)? != [255, 255, 255, 255, 2, 0, 0, 0, 0, 0, 255, 255]
            || reader.u32()? != 10
            || reader.read(26)? != [0; 26]
            || reader.u32()? != 2
        {
            return Err(reader.unsupported("Unsupported Map reference display settings"));
        }
        if reader.read(18)? != [0; 18]
            || !matches!(reader.u16()?, 0 | u16::MAX)
            || reader.read(24)? != [0; 24]
        {
            return Err(reader.unsupported("Unsupported Map reference display tail"));
        }
        Ok(())
    }
}

/// Decode an already extracted Maps stream.
pub fn parse_maps_stream(data: &[u8], strict: bool) -> Result<LayerDocument, Error> {
    let mut reader = BinaryStreamReader::new(data, "Maps");
    reader.strict = strict;
    let count = reader.count(32)?;
    if count > MAX_LAYERS {
        return Err(reader.fail("Map count exceeds supported limit"));
    }
    let mut maps = Maps {
        reader,
        map_ids: BTreeSet::new(),
    };
    let layers = (0..count)
        .map(|_| maps.map(0))
        .collect::<Result<Vec<_>, _>>()?;
    if maps.reader.remaining() != 0 {
        return Err(maps.reader.unsupported("Unrecognized Maps stream tail"));
    }
    maps.reader.check_hierarchy(&layers)?;
    Ok(LayerDocument {
        layers,
        source_format: "mxd".into(),
        version: (count != 0).then_some(MAP_VERSION.into()),
        build: None,
        warnings: maps.reader.warnings,
    })
}
