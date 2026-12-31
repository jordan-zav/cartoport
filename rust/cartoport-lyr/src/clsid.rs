//! Observed classes and version widths from the Cartoport clean-room registry.

pub type Guid = [u8; 16];
pub const NULL: Guid = [0; 16];

#[derive(Clone, Copy, Debug)]
pub struct ClassSpec {
    pub name: &'static str,
    pub versions: &'static [u32],
    pub width: u8,
}

const fn wire(guid: u128) -> Guid {
    let [a, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p] = guid.to_be_bytes();
    [d, c, b, a, f, e, h, g, i, j, k, l, m, n, o, p]
}

macro_rules! registry {
    ($($key:ident = $guid:literal, $name:literal, [$($version:literal),*], $width:literal;)+) => {
        $(pub const $key: Guid = wire($guid);)+

        pub static REGISTRY: &[(Guid, ClassSpec)] = &[
            $(($key, ClassSpec {
                name: $name,
                versions: &[$($version),*],
                width: $width,
            })),+
        ];
    };
}

registry! {
    HASH_LINE = 0x7914e5fc_c892_11d0_8bb6_080009ee4e41, "hash_line", [1], 2;
    LINE_FILL = 0x7914e606_c892_11d0_8bb6_080009ee4e41, "line_fill", [1], 2;
    MARKER_FILL = 0x7914e608_c892_11d0_8bb6_080009ee4e41, "marker_fill", [1], 2;
    GRADIENT_FILL = 0x7914e609_c892_11d0_8bb6_080009ee4e41, "gradient_fill", [1], 2;
    MEMORY_RELATIONSHIP_CLASS = 0x6dba211b_ebdb_11d3_9f84_00c04f6bc886, "memory_relationship_class", [1], 2;
    TABLE_NAME = 0x06783db1_e5ee_11d1_b0a2_0000f8780820, "table_name", [1], 2;
    RANDOM_RAMP = 0xbeb87094_c0b4_11d0_8379_080009b996cc, "random_ramp", [1], 2;
    DEFINITION_QUERIES = 0x10e996a7_f3f0_48dd_b0e4_c8920bc8c5c8, "definition_queries", [], 2;
    MAPLEX_TEMPLATE = 0x20664808_41c9_11d1_840a_08abc9ed731a, "maplex_template", [], 2;
    MAPLEX_SETTINGS = 0xd7099b91_e298_499e_9757_72bb39e55cf3, "maplex_settings", [0], 2;
    MAPLEX_PLACEMENT = 0xbb6721a2_d81a_45e3_7fef_884db2b2a905, "maplex_placement", [2], 2;
    LABEL_PROPERTIES = 0x20664808_41c9_11d1_880a_080009ec732a, "label_properties", [22], 2;
    EXTENDED_LABEL = 0x20664808_0d1c_11d2_a26f_080009b6f22b, "extended_label", [11], 2;
    TEMPLATE_CATEGORIES = 0xa0162e85_e170_4b10_a370_cee08d8d4b8c, "template_categories", [], 2;
    GROUP_LAYER = 0xedad6647_1810_11d1_86ae_0000f8751720, "group_layer", [9, 12], 2;
    SIMPLE = 0xf3435801_5779_11d0_98bf_00805f7ced21, "simple", [2, 3], 2;
    CLASS_BREAKS = 0xae5f7ea2_8b48_11d0_8356_080009b996cc, "class_breaks", [5, 8], 2;
    SIMPLE_MARKER = 0x7914e5fe_c892_11d0_8bb6_080009ee4e41, "simple_marker", [2], 2;
    MULTIMARKER = 0x7914e5ff_c892_11d0_8bb6_080009ee4e41, "multimarker", [2, 3], 2;
    CHARACTER_MARKER = 0x7914e600_c892_11d0_8bb6_080009ee4e41, "character_marker", [2, 4], 2;
    MULTILINE = 0x7914e5fa_c892_11d0_8bb6_080009ee4e41, "multiline", [1, 2], 2;
    CARTOGRAPHIC_LINE = 0x7914e5fb_c892_11d0_8bb6_080009ee4e41, "cartographic_line", [1], 2;
    MARKER_LINE = 0x7914e5fd_c892_11d0_8bb6_080009ee4e41, "marker_line", [2], 2;
    ARROW_MARKER = 0x88539431_e06e_11d1_b277_0000f878229e, "arrow_marker", [2], 2;
    LINE_PROPERTIES = 0x41093a71_cce1_11d0_bfaa_0080c7e24280, "line_properties", [1], 2;
    LINE_DECORATION = 0x533d88f5_0a1a_11d2_b27f_0000f878229e, "line_decoration", [1], 2;
    DECORATION_ELEMENT = 0x533d88f3_0a1a_11d2_b27f_0000f878229e, "decoration_element", [1], 2;
    DISPLAY_FIELD_SIMPLE = 0x4eab5691_8f9c_11d2_ab21_00c04fa334b3, "display_field_simple", [], 2;
    DISPLAY_FIELD_ALT = 0xf891fe57_e796_11d2_9f31_00c04f6bc709, "display_field_alt", [], 2;
    DISPLAY_FIELD_ALT3 = 0x68e95091_e60d_11d2_9f31_00c04f6bc709, "display_field_alt3", [], 2;
    DISPLAY_FIELD_ALT4 = 0x683c994f_a17b_11d1_8816_080009ec732a, "display_field_alt4", [], 2;
    DISPLAY_FIELD_ALT2 = 0x90c47e6f_a102_11d2_ab24_00c04fa334b3, "display_field_alt2", [], 2;
    SERVER_EXTENSION = 0xf7fd0ec9_f215_4e7f_b1f8_94ba0eb603b9, "server_extension", [1], 2;
    POPUP_PROPERTIES = 0xaa157207_e079_11d2_9f48_00c04f6bc6a5, "popup_properties", [2], 2;
    DISPLAY_EXPRESSION = 0xd75c6301_c05a_484c_a7bd_ae82e5e1fc75, "display_expression", [1], 2;
    FEATURE_LAYER = 0xe663a651_8aad_11d0_bec7_00805f7c4268, "feature_layer", [17, 22, 23, 25, 34], 2;
    RASTER_LAYER = 0xd02371c9_35f7_11d2_b1f2_00c04f8edeff, "raster_layer", [11, 17], 4;
    FILEGDB_DATASET = 0x75e10086_4226_42ac_afec_cbb9b748f847, "filegdb_dataset", [1], 4;
    SHAPEFILE_DATASET = 0x198846d0_ca42_11d1_aa7c_00c04fa33a15, "shapefile_dataset", [2], 2;
    RASTER_DATASET = 0x75bce6e2_8af5_478e_8892_fa45ca50af4d, "raster_dataset", [2, 4], 4;
    WORKSPACE = 0x5a350011_e371_11d1_aa82_00c04fa33a15, "workspace", [1], 2;
    FILEGDB_FACTORY = 0x71fe75f0_ea0c_4406_873e_b7d53748ae7e, "filegdb_factory", [1], 2;
    SHAPEFILE_FACTORY = 0x588e5a11_d09b_11d1_aa7c_00c04fa33a15, "shapefile_factory", [1], 2;
    RASTER_FACTORY = 0x4c91d963_3390_11d2_8d25_0000f8780535, "raster_factory", [0], 4;
    PROPERTY_SET = 0xa06adb96_d95c_11d1_aa81_00c04fa33a15, "property_set", [0], 4;
    UNIQUE = 0xc3346d29_b2bc_11d1_8817_080009ec732a, "unique", [2, 3, 5], 2;
    CLASSIFY = 0xce8b2f44_a027_11d2_aae7_00c04fa33416, "classify", [4, 5], 4;
    RASTER_RGB = 0x577f1870_7037_11d2_9f29_00c04f8ed1d7, "raster_rgb", [9], 4;
    STRETCH = 0xa301a3b2_74d7_11d2_9f29_00c04f8ed1d7, "stretch", [4, 9], 4;
    LEGEND_GROUP = 0x167c5ea2_af20_11d1_8817_080009ec732a, "legend_group", [2, 3], 2;
    LEGEND_CLASS = 0x167c5ea3_af20_11d1_8817_080009ec732a, "legend_class", [1, 2], 2;
    FILL = 0x7914e603_c892_11d0_8bb6_080009ee4e41, "fill", [1], 2;
    LINE = 0x7914e5f9_c892_11d0_8bb6_080009ee4e41, "line", [1], 2;
    MULTIFILL = 0x7914e604_c892_11d0_8bb6_080009ee4e41, "multifill", [1, 2], 2;
    RGB_LAB = 0x7ee9c496_d123_11d0_8383_080009b996cc, "rgb_lab", [1], 2;
    HSV_LAB = 0x7ee9c492_d123_11d0_8383_080009b996cc, "hsv_lab", [1], 2;
    CMYK = 0x7ee9c497_d123_11d0_8383_080009b996cc, "cmyk", [4], 2;
    GRAY = 0x7ee9c493_d123_11d0_8383_080009b996cc, "gray", [], 2;
    NAMED_RAMP = 0x62144bea_e05e_11d1_aaae_00c04fa334b3, "named_ramp", [], 2;
    MULTIPART = 0xbeb87099_c0b4_11d0_8379_080009b996cc, "multipart", [1, 2], 2;
    ALGORITHMIC = 0xbeb8709b_c0b4_11d0_8379_080009b996cc, "algorithmic", [1], 2;
    RASTER_RAMP = 0x40987040_204c_11d3_a3f2_0004ac1b1d86, "raster_ramp", [2], 2;
    RASTER_SWATCH = 0xb81f9ae0_026e_11d3_9c1f_00c04f5aa6ed, "raster_swatch", [1], 2;
    FIELD_INFO = 0xa2baae2d_969b_11d2_ae77_080009ec732a, "field_info", [1, 2, 3, 4], 2;
    NUMERIC_FORMAT = 0x7e4f4719_8e54_11d2_aad8_000000000000, "numeric_format", [1], 2;
    ANNOTATION = 0x1d5849f3_0d33_11d2_a26f_080009b6f22b, "annotation", [1, 2], 2;
    LABEL_ENGINE = 0x01004145_0d1c_11d2_a26f_080009b6f22b, "label_engine", [4, 7], 2;
    TEXT_OPTIONS = 0xb65a3e74_2993_11d1_9a43_0080c7ec5c96, "text_options", [3, 4], 2;
    BALLOON_CALLOUT = 0xc8d09ed2_4fbb_11d1_9a72_0080c7ec5c96, "balloon_callout", [1], 2;
    POINT_GEOMETRY = 0x00a5cb41_52da_11d0_a8f2_00608c85ede5, "point_geometry", [2], 2;
    TEXT_SYMBOL = 0xb65a3e76_2993_11d1_9a43_0080c7ec5c96, "text_symbol", [], 2;
    FONT = 0x0be35203_8f91_11ce_9de3_00aa004bb851, "font", [1], 2;
    OVERPOSTER = 0xee535289_41c9_11d1_880a_080009ec732a, "overposter", [4, 6], 2;
    PLACEMENT = 0x2442958c_d711_11d2_9f41_00c04f6bc6a5, "placement", [2], 2;
    TEMPLATES = 0x261a4377_d9d5_11d2_a806_cc9f870bcd5a, "templates", [1], 2;
    TEMPLATE = 0x261a4372_d9d5_11d2_a806_cc9f870bcd5a, "template", [1], 2;
    PROJECTED_CRS = 0x30707212_52d5_11d0_a8f2_00608c85ede5, "projected_crs", [3], 2;
    GEOGRAPHIC_CRS = 0xa6a87a80_1dd1_11b2_bf51_08002022f573, "geographic_crs", [7], 2;
    UNKNOWN_CRS = 0xb286c06b_0879_11d2_aaca_00c04fa33c20, "unknown_crs", [0, 3], 2;
    COORDINATE_SYSTEM = 0x2a626700_1dd2_11b2_bf51_08002022f573, "coordinate_system", [2, 3, 6], 2;
    PRECISION = 0x78ff7fa1_fb2f_11d1_94a2_080009eebecb, "precision", [1], 2;
    EXTENSION = 0x1b848b0f_5e87_4948_841a_86201facd925, "extension", [1], 2;
    EDITOR_STATE = 0xd5bb4b88_e0a1_11d2_9f4d_00c04f6bc78e, "editor_state", [1], 2;
    DISPLAY_FIELD = 0x683c994e_a17b_11d1_8816_080009ec732a, "display_field", [], 2;
    STATISTICS = 0xba3027c1_49ca_4788_8b5a_3a6b387de78c, "statistics", [1, 5], 2;
    HISTOGRAM = 0x9c81f1c7_792b_467e_ac80_069e4fdf4def, "histogram", [1], 4;
}

pub fn lookup(guid: &Guid) -> Option<&'static ClassSpec> {
    REGISTRY
        .iter()
        .find(|(key, _)| key == guid)
        .map(|(_, spec)| spec)
}

pub fn guid_for(name: &str) -> Option<Guid> {
    REGISTRY
        .iter()
        .find(|(_, spec)| spec.name == name)
        .map(|(guid, _)| *guid)
}

/// Display the mixed-endian wire GUID in canonical uppercase form.
pub fn format_guid(guid: &Guid) -> String {
    let [a, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p] = *guid;
    format!("{d:02X}{c:02X}{b:02X}{a:02X}-{f:02X}{e:02X}-{h:02X}{g:02X}-{i:02X}{j:02X}-{k:02X}{l:02X}{m:02X}{n:02X}{o:02X}{p:02X}")
}
