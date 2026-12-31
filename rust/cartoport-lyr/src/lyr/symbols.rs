use super::*;

const MARKER_STYLES: &[&str] = &["circle", "square", "cross", "x", "diamond"];
const FILL_STYLES: &[&str] = &[
    "solid",
    "no",
    "horizontal",
    "vertical",
    "f_diagonal",
    "b_diagonal",
    "cross",
    "diagonal_x",
];
const LINE_STYLES: &[&str] = &["solid", "dash", "dot", "dash dot", "dash dot dot", "no"];

impl BinaryStreamReader<'_> {
    pub(super) fn read_color(&mut self, guid: Guid) -> Result<Color, Error> {
        if guid == g::CMYK {
            self.skip(2)?;
            let raw = self.read(4)?;
            if raw.iter().any(|&v| v > 100) {
                return Err(self.fail("Invalid CMYK component"));
            }
            let model = ColorModel::Cmyk([raw[0], raw[1], raw[2], raw[3]].map(f64::from));
            let alpha = f64::from(self.u8()? == 0);
            self.skip(1)?;
            return Ok(Color { model, alpha });
        }
        if guid == g::GRAY {
            return Err(self.unsupported("Unobserved binary Gray color layout"));
        }
        self.skip(3)?;
        let values = self.doubles::<3>()?;
        if !(0.0..=100.0).contains(&values[0])
            || values[1..].iter().any(|x| !(-150.0..=150.0).contains(x))
        {
            return Err(self.fail("Lab color outside supported range"));
        }
        let flags = self.read(2)?;
        Ok(Color {
            model: ColorModel::Lab(values),
            alpha: f64::from(flags[0] == 0 || flags[1] != 255),
        })
    }

    fn style(&mut self, names: &[&str]) -> Result<String, Error> {
        let index = self.u32()? as usize;
        names
            .get(index)
            .map(|name| (*name).into())
            .ok_or_else(|| self.unsupported(format!("Unsupported symbol style {index}")))
    }

    pub(super) fn symbol_layer(&mut self, guid: Guid, version: u32) -> Result<SymbolLayer, Error> {
        match guid {
            g::LINE => self.simple_line(),
            g::FILL => self.simple_fill(),
            g::MULTIFILL | g::MULTIMARKER | g::MULTILINE => self.multilayer(guid, version),
            g::LINE_FILL => self.line_fill(),
            g::MARKER_FILL => self.marker_fill(),
            g::GRADIENT_FILL => self.gradient_fill(),
            g::SIMPLE_MARKER => self.simple_marker(),
            g::CHARACTER_MARKER => self.character_marker(version),
            g::ARROW_MARKER => self.arrow_marker(),
            g::CARTOGRAPHIC_LINE | g::HASH_LINE => self.cartographic_line(guid),
            g::MARKER_LINE => self.marker_line(),
            _ => Err(self.unsupported("Unsupported symbol layer")),
        }
    }

    fn simple_line(&mut self) -> Result<SymbolLayer, Error> {
        let color = required!(self, COLOR, Color);
        let width_pt = self.f64()?;
        let style = self.style(LINE_STYLES)?;
        self.skip(8)?;
        Ok(SymbolLayer::Line(Line {
            color,
            width_pt,
            style,
            dash_pattern_pt: Vec::new(),
            offset_pt: 0.0,
            decorations: Vec::new(),
        }))
    }

    fn simple_fill(&mut self) -> Result<SymbolLayer, Error> {
        let outline = optional!(self, self.optional(LINE)?, Symbol);
        let color = required!(self, COLOR, Color);
        self.skip(4)?;
        let style = self.style(FILL_STYLES)?;
        self.skip(4)?;
        Ok(SymbolLayer::Fill(Fill {
            color,
            outline,
            style,
        }))
    }

    fn multilayer(&mut self, guid: Guid, version: u32) -> Result<SymbolLayer, Error> {
        self.skip(8)?;
        let mut size_pt = None;
        let mut angle = 0.0;
        let mut offset_pt = [0.0; 2];
        let (symbol_type, layout) = match guid {
            g::MULTIFILL => {
                self.record(COLOR)?;
                ("fill", SYMBOL)
            }
            g::MULTIMARKER => {
                let [size, rotation, x, y] = self.doubles()?;
                size_pt = Some(size);
                angle = rotation;
                offset_pt = [x, y];
                self.record(COLOR)?;
                self.skip(12)?;
                self.optional(&[g::FILL])?;
                ("marker", MARKER)
            }
            _ => ("line", LINE),
        };
        let count = self.count(20)?;
        let mut layers = Vec::with_capacity(count);
        for _ in 0..count {
            layers.push(required!(self, layout, Symbol));
        }
        let tail = match guid {
            g::MULTIMARKER => 16 + 8 * count,
            _ if version == 1 => 8 * count,
            g::MULTIFILL => 14,
            _ if self.in_map => 14 * count,
            _ if count > 0 => 14,
            _ => 0,
        };
        self.skip(tail)?;
        Ok(SymbolLayer::MultiLayer(MultiLayer {
            layers,
            symbol_type: symbol_type.into(),
            size_pt,
            angle,
            offset_pt,
        }))
    }

    fn line_fill(&mut self) -> Result<SymbolLayer, Error> {
        let color = optional!(self, self.optional(COLOR)?, Color);
        let line = required!(self, LINE, Symbol);
        let outline = optional!(self, self.optional(LINE)?, Symbol);
        let [angle, offset_pt, separation_pt] = self.doubles()?;
        self.skip(8)?;
        Ok(SymbolLayer::LineFill(LineFill {
            line,
            angle,
            offset_pt,
            separation_pt,
            outline,
            color,
        }))
    }

    fn marker_fill(&mut self) -> Result<SymbolLayer, Error> {
        let style = self.style(&["grid", "random"])?;
        let offset_pt = self.doubles()?;
        let separation_pt = self.doubles()?;
        let color = optional!(self, self.optional(COLOR)?, Color);
        let marker = required!(self, MARKER, Symbol);
        let outline = optional!(self, self.optional(LINE)?, Symbol);
        self.skip(16)?;
        Ok(SymbolLayer::MarkerFill(MarkerFill {
            marker,
            style,
            offset_pt,
            separation_pt,
            outline,
            color,
        }))
    }

    fn gradient_fill(&mut self) -> Result<SymbolLayer, Error> {
        let ramp = required!(self, RAMP, Ramp);
        let color = optional!(self, self.optional(COLOR)?, Color);
        let outline = optional!(self, self.optional(LINE)?, Symbol);
        let percentage = self.f64()?;
        let intervals = self.u32()?;
        let angle = self.f64()?;
        let style = self.style(&["linear", "rectangular", "circular", "buffered"])?;
        self.skip(8)?;
        Ok(SymbolLayer::GradientFill(GradientFill {
            ramp,
            angle,
            percentage,
            intervals,
            style,
            outline,
            color,
        }))
    }

    fn simple_marker(&mut self) -> Result<SymbolLayer, Error> {
        let color = required!(self, COLOR, Color);
        let size_pt = self.f64()?;
        let shape = self.style(MARKER_STYLES)?;
        self.skip(4)?;
        let [angle, x, y] = self.doubles()?;
        self.skip(1)?;
        let outlined = self.u32()? != 0;
        let width_pt = self.f64()?;
        let stroke = required!(self, COLOR, Color);
        self.skip(2)?;
        let outline = outlined.then(|| Line {
            color: stroke,
            width_pt,
            style: "solid".into(),
            dash_pattern_pt: Vec::new(),
            offset_pt: 0.0,
            decorations: Vec::new(),
        });
        Ok(SymbolLayer::Marker(Marker {
            color,
            size_pt,
            shape,
            angle,
            outline,
            offset_pt: [x, y],
            width_pt: None,
        }))
    }

    fn character_marker(&mut self, version: u32) -> Result<SymbolLayer, Error> {
        let color = required!(self, COLOR, Color);
        let character = char::from_u32(self.u32()?)
            .ok_or_else(|| self.fail("Invalid character marker code point"))?;
        let [angle, size_pt, x, y, sx, sy] = self.doubles()?;
        if version == 4 {
            self.offset = self
                .find(&g::FONT, self.offset + self.remaining().min(128))
                .ok_or_else(|| self.unsupported("Missing character marker font"))?;
        }
        let font = required!(self, &[g::FONT], Font);
        if version == 2 {
            self.skip(10)?;
        } else if !self.at_guid(0, &g::CHARACTER_MARKER) {
            self.skip(6)?;
        }
        Ok(SymbolLayer::FontMarker(FontMarker {
            character: character.into(),
            font_family: font.0.clone(),
            font_style: if font.1 { "Bold" } else { "Regular" }.into(),
            color,
            size_pt,
            angle,
            offset_pt: [x, y],
            outline: None,
            scale: [sx, sy],
        }))
    }

    fn arrow_marker(&mut self) -> Result<SymbolLayer, Error> {
        let color = required!(self, COLOR, Color);
        let [size_pt, width, angle, x, y] = self.doubles()?;
        self.skip(14)?;
        Ok(SymbolLayer::Marker(Marker {
            color,
            size_pt,
            shape: "arrowhead".into(),
            angle,
            outline: None,
            offset_pt: [x, y],
            width_pt: Some(width),
        }))
    }

    fn cartographic_line(&mut self, guid: Guid) -> Result<SymbolLayer, Error> {
        let [angle, offset_pt, width_pt] = if guid == g::HASH_LINE {
            self.doubles()?
        } else {
            self.skip(8)?;
            let [width, offset] = self.doubles()?;
            [0.0, offset, width]
        };
        self.skip(1)?;
        let hash = if guid == g::HASH_LINE {
            Some((self.f64()?, required!(self, LINE, Symbol)))
        } else {
            None
        };
        let color = required!(self, COLOR, Color);
        let (dash_pattern_pt, decorations) = self.stroke_details()?;
        self.skip(25)?;
        let style = "solid".into();
        if let Some((hash_interval_pt, hash_symbol)) = hash {
            return Ok(SymbolLayer::HashLine(HashLine {
                color,
                width_pt,
                style,
                dash_pattern_pt,
                offset_pt,
                decorations,
                hash_angle: angle,
                hash_interval_pt,
                hash_symbol,
            }));
        }
        Ok(SymbolLayer::Line(Line {
            color,
            width_pt,
            style,
            dash_pattern_pt,
            offset_pt,
            decorations,
        }))
    }

    fn marker_line(&mut self) -> Result<SymbolLayer, Error> {
        self.skip(1)?;
        let interval_pt = self.f64()?;
        let marker = required!(self, MARKER, Symbol);
        let (pattern_pt, decorations) = self.stroke_details()?;
        self.skip(33)?;
        Ok(SymbolLayer::MarkerLine(MarkerLine {
            marker,
            interval_pt,
            pattern_pt,
            decorations,
            offset_along_line_pt: 0.0,
            offset_pt: 0.0,
            angle_to_line: true,
        }))
    }

    fn stroke_details(&mut self) -> Result<(Vec<f64>, Vec<LineDecoration>), Error> {
        let pattern = optional!(self, self.optional(&[g::LINE_PROPERTIES])?, Pattern);
        let decorations = optional!(self, self.optional(&[g::LINE_DECORATION])?, Decorations);
        Ok((
            pattern.map_or_else(Vec::new, |v| (*v).clone()),
            decorations.map_or_else(Vec::new, |v| (*v).clone()),
        ))
    }

    pub(super) fn line_design(&mut self, guid: Guid) -> Result<Object, Error> {
        match guid {
            g::LINE_PROPERTIES => {
                let interval = self.f64()?;
                let mut pattern = Vec::new();
                for _ in 0..2 * self.count(16)? {
                    let length = interval * self.f64()?;
                    if !length.is_finite() {
                        return Err(self.fail("Non-finite dash length"));
                    }
                    pattern.push(length);
                }
                Ok(Object::Pattern(Arc::new(pattern)))
            }
            g::LINE_DECORATION => {
                let mut decorations = Vec::new();
                for _ in 0..self.count(22)? {
                    decorations
                        .push((*required!(self, &[g::DECORATION_ELEMENT], Decoration)).clone());
                }
                Ok(Object::Decorations(Arc::new(decorations)))
            }
            _ => {
                self.skip(5)?;
                let marker = required!(self, MARKER, Symbol);
                let positions = (0..self.count(8)?)
                    .map(|_| self.f64())
                    .collect::<Result<_, _>>()?;
                Ok(Object::Decoration(Arc::new(LineDecoration {
                    marker,
                    positions,
                })))
            }
        }
    }
}
