//! Read-only MS-CFB v3/v4 container reader.
use crate::Error;
use std::collections::{BTreeMap, BTreeSet, HashSet};

pub const MAGIC: [u8; 8] = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
const FREE: u32 = u32::MAX;
const END: u32 = FREE - 1;
const FAT: u32 = FREE - 2;
const DIFAT: u32 = FREE - 3;
const CUTOFF: usize = 4096;

#[derive(Clone, Debug)]
struct Entry {
    name: String,
    kind: u8,
    left: u32,
    right: u32,
    child: u32,
    start: u32,
    size: usize,
}

struct Stream {
    size: usize,
    sectors: Vec<u32>,
}

pub struct CompoundFile<'a> {
    data: &'a [u8],
    sector_size: usize,
    mini_stream: Vec<u8>,
    streams: BTreeMap<Vec<String>, Stream>,
}

fn invalid(message: &str, offset: usize) -> Error {
    Error::new("MS-CFB", offset, message, false)
}

// All callers supply a complete header, directory entry or sector.
fn u16_at(data: &[u8], offset: usize) -> u16 {
    u16::from_le_bytes([data[offset], data[offset + 1]])
}

fn u32_at(data: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes([
        data[offset],
        data[offset + 1],
        data[offset + 2],
        data[offset + 3],
    ])
}

fn words(data: &[u8]) -> impl Iterator<Item = u32> + '_ {
    data.as_chunks::<4>().0.iter().copied().map(u32::from_le_bytes)
}

fn chain(
    mut id: u32,
    table: &[u32],
    limit: usize,
    count: Option<usize>,
    claimed: &mut HashSet<u32>,
) -> Result<Vec<u32>, Error> {
    let mut sectors = Vec::new();
    while id != END {
        let index = id as usize;
        if index >= limit || index >= table.len() {
            return Err(invalid("Sector chain index out of range", index));
        }
        if !claimed.insert(id) {
            return Err(invalid("Cyclic or overlapping sector chain", index));
        }
        if count == Some(sectors.len()) {
            return Err(invalid("Sector chain exceeds declared length", index));
        }
        sectors.push(id);
        id = table[index];
    }
    if count.is_some_and(|count| count != sectors.len()) {
        return Err(invalid("Truncated sector chain", sectors.len()));
    }
    Ok(sectors)
}

impl<'a> CompoundFile<'a> {
    pub fn new(data: &'a [u8]) -> Result<Self, Error> {
        if data.len() < 512 || !data.starts_with(&MAGIC) {
            return Err(invalid("Missing or truncated compound file header", 0));
        }
        let major = u16_at(data, 26);
        let shift = u16_at(data, 30);
        if !matches!((major, shift), (3, 9) | (4, 12))
            || u16_at(data, 28) != 0xfffe
            || u16_at(data, 32) != 6
        {
            return Err(invalid(
                "Invalid major version, byte order or sector size",
                26,
            ));
        }
        let sector_size = 1usize << shift;
        if data.len() < sector_size || data.len() & (sector_size - 1) != 0 {
            return Err(invalid("Truncated sector", data.len()));
        }
        let limit = data.len() / sector_size - 1;
        let dirs = u32_at(data, 40) as usize;
        let fat_count = u32_at(data, 44) as usize;
        let difat_count = u32_at(data, 72) as usize;
        if u32_at(data, 56) != CUTOFF as u32
            || (major == 3 && dirs != 0)
            || fat_count == 0
            || fat_count > limit
            || difat_count > limit
        {
            return Err(invalid("Invalid directory, FAT or mini stream header", 40));
        }
        let mut file = Self {
            data,
            sector_size,
            mini_stream: Vec::new(),
            streams: BTreeMap::new(),
        };
        let mut fat_ids: Vec<_> = words(&data[76..512]).filter(|id| *id != FREE).collect();
        let mut claimed = HashSet::new();
        let mut difat = u32_at(data, 68);
        for _ in 0..difat_count {
            if !claimed.insert(difat) {
                return Err(invalid("DIFAT cycle", 68));
            }
            let sector = file.sector(difat)?;
            fat_ids.extend(words(&sector[..sector_size - 4]).filter(|id| *id != FREE));
            if fat_ids.len() > fat_count {
                return Err(invalid("Excess FAT entries", 44));
            }
            difat = u32_at(sector, sector_size - 4);
        }
        if difat != END || fat_ids.len() != fat_count {
            return Err(invalid("DIFAT or FAT count mismatch", 44));
        }

        let mut fat = Vec::new();
        for &id in &fat_ids {
            fat.extend(words(file.sector(id)?));
        }
        if fat.len() < limit {
            return Err(invalid("FAT does not cover all sectors", 44));
        }
        for &id in &claimed {
            if fat[id as usize] != DIFAT {
                return Err(invalid("Incorrect DIFAT allocation marker", id as usize));
            }
        }
        for id in fat_ids {
            if fat[id as usize] != FAT || !claimed.insert(id) {
                return Err(invalid(
                    "Duplicate, overlapping or incorrectly marked FAT sector",
                    id as usize,
                ));
            }
        }

        let directory = chain(
            u32_at(data, 48),
            &fat,
            limit,
            (major == 4).then_some(dirs),
            &mut claimed,
        )?;
        let mut entries = Vec::new();
        for id in directory {
            for raw in file.sector(id)?.as_chunks::<128>().0 {
                entries.push(Self::entry(raw, major, entries.len() * 128)?);
            }
        }
        let root = entries
            .first()
            .filter(|entry| entry.kind == 5)
            .ok_or_else(|| invalid("Missing root directory entry", 0))?;
        let mini_fat_sectors = chain(
            u32_at(data, 60),
            &fat,
            limit,
            Some(u32_at(data, 64) as usize),
            &mut claimed,
        )?;
        let mut mini_fat = Vec::new();
        for id in mini_fat_sectors {
            mini_fat.extend(words(file.sector(id)?));
        }
        let root_sectors = chain(
            root.start,
            &fat,
            limit,
            Some(root.size.div_ceil(sector_size)),
            &mut claimed,
        )?;
        for id in root_sectors {
            file.mini_stream.extend_from_slice(file.sector(id)?);
        }
        file.mini_stream.truncate(root.size);
        let mut mini_claimed = HashSet::new();
        for (path, entry) in Self::directory(&entries, root.child)? {
            let sectors = if entry.size >= CUTOFF {
                chain(
                    entry.start,
                    &fat,
                    limit,
                    Some(entry.size.div_ceil(sector_size)),
                    &mut claimed,
                )?
            } else {
                chain(
                    entry.start,
                    &mini_fat,
                    file.mini_stream.len() / 64,
                    Some(entry.size.div_ceil(64)),
                    &mut mini_claimed,
                )?
            };
            file.streams.insert(
                path,
                Stream {
                    size: entry.size,
                    sectors,
                },
            );
        }
        Ok(file)
    }

    fn sector(&self, id: u32) -> Result<&'a [u8], Error> {
        let id = id as usize;
        if id >= self.data.len() / self.sector_size - 1 {
            return Err(invalid("Sector index out of range", id));
        }
        let start = (id + 1) * self.sector_size;
        Ok(&self.data[start..start + self.sector_size])
    }

    fn entry(raw: &[u8], major: u16, offset: usize) -> Result<Entry, Error> {
        let kind = raw[66];
        if kind == 0 {
            return Ok(Entry {
                name: String::new(),
                kind,
                left: FREE,
                right: FREE,
                child: FREE,
                start: END,
                size: 0,
            });
        }
        let length = u16_at(raw, 64) as usize;
        if !matches!(kind, 1..=2 | 5)
            || !(2..=64).contains(&length)
            || length & 1 != 0
            || raw[length - 2..length] != [0, 0]
        {
            return Err(invalid("Invalid directory entry", offset));
        }
        let name = crate::stream::decode_utf16(&raw[..length - 2])
            .filter(|name| !name.is_empty() && !name.contains('\0'))
            .ok_or_else(|| invalid("Invalid directory name", offset))?;
        let mut size = u64::from(u32_at(raw, 120));
        if major == 4 {
            size |= u64::from(u32_at(raw, 124)) << 32;
        }
        let size = usize::try_from(size)
            .map_err(|_| invalid("Directory size exceeds address space", offset))?;
        Ok(Entry {
            name,
            kind,
            left: u32_at(raw, 68),
            right: u32_at(raw, 72),
            child: u32_at(raw, 76),
            start: u32_at(raw, 116),
            size,
        })
    }

    fn directory(entries: &[Entry], child: u32) -> Result<BTreeMap<Vec<String>, &Entry>, Error> {
        let mut streams = BTreeMap::new();
        let mut seen = HashSet::from([0]);
        let mut names = BTreeSet::new();
        let mut pending = vec![(child, Vec::<String>::new())];
        while let Some((id, parent)) = pending.pop() {
            if id == FREE {
                continue;
            }
            let index = id as usize;
            let offset = index.saturating_mul(128);
            let entry = entries
                .get(index)
                .filter(|_| seen.insert(id))
                .ok_or_else(|| invalid("Invalid or cyclic directory tree", offset))?;
            if parent.len() >= 64 || !matches!(entry.kind, 1 | 2) {
                return Err(invalid(
                    "Invalid directory entry or excessive depth",
                    offset,
                ));
            }
            let mut path = parent.clone();
            path.push(entry.name.to_uppercase());
            if !names.insert(path.clone()) {
                return Err(invalid("Duplicate directory name", offset));
            }
            pending.push((entry.left, parent.clone()));
            pending.push((entry.right, parent));
            if entry.kind == 1 {
                pending.push((entry.child, path));
            } else if entry.child == FREE {
                streams.insert(path, entry);
            } else {
                return Err(invalid("Stream has directory children", offset));
            }
        }
        Ok(streams)
    }

    /// Read a slash-separated directory path using case-insensitive names.
    pub fn read_stream(&self, name: &str) -> Result<Vec<u8>, Error> {
        let key: Vec<_> = name.split('/').map(str::to_uppercase).collect();
        let stream = self
            .streams
            .get(&key)
            .ok_or_else(|| Error::new(name, 0, "Stream not found", false))?;
        let mut bytes = Vec::with_capacity(stream.size);
        for &id in &stream.sectors {
            let sector = if stream.size >= CUTOFF {
                self.sector(id)?
            } else {
                let start = id as usize * 64;
                &self.mini_stream[start..start + 64]
            };
            bytes.extend_from_slice(&sector[..sector.len().min(stream.size - bytes.len())]);
        }
        Ok(bytes)
    }
}
