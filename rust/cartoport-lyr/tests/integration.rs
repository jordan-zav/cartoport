use cartoport_lyr::{
    cfb::{CompoundFile, MAGIC},
    clsid::{self as g, Guid},
    model::{Color, ColorModel, Layer, Renderer, SymbolLayer},
    mxd::{GRAPHICS_GUID, MAP_GUID},
    parse_layer_stream, parse_lyr, parse_mxd, parse_mxd_with_options, read_cfb_layer, Error,
};
use std::{path::PathBuf, sync::Arc};

const FREE: u32 = u32::MAX;
const END: u32 = FREE - 1;
const FAT: u32 = FREE - 2;
const DIFAT: u32 = FREE - 3;

#[derive(Default)]
struct Bytes(Vec<u8>);

impl Bytes {
    fn raw(&mut self, bytes: &[u8]) -> &mut Self {
        self.0.extend_from_slice(bytes);
        self
    }
    fn zeros(&mut self, count: usize) -> &mut Self {
        self.0.resize(self.0.len() + count, 0);
        self
    }
    fn u16(&mut self, value: u16) -> &mut Self {
        self.raw(&value.to_le_bytes())
    }
    fn u32(&mut self, value: u32) -> &mut Self {
        self.raw(&value.to_le_bytes())
    }
    fn u64(&mut self, value: u64) -> &mut Self {
        self.raw(&value.to_le_bytes())
    }
    fn f64(&mut self, value: f64) -> &mut Self {
        self.raw(&value.to_le_bytes())
    }
    fn text(&mut self, text: &str) -> &mut Self {
        self.u32((text.encode_utf16().count() * 2 + 2) as u32);
        for word in text.encode_utf16() {
            self.u16(word);
        }
        self.u16(0)
    }
    fn header(&mut self, guid: Guid, id: u32, version: u32) -> &mut Self {
        self.raw(&guid).u32(id);
        if g::lookup(&guid).unwrap().width == 2 {
            self.u16(version as u16)
        } else {
            self.u32(version)
        }
    }
}

fn set_u16(bytes: &mut [u8], offset: usize, value: u16) {
    bytes[offset..offset + 2].copy_from_slice(&value.to_le_bytes());
}

fn set_u32(bytes: &mut [u8], offset: usize, value: u32) {
    bytes[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
}

fn directory(name: &str, kind: u8, start: u32, size: usize, child: u32) -> [u8; 128] {
    let mut entry = [0; 128];
    let words: Vec<_> = name.encode_utf16().chain([0]).collect();
    for (i, word) in words.iter().enumerate() {
        set_u16(&mut entry, 2 * i, *word);
    }
    set_u16(&mut entry, 64, (words.len() * 2) as u16);
    entry[66] = kind;
    entry[67] = 1;
    for (offset, value) in [
        (68, FREE),
        (72, FREE),
        (76, child),
        (116, start),
        (120, size as u32),
    ] {
        set_u32(&mut entry, offset, value);
    }
    entry
}

fn chained(table: &mut [u8], start: usize, count: usize) {
    for i in start..start + count {
        set_u32(
            table,
            4 * i,
            if i + 1 == start + count {
                END
            } else {
                i as u32 + 1
            },
        );
    }
}

fn compound(payload: &[u8], name: &str, major: u16) -> Vec<u8> {
    let shift = if major == 3 { 9 } else { 12 };
    let sector = 1 << shift;
    let mini = !payload.is_empty() && payload.len() < 4096;
    let mini_count = payload.len().div_ceil(64);
    let regular_count = payload.len().div_ceil(sector);
    let payload_id = if mini { 3 } else { 2 };
    let mut file = vec![0; (1 + payload_id + regular_count) * sector];
    file[..8].copy_from_slice(&MAGIC);
    for (offset, value) in [(24, 62), (26, major), (28, 0xfffe), (30, shift), (32, 6)] {
        set_u16(&mut file, offset, value);
    }
    file[76..512].fill(255);
    for (offset, value) in [
        (40, u32::from(major == 4)),
        (44, 1),
        (48, 1),
        (56, 4096),
        (60, if mini { 2 } else { END }),
        (64, u32::from(mini)),
        (68, END),
        (76, 0),
    ] {
        set_u32(&mut file, offset, value);
    }

    let fat = &mut file[sector..2 * sector];
    fat.fill(255);
    set_u32(fat, 0, FAT);
    set_u32(fat, 4, END);
    if mini {
        set_u32(fat, 8, END);
    }
    chained(fat, payload_id, regular_count);

    let root = directory(
        "Root Entry",
        5,
        if mini { 3 } else { END },
        if mini { 64 * mini_count } else { 0 },
        1,
    );
    let start = if payload.is_empty() {
        END
    } else if mini {
        0
    } else {
        2
    };
    let stream = directory(name, 2, start, payload.len(), FREE);
    file[2 * sector..2 * sector + 128].copy_from_slice(&root);
    file[2 * sector + 128..2 * sector + 256].copy_from_slice(&stream);
    if mini {
        let mini_fat = &mut file[3 * sector..4 * sector];
        mini_fat.fill(255);
        chained(mini_fat, 0, mini_count);
    }
    let offset = (1 + payload_id) * sector;
    file[offset..offset + payload.len()].copy_from_slice(payload);
    file
}

#[test]
fn cfb_v3_v4_regular_mini_and_empty() {
    for major in [3, 4] {
        for size in [0, 80, 4095, 4096, 5000] {
            let payload: Vec<_> = (0..size).map(|i| (i % 251) as u8).collect();
            let file = compound(&payload, "Layer", major);
            let file = CompoundFile::new(&file).unwrap();
            assert_eq!(file.read_stream("LaYeR").unwrap(), payload);
            assert_eq!(file.read_stream("Layer").unwrap(), payload);
            assert!(matches!(
                file.read_stream("Maps"),
                Err(Error::Format { .. })
            ));
        }
    }
}

#[test]
fn cfb_difat_and_corruption_guards() {
    let payload = vec![1; 5000];
    let mut file = compound(&payload, "Layer", 3);
    let difat_id = (file.len() / 512 - 1) as u32;
    set_u32(&mut file, 68, difat_id);
    set_u32(&mut file, 72, 1);
    set_u32(&mut file, 76, FREE);
    set_u32(&mut file, 512 + 4 * difat_id as usize, DIFAT);
    let mut difat = [255; 512];
    set_u32(&mut difat, 0, 0);
    set_u32(&mut difat, 508, END);
    file.extend_from_slice(&difat);
    assert_eq!(read_cfb_layer(&file).unwrap(), payload);
    let last_word = file.len() - 4;
    set_u32(&mut file, last_word, difat_id);
    assert!(matches!(read_cfb_layer(&file), Err(Error::Format { .. })));

    let clean = compound(&[1; 96], "Layer", 3);
    for (offset, value) in [
        (516, 1),
        (1536, 0),
        (1024 + 128 + 68, 1),
        (524, 999),
        (1024 + 116, 2),
    ] {
        let mut bad = clean.clone();
        set_u32(&mut bad, offset, value);
        assert!(
            matches!(read_cfb_layer(&bad), Err(Error::Format { .. })),
            "offset {offset}"
        );
    }
    let mut overlap = clean.clone();
    overlap[1280..1408].copy_from_slice(&directory("Other", 2, 0, 96, FREE));
    set_u32(&mut overlap, 1024 + 128 + 72, 2);
    assert!(read_cfb_layer(&overlap)
        .unwrap_err()
        .to_string()
        .contains("overlapping"));
    assert!(read_cfb_layer(&clean[..clean.len() - 1]).is_err());
}

#[test]
fn cfb_directory_depth_limit() {
    let sector = 4096;
    let mut file = compound(&[], "Layer", 4);
    file.resize(5 * sector, 0);
    set_u32(&mut file, 40, 3);
    chained(&mut file[sector..2 * sector], 1, 3);
    for id in 1..=64 {
        let at = 2 * sector + 128 * id;
        file[at..at + 128].copy_from_slice(&directory("Folder", 1, END, 0, id as u32 + 1));
    }
    let at = 2 * sector + 128 * 65;
    file[at..at + 128].copy_from_slice(&directory("Layer", 2, END, 0, FREE));
    assert!(read_cfb_layer(&file)
        .unwrap_err()
        .to_string()
        .contains("depth"));
}

fn lab(bytes: &mut Bytes, id: Option<u32>, lightness: f64, transparent: bool) {
    bytes.raw(&g::RGB_LAB);
    if let Some(id) = id {
        bytes.u32(id);
    }
    let flags = if transparent { [1, 255] } else { [0, 0] };
    bytes
        .u16(1)
        .u16(1)
        .zeros(1)
        .f64(lightness)
        .f64(0.0)
        .f64(0.0)
        .raw(&flags);
}

fn line(bytes: &mut Bytes, id: u32) {
    bytes.header(g::LINE, id, 1);
    lab(bytes, Some(id + 1), 50.0, false);
    bytes.f64(0.5).u32(0).zeros(8);
}

fn coordinate_system(bytes: &mut Bytes, id: u32, version: u32) {
    let wkt = b"PROJCS[synthetic]";
    let padding = match version {
        2 => 17,
        3 => 73,
        _ => 99,
    };
    bytes
        .header(g::COORDINATE_SYSTEM, id, version)
        .u32(wkt.len() as u32)
        .raw(wkt)
        .zeros(padding);
}

fn feature(version: u32, start: u32) -> Vec<u8> {
    feature_with(version, start, false, |b, id| {
        b.header(g::SIMPLE, id, if version == 34 { 3 } else { 2 });
        line(b, id + 1);
        b.header(g::LEGEND_GROUP, id + 3, 2)
            .zeros(4)
            .text("")
            .u32(0);
        if version == 34 {
            b.zeros(36);
        } else {
            b.zeros(18).text("Road \"A\"\n").zeros(4).text("");
        }
        (id + 4, g::LINE, id + 1)
    })
}

fn feature_with(
    version: u32,
    start: u32,
    labels: bool,
    renderer: impl FnOnce(&mut Bytes, u32) -> (u32, Guid, u32),
) -> Vec<u8> {
    let mut b = Bytes::default();
    let i = start;
    b.header(g::FEATURE_LAYER, i, version)
        .text("Feature")
        .text("Description")
        .u16(1)
        .u32(0)
        .header(g::SHAPEFILE_DATASET, i + 1, 2)
        .text("dataset")
        .zeros(6)
        .text("Shapefile Feature Class")
        .text("Shape")
        .zeros(10)
        .header(g::WORKSPACE, i + 2, 1)
        .text("workspace")
        .text("")
        .text("")
        .zeros(16)
        .raw(&[1])
        .raw(&g::PROPERTY_SET)
        .zeros(6);
    let (mut id, selection, selection_id) = renderer(&mut b, i + 3);
    if version == 34 {
        b.zeros(104);
    }
    b.raw(&g::DISPLAY_FIELD)
        .text("name")
        .f64(1000.0)
        .f64(50_000.0)
        .u16(1)
        .zeros(20)
        .text("name IS NOT NULL")
        .text("url")
        .zeros(4)
        .u32(1)
        .text("name");
    let field = if version == 17 {
        1
    } else if version >= 25 {
        3
    } else {
        2
    };
    b.header(g::FIELD_INFO, id, field)
        .zeros(if field == 1 { 2 } else { 4 })
        .text("Alias")
        .raw(&g::NULL)
        .zeros(if field == 3 { 6 } else { 0 });
    b.header(g::ANNOTATION, id + 1, 1).u32(u32::from(labels));
    id += 2;
    if labels {
        b.header(g::LABEL_ENGINE, id, 4)
            .text("[name]")
            .u16(1)
            .zeros(40)
            .text("Roads")
            .text("active = 1")
            .header(g::TEXT_OPTIONS, id + 1, 3);
        lab(&mut b, Some(id + 2), 50.0, false);
        b.zeros(46)
            .raw(&g::RGB_LAB)
            .u32(id + 2)
            .zeros(70)
            .raw(&g::TEXT_SYMBOL)
            .raw(&g::NULL)
            .zeros(16)
            .text("")
            .f64(9.0)
            .zeros(12)
            .raw(&g::NULL)
            .header(g::FONT, id + 3, 1)
            .zeros(2)
            .u16(700)
            .zeros(4)
            .raw(&[5])
            .raw(b"Arial")
            .zeros(18)
            .header(g::OVERPOSTER, id + 4, 4)
            .zeros(18)
            .header(g::PLACEMENT, id + 5, 2)
            .zeros(32);
        id += 6;
    }
    b.header(g::TEMPLATES, id, 1)
        .zeros(76)
        .header(g::TEMPLATE, id + 1, 1)
        .zeros(76)
        .header(g::EDITOR_STATE, id + 2, 1)
        .zeros(56)
        .text("")
        .zeros(24)
        .f64(80.0)
        .raw(&selection)
        .u32(selection_id)
        .zeros(6)
        .header(g::PROJECTED_CRS, id + 3, 3)
        .zeros(36);
    coordinate_system(
        &mut b,
        id + 4,
        if version == 17 {
            2
        } else if version == 22 {
            3
        } else {
            6
        },
    );
    b.header(g::PRECISION, id + 5, 1)
        .raw(&[1])
        .raw(&g::LABEL_ENGINE)
        .u32(0);
    if version != 17 {
        b.text("").zeros(match version {
            22 => 24,
            23 => 26,
            25 => 64,
            _ => 204 + 18,
        });
    }
    b.0
}

fn group(version: u32, id: u32, children: &[Vec<u8>]) -> Vec<u8> {
    let mut b = Bytes::default();
    b.header(g::GROUP_LAYER, id, version)
        .text("Parent")
        .u16(1)
        .u16(0)
        .f64(1000.0)
        .f64(10_000.0)
        .u16(0)
        .u32(children.len() as u32);
    for child in children {
        if version == 12 {
            b.u64(child.len() as u64);
        }
        b.raw(child);
    }
    b.zeros(18)
        .f64(if version == 9 { -1.0 } else { 75.0 })
        .u32(0)
        .text("")
        .zeros(if version == 9 { 20 } else { 42 });
    b.0
}

#[test]
fn feature_versions_and_typed_json() {
    for version in [17, 22, 23, 25, 34] {
        let bytes = compound(&feature(version, 0), "Layer", 3);
        let doc = parse_lyr(&bytes).unwrap();
        assert_eq!(doc.version, Some(version));
        let Layer::Feature(layer) = doc.layer().unwrap() else {
            panic!("expected feature");
        };
        let props = &layer.properties;
        assert_eq!(props.opacity, 0.8);
        assert_eq!(props.scales.min_scale, 50_000.0);
        assert_eq!(props.scales.max_scale, 1000.0);
        assert_eq!(
            props.spatial_reference.as_ref().unwrap().wkt,
            "PROJCS[synthetic]"
        );
        assert_eq!(
            props.datasource.as_ref().unwrap().definition_query,
            "name IS NOT NULL"
        );
        assert_eq!(layer.fields[0].alias, "Alias");
        assert_eq!(layer.geometry_type, "line");
        assert!(!layer.labels_enabled);
        let Renderer::Simple(renderer) = &*layer.renderer else {
            panic!("expected simple");
        };
        let SymbolLayer::Line(line) = &*renderer.symbol.layers[0] else {
            panic!("expected line");
        };
        assert_eq!(line.color.rgba(), [119, 119, 119, 255]);
        if version != 34 {
            assert!(doc.to_json().contains(r#"Road \"A\"\n"#));
        }
        assert_eq!(doc.to_json(), parse_lyr(&bytes).unwrap().to_json());
        assert!(doc.to_json().contains(r#""type":"line""#));
    }
}

#[test]
fn layer_groups_bounds_and_back_references() {
    for version in [9, 12] {
        let child = feature(22, 1);
        let raw = group(version, 0, &[child.clone(), child[..20].to_vec()]);
        let doc = parse_layer_stream(&raw).unwrap();
        let Layer::Group(layer) = doc.layer().unwrap() else {
            panic!("expected group");
        };
        assert_eq!(
            layer.properties.opacity,
            if version == 9 { 1.0 } else { 0.75 }
        );
        assert!(Arc::ptr_eq(&layer.layers[0], &layer.layers[1]));
        assert!(parse_layer_stream(&raw[..raw.len() - 1]).is_err());
    }
    let mut children = group(9, 64, &[]);
    for id in (0..64).rev() {
        children = group(9, id, &[children]);
    }
    assert!(parse_layer_stream(&children)
        .unwrap_err()
        .to_string()
        .contains("depth"));
    let child = feature(17, 1);
    let mut wrong = child[..20].to_vec();
    wrong[..16].copy_from_slice(&g::GROUP_LAYER);
    let raw = group(12, 0, &[child, wrong]);
    assert!(parse_layer_stream(&raw)
        .unwrap_err()
        .to_string()
        .contains("CLSID differs"));
}

fn map_record(id: u32, graphics: u32, name: &str, layers: &[Vec<u8>]) -> Vec<u8> {
    let mut b = Bytes::default();
    b.raw(&MAP_GUID).u32(id).u16(51).text(name).u16(2).u32(0);
    coordinate_system(&mut b, id + 1, 6);
    b.u32(layers.len() as u32);
    for layer in layers {
        b.u16(2).u32(layer.len() as u32).u32(0).raw(layer);
    }
    b.u32(FREE)
        .raw(&GRAPHICS_GUID)
        .u32(graphics)
        .u16(6)
        .u32(1)
        .u32(0)
        .text("<Default>")
        .u32(0)
        .u32(1);
    b.0
}

fn maps(records: &[Vec<u8>]) -> Vec<u8> {
    let mut b = Bytes::default();
    b.u32(records.len() as u32);
    for record in records {
        b.raw(record);
    }
    compound(&b.0, "Maps", 3)
}

#[test]
fn mxd_multiple_maps_and_reference_identity() {
    let layer = feature(17, 32);
    let alias = layer[..20].to_vec();
    let bytes = maps(&[
        map_record(30, 47, "First", &[layer]),
        map_record(48, 50, "Second", &[alias]),
    ]);
    let doc = parse_mxd(&bytes).unwrap();
    assert_eq!(doc.version, Some(51));
    let Some([first, second]) = doc.layers.get(..) else {
        panic!("expected two maps");
    };
    let (Layer::Group(a), Layer::Group(b)) = (&**first, &**second) else {
        panic!("expected maps");
    };
    assert_eq!(a.properties.name, "First");
    assert_eq!(b.properties.name, "Second");
    assert!(Arc::ptr_eq(&a.layers[0], &b.layers[0]));
}

#[test]
fn mxd_lenient_skips_framed_damage_and_rolls_back() {
    let mut damaged = feature(17, 32);
    let discarded_reference = damaged[..20].to_vec();
    damaged.push(0);
    let mut unknown = vec![42; 16];
    unknown.extend_from_slice(&47_u32.to_le_bytes());
    let file = maps(&[map_record(
        30,
        63,
        "Map",
        &[damaged, discarded_reference, unknown, feature(17, 48)],
    )]);
    assert!(matches!(parse_mxd(&file), Err(Error::Unsupported { .. })));
    let doc = parse_mxd_with_options(&file, false).unwrap();
    assert_eq!(doc.warnings.len(), 3);
    assert!(doc.warnings[0].contains("Unrecognized framed layer tail"));
    assert!(doc.warnings[1].contains("Truncated stream"));
    assert!(doc.warnings[2].contains("Unknown CLSID"));
    let Layer::Group(map) = doc.layer().unwrap() else {
        panic!("expected map");
    };
    assert_eq!(map.layers.len(), 1);
    assert_eq!(map.layers[0].properties().name, "Feature");
}

#[test]
fn mxd_surround_and_inset() {
    let mut outer = map_record(30, 32, "Outer", &[]);
    outer.truncate(outer.len() - 8);
    let mut surround = Bytes::default();
    surround
        .raw(&MAP_GUID)
        .u32(30)
        .raw(&[0, 0, 1, 0, 0, 0, 0, 0, 0xf8, 0x7f]);
    outer.extend_from_slice(&surround.0);
    let mut without_inset = outer.clone();
    without_inset.extend_from_slice(&surround.0);
    without_inset.extend_from_slice(&[0, 0, 0, 0, 1, 0, 0, 0]);
    assert!(parse_mxd(&maps(&[without_inset])).is_ok());

    let mut inset = map_record(33, 35, "Inset", &[]);
    let mut reference = Bytes::default();
    reference
        .raw(&MAP_GUID)
        .u32(30)
        .zeros(52)
        .raw(&[1])
        .zeros(19)
        .u16(u16::MAX)
        .u32(10);
    for i in 1..=10 {
        reference.f64(f64::from(i));
    }
    reference
        .zeros(88)
        .raw(&[255, 255, 255, 255, 2, 0, 0, 0, 0, 0, 255, 255])
        .u32(10)
        .zeros(26)
        .u32(2)
        .zeros(18)
        .u16(0)
        .zeros(24);
    inset.extend_from_slice(&reference.0);
    outer.extend_from_slice(&inset);
    let doc = parse_mxd(&maps(&[outer])).unwrap();
    let Layer::Group(root) = doc.layer().unwrap() else {
        panic!("expected map");
    };
    assert_eq!(root.layers[0].properties().name, "Inset");
}

#[test]
fn malformed_and_unsupported_are_explicit() {
    let clean = feature(17, 0);
    for len in 0..clean.len() {
        assert!(
            parse_layer_stream(&clean[..len]).is_err(),
            "prefix length {len}"
        );
    }
    let mut bad = clean.clone();
    set_u16(&mut bad, 20, 99);
    assert!(matches!(
        parse_layer_stream(&bad),
        Err(Error::Unsupported { offset: 0, .. })
    ));
    set_u16(&mut bad, 20, 17);
    set_u32(&mut bad, 16, 1);
    assert!(matches!(
        parse_layer_stream(&bad),
        Err(Error::Format { .. })
    ));
    let mut map = map_record(0, 2, "Map", &[]);
    set_u16(&mut map, 20, 52);
    assert!(matches!(
        parse_mxd(&maps(&[map])),
        Err(Error::Unsupported { .. })
    ));
    assert_eq!(
        g::format_guid(&g::FILL),
        "7914E603-C892-11D0-8BB6-080009EE4E41"
    );
    assert_eq!(g::guid_for("fill"), Some(g::FILL));
}

#[test]
fn color_spaces_have_stable_srgb_conversion() {
    for (model, expected) in [
        (ColorModel::Rgb([1.0, 2.0, 3.0]), [1, 2, 3, 128]),
        (ColorModel::Lab([50.0, 0.0, 0.0]), [119, 119, 119, 128]),
        (
            ColorModel::Cmyk([8.0, 16.0, 0.0, 0.0]),
            [235, 214, 255, 128],
        ),
        (ColorModel::Hsv([-120.0, 100.0, 100.0]), [0, 0, 255, 128]),
        (ColorModel::Gray(50.0), [128, 128, 128, 128]),
    ] {
        assert_eq!(Color { model, alpha: 0.5 }.rgba(), expected);
    }
}

#[test]
fn optional_dev_sample_parity() {
    let directory = std::env::var_os("CARTOPORT_DEV_SAMPLES")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../samples/dev"));
    if !directory.is_dir() {
        eprintln!("Development sample parity skipped: directory absent");
        return;
    }
    let mut executed = 0;
    for entry in std::fs::read_dir(directory).unwrap() {
        let entry = entry.unwrap();
        if !entry.file_type().unwrap().is_file() {
            continue;
        }
        let path = entry.path();
        let extension = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or_default()
            .to_ascii_lowercase();
        let parse = match extension.as_str() {
            "lyr" => parse_lyr,
            "mxd" | "mxt" => parse_mxd,
            _ => continue,
        };
        let document = parse(&std::fs::read(&path).unwrap())
            .unwrap_or_else(|error| panic!("{}: {error}", path.display()));
        assert!(document.warnings.is_empty());
        executed += 1;
        let file = entry.file_name();
        match file.to_str().unwrap_or_default() {
            "BC_bedrock_strat_unit_colours.lyr" | "terranes.lyr" => {
                let Layer::Feature(layer) = document.layer().unwrap() else {
                    panic!("expected feature");
                };
                let Renderer::UniqueValue(renderer) = &*layer.renderer else {
                    panic!("expected unique");
                };
                let (name, count) = if file == "terranes.lyr" {
                    ("AK_terranes", 30)
                } else {
                    ("Geological Units", 2332)
                };
                assert_eq!(layer.properties.name, name);
                assert_eq!(renderer.classes.len(), count);
                if file == "terranes.lyr" {
                    assert_eq!(renderer.classes[0].values, [["YA"]]);
                    assert_eq!(layer.labels[0].expression, "[terrane]");
                }
            }
            "qm_amagtf.lyr" | "qm_cdeddem.lyr" => {
                let Layer::Raster(layer) = document.layer().unwrap() else {
                    panic!("expected raster");
                };
                if file == "qm_amagtf.lyr" {
                    assert_eq!(layer.properties.name, "Total field (grid)");
                    let Renderer::RasterClassify(renderer) = &*layer.renderer else {
                        panic!("expected classification");
                    };
                    assert_eq!(renderer.classes.len(), 14);
                    assert_eq!(renderer.classes[0].color.rgba(), [151, 48, 235, 255]);
                } else {
                    assert_eq!(layer.properties.name, "Digital Elevation Model (grid)");
                    let Renderer::RasterStretch(renderer) = &*layer.renderer else {
                        panic!("expected stretch");
                    };
                    assert_eq!((renderer.minimum, renderer.maximum), (134.0, 3259.0));
                    assert_eq!(renderer.ramp.as_ref().unwrap().stops().len(), 8);
                }
            }
            "GBC_QUEST.mxd" | "QUEST_Geophysics_2015_015.mxd" | "QUEST_InterpMap_2015_015.mxd" => {
                let expected: &[&str] = match file.to_str().unwrap() {
                    "GBC_QUEST.mxd" => &["QUEST"],
                    "QUEST_Geophysics_2015_015.mxd" => &["Layers"],
                    _ => &[
                        "Main",
                        " Mag RTP PG",
                        "Main",
                        "Grav IR",
                        "Layers",
                        " Mag RTP RD",
                        "Main",
                    ],
                };
                let names: Vec<_> = document
                    .layers
                    .iter()
                    .map(|layer| layer.properties().name.as_str())
                    .collect();
                assert_eq!(names, expected);
            }
            _ => {}
        }
    }
    if executed == 0 {
        eprintln!("Development sample parity skipped: no binary layer or map files");
    }
}

mod styles;
