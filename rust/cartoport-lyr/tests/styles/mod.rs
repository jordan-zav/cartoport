use super::*;

#[test]
fn unique_values_preserve_keys_and_label_metadata() {
    for version in [2, 3, 5] {
        let layer = feature_with(17, 0, true, |b, id| {
            b.header(g::UNIQUE, id, version)
                .u32(2)
                .text("zone")
                .text("rank")
                .zeros(3)
                .text("|")
                .raw(&g::NULL)
                .u32(1)
                .header(g::LEGEND_GROUP, id + 1, 2)
                .zeros(4)
                .text("Group")
                .u32(1)
                .header(g::LEGEND_CLASS, id + 2, 1);
            line(b, id + 3);
            b.text("One")
                .text("Legend description")
                .zeros(16)
                .zeros(if version == 5 { 18 } else { 16 })
                .u32(2)
                .text("A|1")
                .zeros(12)
                .text("B|2")
                .zeros(12)
                .zeros(2)
                .text("angle")
                .u32(1)
                .text("scale")
                .text("Ramp")
                .text("style")
                .zeros(2)
                .text("Other");
            (id + 5, g::LINE, id + 3)
        });
        let doc = parse_layer_stream(&layer).unwrap();
        let Layer::Feature(feature) = doc.layer().unwrap() else {
            panic!("expected feature");
        };
        let Renderer::UniqueValue(renderer) = &*feature.renderer else {
            panic!("expected unique");
        };
        assert_eq!(renderer.fields, ["zone", "rank"]);
        assert_eq!(renderer.classes[0].values, [["A", "1"], ["B", "2"]]);
        assert_eq!(renderer.classes[0].description, "Legend description");
        assert_eq!(renderer.classes[0].group, "Group");
        assert_eq!(renderer.default_label, "Other");
        assert!(feature.labels_enabled);
        let label = &feature.labels[0];
        assert_eq!(label.expression, "[name]");
        assert_eq!(label.font_family, "Arial");
        assert_eq!(label.size_pt, 9.0);
        assert_eq!(label.r#where, "active = 1");
        assert!(label.bold);
        assert!(doc.to_json().contains(r#""where":"active = 1""#));
    }
}

#[test]
fn class_breaks_preserve_lower_bound_ownership() {
    for version in [5, 8] {
        let layer = feature_with(17, 0, false, |b, id| {
            b.header(g::CLASS_BREAKS, id, version)
                .text("value")
                .text("area")
                .u32(2)
                .f64(10.0)
                .f64(20.0)
                .f64(0.0)
                .f64(10.0)
                .f64(0.0)
                .header(g::LEGEND_GROUP, id + 1, 2)
                .zeros(4)
                .text("Group")
                .u32(2)
                .header(g::LEGEND_CLASS, id + 2, 1);
            line(b, id + 3);
            b.text("Low")
                .text("")
                .zeros(16)
                .header(g::LEGEND_CLASS, id + 5, 1)
                .raw(&g::LINE)
                .u32(id + 3)
                .text("High")
                .text("")
                .zeros(16)
                .zeros(if version == 8 { 21 } else { 19 })
                .header(g::NUMERIC_FORMAT, id + 6, 1)
                .zeros(22)
                .zeros(72)
                .raw(&g::LEGEND_GROUP)
                .u32(id + 1);
            if version == 8 {
                b.zeros(2);
            }
            b.text("value <> 0").zeros(2);
            (id + 7, g::LINE, id + 3)
        });
        let doc = parse_layer_stream(&layer).unwrap();
        let Layer::Feature(feature) = doc.layer().unwrap() else {
            panic!("expected feature");
        };
        let Renderer::ClassBreaks(renderer) = &*feature.renderer else {
            panic!("expected class breaks");
        };
        assert_eq!(renderer.minimum, Some(0.0));
        assert_eq!(renderer.normalization_field, "area");
        assert_eq!(renderer.exclusion_clause, "value <> 0");
        assert_eq!(renderer.classes[1].label, "High");
        assert_eq!(renderer.classes[1].lower, 10.0);
        assert!(renderer.classes[0].include_lower);
        assert!(!renderer.classes[1].include_lower);
    }
}

fn raster(version: u32, write_renderer: impl FnOnce(&mut Bytes, u32) -> u32) -> Vec<u8> {
    let mut b = Bytes::default();
    b.header(g::RASTER_LAYER, 0, version).text("Raster");
    if version == 17 {
        b.text("Description").zeros(10);
    } else {
        b.zeros(18);
    }
    b.header(g::RASTER_DATASET, 1, if version == 17 { 4 } else { 2 })
        .text("grid")
        .text("Workspace = raster-folder; Name=grid")
        .text("Raster Dataset")
        .zeros(6);
    if version == 17 {
        b.zeros(2);
    }
    b.header(g::WORKSPACE, 2, 1)
        .text("workspace")
        .text("")
        .text("")
        .zeros(16)
        .raw(&[1])
        .raw(&g::RASTER_FACTORY)
        .zeros(10);
    if version == 17 {
        b.u16(u16::MAX).text("grid");
    }
    let id = write_renderer(&mut b, 3);
    b.u32(6).u32(FREE);
    lab(&mut b, None, 50.0, true);
    if version == 17 {
        b.header(g::PROJECTED_CRS, id, 3).zeros(36);
        coordinate_system(&mut b, id + 1, 6);
        b.zeros(120);
    } else {
        b.zeros(70)
            .f64(0.0)
            .f64(1.0)
            .f64(2.0)
            .f64(3.0)
            .f64(4.0)
            .zeros(92);
    }
    b.0
}

#[test]
fn classified_raster_intervals_extent_and_nodata() {
    for version in [4, 5] {
        let layer = raster(11, |b, id| {
            b.header(g::CLASSIFY, id, version)
                .text("")
                .text("")
                .raw(&[1])
                .raw(&g::NAMED_RAMP)
                .text("Ramp")
                .u32(1)
                .header(g::LEGEND_GROUP, id + 1, 2)
                .zeros(4)
                .text("Heading")
                .u32(1)
                .header(g::LEGEND_CLASS, id + 2, 1)
                .header(g::RASTER_SWATCH, id + 3, 1);
            lab(b, Some(id + 4), 50.0, false);
            b.zeros(12)
                .text("First")
                .text("")
                .zeros(16)
                .zeros(if version == 5 { 18 } else { 16 })
                .u32(2)
                .f64(-1.0)
                .f64(1.0)
                .zeros(2)
                .header(g::NUMERIC_FORMAT, id + 5, 1)
                .zeros(66)
                .header(g::LEGEND_CLASS, id + 6, 1)
                .header(g::RASTER_SWATCH, id + 7, 1);
            lab(b, Some(id + 8), 0.0, true);
            b.zeros(12)
                .text("NoData")
                .text("")
                .zeros(16)
                .header(g::HISTOGRAM, id + 9, 1)
                .u32(0);
            id + 10
        });
        let document = parse_lyr(&compound(&layer, "Layer", 4)).unwrap();
        let Layer::Raster(layer) = document.layer().unwrap() else {
            panic!("expected raster");
        };
        let Renderer::RasterClassify(renderer) = &*layer.renderer else {
            panic!("expected classify");
        };
        assert_eq!(layer.properties.extent, Some([1.0, 2.0, 3.0, 4.0]));
        assert_eq!(
            layer.properties.datasource.as_ref().unwrap().workspace,
            "raster-folder"
        );
        assert_eq!(renderer.minimum, Some(-1.0));
        assert_eq!(renderer.classes[0].value, 1.0);
        assert_eq!(renderer.classes[0].color.rgba(), [119, 119, 119, 255]);
        assert_eq!(renderer.nodata_color.unwrap().alpha, 0.0);
    }
}

fn ramp(b: &mut Bytes, id: u32) {
    b.raw(&g::ALGORITHMIC)
        .u16(1)
        .u32(4)
        .raw(&[82, 0, 97, 0, 109, 0, 112, 0, 0, 0])
        .zeros(4);
    lab(b, Some(id), 0.0, false);
    lab(b, Some(id + 1), 100.0, false);
}

#[test]
fn stretched_raster_versions_preserve_range_and_ramp() {
    for version in [4, 9] {
        let layer = raster(if version == 4 { 11 } else { 17 }, |b, id| {
            b.header(g::STRETCH, id, version).text("").u32(7).u32(FREE);
            ramp(b, id + 1);
            b.u32(8).u32(FREE);
            lab(b, None, 50.0, true);
            if version == 9 {
                b.u32(17)
                    .u32(FREE)
                    .raw(&g::STATISTICS)
                    .u32(5)
                    .f64(1.0)
                    .f64(10.0);
                return id + 3;
            }
            b.u32(9)
                .u32(FREE)
                .raw(&g::LEGEND_GROUP)
                .u16(2)
                .zeros(4)
                .text("")
                .u32(3);
            for i in 0..3 {
                b.header(g::LEGEND_CLASS, id + 3 + i, 1)
                    .raw(&g::NULL)
                    .text("Class")
                    .text("")
                    .zeros(16);
            }
            b.zeros(42)
                .f64(1.0)
                .f64(10.0)
                .zeros(48)
                .raw(&g::STATISTICS)
                .u16(1)
                .zeros(52);
            id + 6
        });
        let document = parse_layer_stream(&layer).unwrap();
        let Layer::Raster(layer) = document.layer().unwrap() else {
            panic!("expected raster");
        };
        let Renderer::RasterStretch(renderer) = &*layer.renderer else {
            panic!("expected stretch");
        };
        assert_eq!((renderer.minimum, renderer.maximum), (1.0, 10.0));
        assert_eq!(
            renderer.ramp.as_ref().unwrap().stops()[1].color.rgba(),
            [255; 4]
        );
    }
}

#[test]
fn rgb_raster_channels_and_no_data() {
    let layer = raster(17, |b, id| {
        b.header(g::RASTER_RGB, id, 9)
            .raw(&[255, 0, 255, 0, 0, 0, 0, 0]);
        for (i, band) in [2, 0, 1].into_iter().enumerate() {
            b.u32(i as u32 + 1).u32(4).u32(band);
        }
        id + 1
    });
    let document = parse_layer_stream(&layer).unwrap();
    let Layer::Raster(layer) = document.layer().unwrap() else {
        panic!("expected raster");
    };
    let Renderer::RasterRgb(renderer) = &*layer.renderer else {
        panic!("expected RGB");
    };
    assert_eq!(
        [renderer.red_band, renderer.green_band, renderer.blue_band],
        [3, 1, 2]
    );
    assert_eq!(renderer.nodata_color.unwrap().alpha, 0.0);
    assert_eq!(
        layer.properties.spatial_reference.as_ref().unwrap().wkt,
        "PROJCS[synthetic]"
    );
}

fn basic_marker(b: &mut Bytes, id: u32) {
    b.header(g::SIMPLE_MARKER, id, 2);
    lab(b, Some(id + 1), 50.0, false);
    b.f64(5.0)
        .u32(0)
        .zeros(4)
        .f64(15.0)
        .f64(1.0)
        .f64(2.0)
        .zeros(1)
        .u32(1)
        .f64(0.5)
        .raw(&g::RGB_LAB)
        .u32(id + 1)
        .zeros(2);
}

fn simple_fill(b: &mut Bytes, id: u32) {
    b.header(g::FILL, id, 1).raw(&g::NULL);
    lab(b, Some(id + 1), 50.0, false);
    b.zeros(4).u32(0).zeros(4);
}

fn advanced_symbol(b: &mut Bytes, id: u32, guid: Guid, version: u32) -> u32 {
    match guid {
        g::FILL => {
            simple_fill(b, id);
            id + 2
        }
        g::SIMPLE_MARKER => {
            basic_marker(b, id);
            id + 2
        }
        g::LINE => {
            line(b, id);
            id + 2
        }
        g::MULTILINE => {
            b.header(guid, id, version).zeros(8).u32(1);
            line(b, id + 1);
            b.zeros(if version == 1 { 8 } else { 14 });
            id + 3
        }
        g::MULTIFILL => {
            b.header(guid, id, version).zeros(8);
            lab(b, Some(id + 1), 50.0, false);
            b.u32(1);
            simple_fill(b, id + 2);
            b.zeros(if version == 1 { 8 } else { 14 });
            id + 4
        }
        g::MULTIMARKER => {
            b.header(guid, id, version)
                .zeros(8)
                .f64(6.0)
                .f64(1.0)
                .f64(2.0)
                .f64(3.0);
            lab(b, Some(id + 1), 50.0, false);
            b.zeros(12).raw(&g::NULL).u32(1);
            basic_marker(b, id + 2);
            b.zeros(24);
            id + 4
        }
        g::LINE_FILL => {
            b.header(guid, id, 1).raw(&g::NULL);
            line(b, id + 1);
            b.raw(&g::NULL).f64(45.0).f64(0.0).f64(5.0).zeros(8);
            id + 3
        }
        g::MARKER_FILL => {
            b.header(guid, id, 1).u32(0).zeros(32).raw(&g::NULL);
            basic_marker(b, id + 1);
            b.raw(&g::NULL).zeros(16);
            id + 3
        }
        g::GRADIENT_FILL => {
            b.header(guid, id, 1);
            b.header(g::ALGORITHMIC, id + 1, 1).u32(0).u16(0).zeros(4);
            lab(b, Some(id + 2), 0.0, false);
            lab(b, Some(id + 3), 100.0, false);
            b.raw(&g::NULL)
                .raw(&g::NULL)
                .f64(1.0)
                .u32(5)
                .f64(0.0)
                .u32(0)
                .zeros(8);
            id + 4
        }
        g::ARROW_MARKER => {
            b.header(guid, id, 2);
            lab(b, Some(id + 1), 50.0, false);
            b.f64(8.0).f64(3.0).zeros(24).zeros(14);
            id + 2
        }
        g::CHARACTER_MARKER => {
            b.header(guid, id, version);
            lab(b, Some(id + 1), 50.0, false);
            b.u32(65).f64(0.0).f64(8.0).zeros(16).f64(1.0).f64(1.0);
            if version == 4 {
                b.zeros(12);
            }
            b.header(g::FONT, id + 2, 1)
                .zeros(2)
                .u16(400)
                .zeros(4)
                .raw(&[5])
                .raw(b"Arial")
                .zeros(if version == 2 { 10 } else { 6 });
            id + 3
        }
        g::CARTOGRAPHIC_LINE | g::HASH_LINE => {
            b.header(guid, id, 1).f64(90.0).f64(1.5).f64(0.25).zeros(1);
            let color_id = if guid == g::HASH_LINE {
                b.f64(5.0);
                line(b, id + 1);
                id + 3
            } else {
                id + 1
            };
            lab(b, Some(color_id), 50.0, false);
            b.header(g::LINE_PROPERTIES, color_id + 1, 1)
                .f64(2.0)
                .u32(1)
                .f64(1.0)
                .f64(0.5);
            b.header(g::LINE_DECORATION, color_id + 2, 1)
                .u32(1)
                .header(g::DECORATION_ELEMENT, color_id + 3, 1)
                .zeros(5);
            basic_marker(b, color_id + 4);
            b.u32(1).f64(0.5).zeros(25);
            color_id + 6
        }
        g::MARKER_LINE => {
            b.header(guid, id, 2).zeros(1).f64(4.0);
            basic_marker(b, id + 1);
            b.raw(&g::NULL).raw(&g::NULL).zeros(33);
            id + 3
        }
        _ => unreachable!(),
    }
}

#[test]
fn binary_symbol_layers_and_versions() {
    for (guid, version, kind) in [
        (g::LINE, 1, "line"),
        (g::FILL, 1, "fill"),
        (g::LINE_FILL, 1, "line_fill"),
        (g::MARKER_FILL, 1, "marker_fill"),
        (g::GRADIENT_FILL, 1, "gradient_fill"),
        (g::MULTIFILL, 1, "multilayer"),
        (g::MULTIFILL, 2, "multilayer"),
        (g::MULTILINE, 1, "multilayer"),
        (g::MULTILINE, 2, "multilayer"),
        (g::MULTIMARKER, 2, "multilayer"),
        (g::MULTIMARKER, 3, "multilayer"),
        (g::SIMPLE_MARKER, 2, "marker"),
        (g::CHARACTER_MARKER, 2, "font_marker"),
        (g::CHARACTER_MARKER, 4, "font_marker"),
        (g::ARROW_MARKER, 2, "marker"),
        (g::CARTOGRAPHIC_LINE, 1, "line"),
        (g::HASH_LINE, 1, "hash_line"),
        (g::MARKER_LINE, 2, "marker_line"),
    ] {
        let layer = feature_with(17, 0, false, |b, id| {
            b.header(g::SIMPLE, id, 2);
            let next = advanced_symbol(b, id + 1, guid, version);
            b.header(g::LEGEND_GROUP, next, 2)
                .zeros(4)
                .text("")
                .u32(0)
                .zeros(18)
                .text("")
                .zeros(4)
                .text("");
            (next + 1, guid, id + 1)
        });
        let doc =
            parse_layer_stream(&layer).unwrap_or_else(|error| panic!("{version} {kind}: {error}"));
        assert!(doc.to_json().contains(&format!(r#""kind":"{kind}""#)));
    }
}
