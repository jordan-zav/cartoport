use super::*;

const FOOTER_PROPERTY: &[u8] = &[6, 0, 0, 0, 255, 255, 255, 255];
const RAMP_PROPERTY: &[u8] = &[7, 0, 0, 0, 255, 255, 255, 255];
const NODATA_PROPERTY: &[u8] = &[8, 0, 0, 0, 255, 255, 255, 255];
const STATISTICS_PROPERTY: &[u8] = &[17, 0, 0, 0, 255, 255, 255, 255];

impl BinaryStreamReader<'_> {
    pub(super) fn raster_dataset(&mut self, version: u32) -> Result<Object, Error> {
        let dataset = self.text()?;
        let connection_string = self.text()?;
        let r#type = self.text()?;
        self.skip(6)?;
        if version == 4 && self.at_guid(2, &g::WORKSPACE) {
            self.skip(2)?;
        }
        let workspace = required!(self, &[g::WORKSPACE], Text);
        if version == 4 {
            if self.u16()? != u16::MAX {
                return Err(self.unsupported("Unsupported raster dataset path marker"));
            }
            self.text()?;
        }
        let workspace = original_workspace(&connection_string)
            .unwrap_or(workspace.as_str())
            .to_owned();
        Ok(Object::Source(Arc::new(DataSourceInfo {
            r#type,
            workspace,
            dataset,
            connection_string,
            ..DataSourceInfo::default()
        })))
    }

    pub(super) fn raster_layer(&mut self, version: u32) -> Result<Object, Error> {
        let mut properties = LayerProperties::new(self.text()?);
        if version == 17 {
            self.text()?;
            self.skip(10)?;
        } else {
            self.skip(18)?;
        }
        properties.datasource = Some((*required!(self, &[g::RASTER_DATASET], Source)).clone());
        let mut renderer = required!(self, &[g::CLASSIFY, g::STRETCH, g::RASTER_RGB], Renderer);
        self.inline_property(FOOTER_PROPERTY, COLOR, "raster no-data footer")?;
        let nodata = into_object!(self, self.embedded(COLOR)?, Color);
        if version == 17 {
            properties.spatial_reference = self.map_raster_footer()?;
            Arc::make_mut(&mut renderer).set_nodata(nodata);
        } else {
            self.skip(70)?;
            self.f64()?;
            let extent: [f64; 4] = self.doubles()?;
            if extent[0] >= extent[2] || extent[1] >= extent[3] {
                return Err(self.fail("Invalid raster extent"));
            }
            self.skip(92)?;
            properties.extent = Some(extent);
        }
        Ok(Object::Layer(Arc::new(Layer::Raster(RasterLayer {
            properties,
            renderer,
        }))))
    }

    fn map_raster_footer(&mut self) -> Result<Option<SpatialReferenceInfo>, Error> {
        let Some(crs_at) = self.find(&g::PROJECTED_CRS, self.end) else {
            if self.peek(8) != [7, 0, 0, 0, 24, 0, 0, 0] || !matches!(self.remaining(), 367 | 451) {
                return Err(self.unsupported("Missing raster coordinate-system footer"));
            }
            self.skip(self.remaining())?;
            self.skipped_objects = true;
            return Ok(None);
        };
        for _ in 0..3 {
            let Some(at) = self.metadata_object(CRS, crs_at) else {
                break;
            };
            if crs_at - at < 20 {
                return Err(self.fail("Truncated raster coordinate-system record"));
            }
            self.offset = at;
            let id = self.u32_at_header()?;
            if id < self.next_id && !self.objects.contains_key(&id) {
                self.skip(20)?;
                continue;
            }
            self.resume_objects(at)?;
            self.record(CRS)?;
        }
        self.resume_objects(crs_at)?;
        let crs =
            optional!(self, self.record(&[g::PROJECTED_CRS])?, Crs).map(|value| (*value).clone());
        if self.at_guid(104, &g::STATISTICS) {
            self.skip(104)?;
            self.record(&[g::STATISTICS])?;
            while self.at_guid(0, &g::STATISTICS) || self.at_guid(16, &g::STATISTICS) {
                if !self.at_guid(0, &g::STATISTICS) {
                    self.skip(16)?;
                }
                self.record(&[g::STATISTICS])?;
            }
            if !matches!(self.remaining(), 0 | 16 | 20 | 36) {
                return Err(self.unsupported("Unsupported raster statistics tail"));
            }
        } else if !matches!(self.remaining(), 120 | 152 | 164) {
            return Err(self.unsupported("Unsupported raster display footer"));
        }
        self.skip(self.remaining())?;
        Ok(crs)
    }

    pub(super) fn raster_renderer(&mut self, guid: Guid, version: u32) -> Result<Object, Error> {
        let renderer = match guid {
            g::RASTER_RGB => Renderer::RasterRgb(self.raster_rgb()?),
            g::CLASSIFY => Renderer::RasterClassify(self.classify(version)?),
            _ => Renderer::RasterStretch(self.stretch(version)?),
        };
        Ok(Object::Renderer(Arc::new(renderer)))
    }

    fn raster_rgb(&mut self) -> Result<RasterRgbRenderer, Error> {
        if self.read(8)? != [255, 0, 255, 0, 0, 0, 0, 0] {
            return Err(self.unsupported("Unsupported RGB renderer header"));
        }
        let mut bands = [0; 3];
        for (index, band) in bands.iter_mut().enumerate() {
            if self.u32()? != index as u32 + 1 || self.u32()? != 4 {
                return Err(self.unsupported("Unsupported RGB channel property"));
            }
            *band = self
                .u32()?
                .checked_add(1)
                .ok_or_else(|| self.fail("RGB band index overflow"))?;
        }
        let [red_band, green_band, blue_band] = bands;
        Ok(RasterRgbRenderer {
            red_band,
            green_band,
            blue_band,
            nodata_color: None,
        })
    }

    fn classify(&mut self, version: u32) -> Result<RasterClassifyRenderer, Error> {
        self.text()?;
        self.text()?;
        if self.u8()? != 1 {
            return Err(self.unsupported("Unsupported raster ramp reference"));
        }
        self.expect_guid(&g::NAMED_RAMP)?;
        let ramp_name = self.text()?;
        if self.u32()? != 1 {
            return Err(self.unsupported("Unsupported raster legend group count"));
        }
        let legend = required!(self, &[g::LEGEND_GROUP], LegendGroup);
        if version == 5 {
            if let Some(pad) = [18, 16, 20].into_iter().find(|pad| {
                self.peek_u32(*pad)
                    .is_some_and(|count| count as usize == legend.entries.len() + 1)
            }) {
                self.skip(pad)?;
            }
        } else {
            self.skip(16)?;
        }
        let count = self.count(8)?;
        let breaks = self.number_array(count)?;
        if breaks.len() != legend.entries.len() + 1
            || breaks.windows(2).any(|pair| pair[0] > pair[1])
        {
            return Err(self.fail("Invalid raster classification breaks"));
        }
        self.skip(2)?;
        let old_context = self.raster_context;
        self.raster_context = true;
        let numeric = self.record(&[g::NUMERIC_FORMAT]);
        self.raster_context = old_context;
        numeric?;
        let nodata = required!(self, &[g::LEGEND_CLASS], LegendClass);
        self.record(&[g::HISTOGRAM])?;
        let nodata_color = optional!(self, nodata.item, Color);
        let mut classes = Vec::with_capacity(legend.entries.len());
        for (&value, entry) in breaks[1..].iter().zip(&legend.entries) {
            let color = into_object!(self, entry.item, Color);
            classes.push(RasterClass {
                value,
                color,
                label: entry.label.clone(),
            });
        }
        Ok(RasterClassifyRenderer {
            minimum: Some(breaks[0]),
            classes,
            band: 1,
            nodata_color,
            heading: legend.heading.clone(),
            ramp_name,
            thresholds_belong_to: "preceding".into(),
            overflow_color: None,
        })
    }

    pub(super) fn ramp_text(&mut self) -> Result<String, Error> {
        let count = self.u32()? as usize;
        let size = count
            .checked_add(1)
            .and_then(|n| n.checked_mul(2))
            .ok_or_else(|| self.fail("Ramp name length overflow"))?;
        self.terminated_text(size)
    }

    pub(super) fn color_ramp(&mut self, guid: Guid, version: u32) -> Result<Object, Error> {
        let name = self.ramp_text()?;
        let ramp = if guid == g::ALGORITHMIC {
            self.skip(4)?;
            let stops = vec![
                ColorStop {
                    offset: 0.0,
                    color: required!(self, COLOR, Color),
                },
                ColorStop {
                    offset: 1.0,
                    color: required!(self, COLOR, Color),
                },
            ];
            ColorRamp::Algorithmic(AlgorithmicRamp { name, stops })
        } else {
            ColorRamp::Multipart(self.multipart(version, name)?)
        };
        Ok(Object::Ramp(Arc::new(ramp)))
    }

    fn multipart(&mut self, version: u32, name: String) -> Result<MultipartRamp, Error> {
        let bounded_weights = std::mem::take(&mut self.bounded_weights);
        let mut parts = Vec::new();
        for _ in 0..self.count(22)? {
            parts.push(required!(self, &[g::ALGORITHMIC], Ramp));
        }
        if parts.is_empty() {
            return Err(self.fail("Empty multipart ramp"));
        }
        let weights = if version == 2 {
            let values = self.number_array(parts.len())?;
            if !bounded_weights {
                self.skip(2 * parts.len() - 2)?;
            }
            values
        } else {
            vec![1.0; parts.len()]
        };
        let total: f64 = weights.iter().sum();
        if weights.iter().any(|w| *w <= 0.0) || !total.is_finite() {
            return Err(self.fail("Invalid multipart ramp weights"));
        }
        let mut stops = vec![parts[0].stops()[0].clone()];
        let mut offset = 0.0;
        for (index, (part, weight)) in parts.iter().zip(weights).enumerate() {
            offset += weight / total;
            stops.push(ColorStop {
                offset: if index + 1 == parts.len() {
                    1.0
                } else {
                    offset
                },
                color: part.stops()[1].color,
            });
        }
        Ok(MultipartRamp { name, stops, parts })
    }

    fn inline_property(
        &mut self,
        marker: &[u8],
        kinds: &[Guid],
        description: &str,
    ) -> Result<(), Error> {
        while let Some(at) = self.find(marker, self.end) {
            self.offset = at + marker.len();
            if kinds.iter().any(|kind| self.at_guid(0, kind)) {
                return Ok(());
            }
        }
        Err(self.fail(format!("Missing {description} property")))
    }

    fn stretch(&mut self, version: u32) -> Result<RasterStretchRenderer, Error> {
        self.text()?;
        self.inline_property(RAMP_PROPERTY, RAMP, "stretch ramp")?;
        let (ramp, nodata, [minimum, maximum]) = if version == 9 {
            self.map_stretch()?
        } else {
            let ramp = into_object!(self, self.embedded(RAMP)?, Ramp);
            if self.read(8)? != NODATA_PROPERTY {
                return Err(self.fail("Missing stretch no-data property"));
            }
            let nodata = into_object!(self, self.embedded(COLOR)?, Color);
            if self.u32()? != 9 || self.u32()? != u32::MAX {
                return Err(self.fail("Missing stretch legend property"));
            }
            let legend = into_object!(self, self.embedded(&[g::LEGEND_GROUP])?, LegendGroup);
            if legend.entries.len() != 3 {
                return Err(
                    self.unsupported(format!("Unsupported stretch legend {}", legend.heading))
                );
            }
            self.skip(42)?;
            let range = self.doubles()?;
            self.skip(48)?;
            self.embedded(&[g::STATISTICS])?;
            (ramp, nodata, range)
        };
        if minimum >= maximum {
            return Err(self.fail("Invalid raster stretch range"));
        }
        Ok(RasterStretchRenderer {
            minimum,
            maximum,
            ramp: Some(ramp),
            band: 1,
            nodata_color: Some(nodata),
            inverted: false,
        })
    }

    fn map_stretch(&mut self) -> Result<(RampRef, Color, [f64; 2]), Error> {
        let start = self.offset;
        self.inline_property(NODATA_PROPERTY, COLOR, "stretch no-data")?;
        let color_at = self.offset;
        let outer = self.end;
        self.end = color_at - NODATA_PROPERTY.len();
        self.offset = start;
        let old = self.bounded_weights;
        self.bounded_weights = self.at_guid(0, &g::MULTIPART);
        let ramp = self.embedded(RAMP).and_then(|ramp| {
            if self.remaining() == 0 {
                Ok(ramp)
            } else {
                Err(self.unsupported("Unexpected stretch ramp tail"))
            }
        });
        self.bounded_weights = old;
        self.end = outer;
        self.offset = color_at;
        let ramp = into_object!(self, ramp?, Ramp);
        let nodata = into_object!(self, self.embedded(COLOR)?, Color);
        self.inline_property(STATISTICS_PROPERTY, &[g::STATISTICS], "stretch statistics")?;
        self.expect_guid(&g::STATISTICS)?;
        if self.u32()? != 5 {
            return Err(self.unsupported("Unsupported stretch statistics version"));
        }
        Ok((ramp, nodata, self.doubles()?))
    }

    pub(super) fn statistics(&mut self, version: u32) -> Result<Object, Error> {
        if version == 5 {
            self.skip(50)?;
            let count = self.count(8)?;
            self.skip(count * 8)?;
            self.skip(28)?;
        } else {
            self.skip(4)?;
            self.doubles::<6>()?;
        }
        Ok(Object::Unit)
    }
}

fn original_workspace(connection: &str) -> Option<&str> {
    // Match the source reader's case-sensitive Workspace property.
    for (index, _) in connection.match_indices("Workspace") {
        if let Some(value) = connection[index + "Workspace".len()..]
            .trim_start()
            .strip_prefix('=')
        {
            let value = value.split(';').next()?.trim();
            if !value.is_empty() {
                return Some(value);
            }
        }
    }
    None
}
