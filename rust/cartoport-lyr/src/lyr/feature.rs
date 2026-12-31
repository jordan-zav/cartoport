use super::*;

impl BinaryStreamReader<'_> {
    pub(super) fn workspace(&mut self) -> Result<Object, Error> {
        let feature_dataset = std::mem::take(&mut self.feature_workspace);
        let path = self.text()?;
        if self.peek(6) == [2, 0, 0, 0, 0, 0] {
            self.skip(6)?;
            self.text()?;
        } else {
            self.text()?;
            self.text()?;
        }
        if self.at_guid(0, &g::SHAPEFILE_FACTORY) {
            self.record(&[g::SHAPEFILE_FACTORY])?;
            if self.u8()? != 1 {
                return Err(self.fail("Invalid property set marker"));
            }
            self.workspace_properties(&[g::PROPERTY_SET, g::FILEGDB_FACTORY], feature_dataset)?;
        } else {
            if self.read(16)? != [0; 16] || self.u8()? != 1 {
                return Err(self.unsupported("Unsupported workspace properties"));
            }
            self.workspace_properties(
                &[g::FILEGDB_FACTORY, g::RASTER_FACTORY, g::PROPERTY_SET],
                feature_dataset,
            )?;
        }
        Ok(Object::Text(Arc::new(path)))
    }

    fn workspace_properties(&mut self, kinds: &[Guid], feature_dataset: bool) -> Result<(), Error> {
        let property_set = self.at_guid(0, &g::PROPERTY_SET);
        self.embedded(kinds)?;
        if feature_dataset && property_set {
            self.skip(2)?;
        }
        Ok(())
    }

    fn workspace_path(&mut self, feature_dataset: bool) -> Result<String, Error> {
        let old = std::mem::replace(&mut self.feature_workspace, feature_dataset);
        let workspace = self.record(&[g::WORKSPACE]);
        self.feature_workspace = old;
        Ok((*into_object!(self, workspace?, Text)).clone())
    }

    pub(super) fn shapefile_factory(&mut self) -> Result<Object, Error> {
        for _ in 0..self.count(10)? {
            self.text()?;
            match self.u16()? {
                8 => {
                    self.text()?;
                }
                3 => {
                    self.i32()?;
                }
                _ => return Err(self.unsupported("Unsupported property variant")),
            }
        }
        Ok(Object::Unit)
    }

    pub(super) fn feature_dataset(&mut self, guid: Guid) -> Result<Object, Error> {
        if guid == g::FILEGDB_DATASET {
            self.skip(2)?;
        }
        let dataset = self.text()?;
        self.skip(6)?;
        let r#type = self.text()?;
        let geometry_field = self.text()?;
        self.skip(10)?;
        let workspace = self.workspace_path(true)?;
        Ok(Object::Source(Arc::new(DataSourceInfo {
            dataset,
            r#type,
            geometry_field,
            workspace,
            ..DataSourceInfo::default()
        })))
    }

    pub(super) fn table_name(&mut self) -> Result<Object, Error> {
        let dataset = self.text()?;
        self.text()?;
        let r#type = self.text()?;
        let workspace = self.workspace_path(false)?;
        Ok(Object::Source(Arc::new(DataSourceInfo {
            dataset,
            r#type,
            workspace,
            ..DataSourceInfo::default()
        })))
    }

    pub(super) fn memory_relationship_class(&mut self) -> Result<Object, Error> {
        for _ in 0..3 {
            self.text()?;
        }
        self.skip(12)?;
        for _ in 0..2 {
            self.record(&[g::SHAPEFILE_DATASET, g::FILEGDB_DATASET, g::TABLE_NAME])?;
        }
        for _ in 0..4 {
            self.text()?;
        }
        Ok(Object::Unit)
    }

    pub(super) fn feature_layer(&mut self, version: u32) -> Result<Object, Error> {
        let mut properties = LayerProperties::new(self.text()?);
        let description = self.text()?;
        properties.visibility = self.u16()? != 0;
        if self.u32()? != 0 {
            return Err(self.unsupported("Unsupported feature datasource flags"));
        }
        let mut datasource =
            (*required!(self, &[g::FILEGDB_DATASET, g::SHAPEFILE_DATASET], Source)).clone();
        let unique = self.at_guid(0, &g::UNIQUE);
        let renderer_version = self
            .peek(22)
            .get(20..22)
            .map_or(0, |v| u16::from_le_bytes([v[0], v[1]]));
        let mut renderer = required!(self, VECTOR_RENDERER, Renderer);
        if version == 34 {
            self.skip(104)?;
            if renderer_version != 3 {
                if let Some(name) = self.feature_color_ramp(renderer_version)? {
                    if let Renderer::UniqueValue(renderer) = Arc::make_mut(&mut renderer) {
                        renderer.random_ramp_name.clone_from(&name);
                    }
                }
            }
            if self.in_map
                && renderer_version == 8
                && self.peek(12) == [0; 12]
                && DISPLAY_FIELD.iter().any(|guid| self.at_guid(12, guid))
            {
                self.skip(12)?;
            }
        }
        let display_guid = self.guid()?;
        if display_guid != g::NULL && !DISPLAY_FIELD.contains(&display_guid) {
            return Err(self.unsupported(format!(
                "Unknown display field CLSID {}",
                g::format_guid(&display_guid)
            )));
        }
        let display_field = self.text()?;
        properties.scales = self.scales()?;
        let labels_visible = self.u16()? != 0;
        self.skip(20)?;
        datasource.definition_query = self.text()?;
        let hyperlink_field = self.text()?;
        properties.datasource = Some(datasource);
        self.skip(4)?;
        let mut fields = Vec::new();
        for _ in 0..self.count(26)? {
            let name = self.text()?;
            let field = required!(self, &[g::FIELD_INFO], Field);
            fields.push(FieldInfo {
                name,
                alias: field.0.clone(),
                version: field.1,
            });
        }
        let (labels, opacity, extended) =
            self.feature_annotation(version, unique, renderer_version)?;
        properties.opacity = opacity;
        let selection = required!(self, SYMBOL, Symbol);
        self.skip(6)?;
        properties.spatial_reference =
            optional!(self, self.record(&[g::PROJECTED_CRS])?, Crs).map(|value| (*value).clone());
        let precision_id = self.u32_at_header()?;
        let precision_reference = self.objects.contains_key(&precision_id);
        self.record(&[g::PRECISION])?;
        let html_description = if extended {
            if !precision_reference {
                self.trailing_label(&g::EXTENDED_LABEL)?;
            }
            self.text()?;
            self.display_footer(true, renderer_version)?;
            String::new()
        } else if self.in_map && version == 34 {
            self.map_feature_footer(precision_reference)?
        } else if precision_reference {
            if version != 22 {
                return Err(self.unsupported("Unsupported precision reference footer"));
            }
            let description = self.text()?;
            self.skip(24)?;
            description
        } else {
            self.feature_footer(version, renderer_version)?
        };
        let labels_enabled = labels_visible && labels.iter().any(|label| label.enabled);
        Ok(Object::Layer(Arc::new(Layer::Feature(FeatureLayer {
            properties,
            geometry_type: selection.symbol_type().into(),
            renderer,
            labels,
            labels_enabled,
            display_field,
            hyperlink_field,
            fields,
            description,
            html_description,
            rotation_expression: String::new(),
            rotation_type: "Arithmetic".into(),
        }))))
    }

    fn feature_annotation(
        &mut self,
        version: u32,
        unique: bool,
        renderer_version: u16,
    ) -> Result<(Vec<LabelConfig>, f64, bool), Error> {
        if self.at_guid(0, &g::ANNOTATION) {
            let labels = required!(self, &[g::ANNOTATION], Labels);
            if version == 34 && self.at_guid(0, &g::TEMPLATE) {
                self.record(&[g::TEMPLATE])?;
                return Ok(((*labels).clone(), self.extended_feature_display()?, true));
            }
            let opacity = required!(self, &[g::TEMPLATES], Number);
            return Ok(((*labels).clone(), opacity, false));
        }
        if version == 34 && unique && renderer_version == 5 {
            self.skip(18)?;
            let mut opacity =
                optional!(self, self.record(&[g::EDITOR_STATE])?, Number).unwrap_or(1.0);
            if self.in_map && self.at_guid(20, &g::TEMPLATE_CATEGORIES) {
                self.skip(20)?;
                opacity = self.template_selection()?;
            }
            return Ok((Vec::new(), opacity, false));
        }
        self.expect_guid(&g::ANNOTATION)?;
        Err(self.unsupported("Unsupported annotation record"))
    }

    fn feature_color_ramp(&mut self, renderer_version: u16) -> Result<Option<Arc<String>>, Error> {
        if self.in_map {
            if DISPLAY_FIELD.iter().any(|guid| self.at_guid(0, guid)) {
                return Ok(None);
            }
            if self.at_guid(0, &g::MULTIPART) {
                self.record(&[g::MULTIPART])?;
                self.skip(2)?;
                return Ok(None);
            }
            if !self.at_guid(0, &g::NULL) {
                if self.at_guid(14, &g::NULL) || self.at_guid(14, &g::RANDOM_RAMP) {
                    self.skip(14)?;
                } else if self.at_guid(16, &g::RANDOM_RAMP) {
                    self.skip(16)?;
                }
            }
        }
        let ramp = optional!(self, self.optional(&[g::RANDOM_RAMP])?, Text);
        self.skip(if self.in_map && renderer_version == 8 {
            18
        } else {
            4
        })?;
        Ok(ramp)
    }

    fn trailing_label(&mut self, guid: &Guid) -> Result<(), Error> {
        if self.u8()? != 1 {
            return Err(self.fail("Invalid trailing label marker"));
        }
        self.expect_guid(guid)?;
        if self.u32()? != 0 {
            return Err(self.fail("Invalid trailing label identifier"));
        }
        Ok(())
    }

    fn map_feature_footer(&mut self, precision_reference: bool) -> Result<String, Error> {
        if !precision_reference {
            self.trailing_label(&g::LABEL_ENGINE)?;
        }
        let description = self.text()?;
        if let Some(start) = self.end.checked_sub(48).filter(|start| {
            *start >= self.offset + 4
                && self.data[*start - 4..*start] == [8, 0, 0, 0]
                && self.data[*start..].starts_with(&g::EXTENSION)
        }) {
            self.resume_objects(start)?;
            self.record(&[g::EXTENSION])?;
        } else if self.remaining() == 224 {
            self.skip(224)?;
        } else if self.at_guid(64, &g::DISPLAY_EXPRESSION) {
            self.skip(64)?;
            self.record(&[g::DISPLAY_EXPRESSION])?;
            self.skip(2)?;
            self.optional(&[g::POPUP_PROPERTIES])?;
            let mut tail = [0; 22];
            tail[0] = 8;
            if !self.peek(self.remaining()).ends_with(&tail) {
                return Err(self.unsupported("Unsupported map popup footer"));
            }
            self.skip(self.remaining())?;
        } else {
            return Err(self.unsupported("Unsupported map feature footer"));
        }
        Ok(description)
    }

    fn feature_footer(&mut self, version: u32, renderer_version: u16) -> Result<String, Error> {
        self.trailing_label(&g::LABEL_ENGINE)?;
        if version == 17 {
            return Ok(String::new());
        }
        let description = self.text()?;
        if version < 34 {
            self.skip(match version {
                22 => 24,
                23 => 26,
                _ => 64,
            })?;
            return Ok(description);
        }
        if !description.is_empty() {
            self.display_footer(false, renderer_version)?;
            return Ok(description);
        }
        self.skip(if renderer_version == 3 { 204 } else { 224 })?;
        if self.at_guid(0, &g::EXTENSION) {
            self.record(&[g::EXTENSION])?;
        } else if renderer_version == 3 {
            if self.remaining() != 18 || self.peek(18) != [0; 18] {
                self.expect_guid(&g::EXTENSION)?;
                return Err(self.unsupported("Unsupported feature extension"));
            }
            self.skip(18)?;
        }
        Ok(description)
    }

    fn display_footer(&mut self, extended: bool, renderer_version: u16) -> Result<(), Error> {
        self.skip(64)?;
        self.record(&[g::DISPLAY_EXPRESSION])?;
        self.skip(2)?;
        self.record(&[g::POPUP_PROPERTIES])?;
        self.skip(if extended || renderer_version == 5 {
            54
        } else {
            52
        })?;
        self.record(&[g::EXTENSION])?;
        Ok(())
    }

    pub(super) fn field_info(&mut self, version: u32) -> Result<Object, Error> {
        self.skip(if version == 1 { 2 } else { 4 })?;
        let alias = self.text()?;
        self.optional(&[g::NUMERIC_FORMAT])?;
        self.skip(match version {
            3 => 6,
            4 => 10,
            _ => 0,
        })?;
        Ok(Object::Field(Arc::new((alias, version))))
    }

    pub(super) fn editor_state(&mut self) -> Result<Object, Error> {
        self.skip(52)?;
        for _ in 0..self.count(20)? {
            self.record(&[g::MEMORY_RELATIONSHIP_CLASS])?;
        }
        self.text()?;
        self.skip(20)?;
        if self.u32()? != 0 {
            self.skip(8)?;
            return Ok(Object::Null);
        }
        Ok(Object::Number(self.opacity(true)?))
    }

    pub(super) fn template(&mut self) -> Result<Object, Error> {
        if self.peek(4) == [4, 0, 0, 0] {
            self.skip(74)?;
            self.expect_guid(&g::MAPLEX_TEMPLATE)?;
            if self.u32()? != self.next_id || self.u16()? != 3 {
                return Err(self.unsupported("Unsupported Maplex template header"));
            }
            self.skip(3090)?;
            self.advance_id(self.next_id, 4)?;
            self.record(&[g::EDITOR_STATE])?;
            return Ok(Object::Number(1.0));
        }
        self.skip(76)?;
        if self.at_guid(0, &g::POPUP_PROPERTIES) {
            self.record(&[g::POPUP_PROPERTIES])?;
        } else if let Some(size) = [0, 20, 68, 88]
            .into_iter()
            .find(|size| self.at_guid(*size, &g::EDITOR_STATE))
        {
            self.skip(size)?;
        }
        let opacity = optional!(self, self.record(&[g::EDITOR_STATE])?, Number).unwrap_or(1.0);
        if self.in_map && self.at_guid(20, &g::TEMPLATE_CATEGORIES) {
            self.skip(20)?;
        }
        if self.at_guid(0, &g::TEMPLATE_CATEGORIES) {
            return Ok(Object::Number(self.template_selection()?));
        }
        if self.at_guid(0, &g::SERVER_EXTENSION) {
            self.embedded(&[g::SERVER_EXTENSION])?;
            return Ok(Object::Number(self.opacity(false)?));
        }
        Ok(Object::Number(opacity))
    }

    fn extended_feature_display(&mut self) -> Result<f64, Error> {
        let guid = if self.at_guid(0, &g::DEFINITION_QUERIES) {
            g::DEFINITION_QUERIES
        } else {
            g::TEMPLATE_CATEGORIES
        };
        self.expect_guid(&guid)?;
        let at = self
            .find(&g::SERVER_EXTENSION, self.end)
            .filter(|at| {
                *at >= self.offset + 9
                    && self.end - *at >= 38
                    && self.data[*at - 9..*at - 7] == [1, 0x44]
            })
            .ok_or_else(|| self.unsupported("Missing extended feature display record"))?;
        self.offset = at + 34;
        let id = self.u32()?;
        if id < self.next_id {
            return Err(self.fail("Invalid extension object ID sequence"));
        }
        self.next_id = id;
        self.offset = at - 8;
        self.layer_extension()?;
        self.opacity(false)
    }

    fn template_selection(&mut self) -> Result<f64, Error> {
        self.expect_guid(&g::TEMPLATE_CATEGORIES)?;
        let crs = self
            .find(&g::PROJECTED_CRS, self.end)
            .ok_or_else(|| self.fail("Missing template coordinate system"))?;
        let symbol = if self.in_map {
            let last = [g::FILL, g::LINE, g::SIMPLE_MARKER]
                .iter()
                .filter_map(|guid| self.find_last(guid, crs))
                .max();
            last.map(|at| {
                self.find_last(&g::FILL, at)
                    .filter(|fill| at - fill == 22)
                    .unwrap_or(at)
            })
        } else {
            self.find_last(&g::FILL, crs)
        };
        let symbol = symbol
            .filter(|at| *at >= self.offset + 8 && crs - at >= 20)
            .ok_or_else(|| self.fail("Missing template selection"))?;
        self.offset = symbol;
        let id = self.u32_at_header()?;
        if id < self.next_id {
            return Err(self.fail("Invalid template object ID sequence"));
        }
        self.next_id = id;
        self.offset = symbol - 8;
        self.opacity(true)
    }

    pub(super) fn annotation(&mut self) -> Result<Object, Error> {
        let mut labels = Vec::new();
        for _ in 0..self.count(22)? {
            labels.push((*required!(self, &[g::LABEL_ENGINE, g::EXTENDED_LABEL], Label)).clone());
        }
        Ok(Object::Labels(Arc::new(labels)))
    }

    pub(super) fn label_engine(&mut self, version: u32) -> Result<Object, Error> {
        let expression = self.text()?;
        let enabled = self.u16()? != 0;
        self.skip(40)?;
        let name = self.text()?;
        let r#where = self.text()?;
        let options = required!(self, &[g::TEXT_OPTIONS], TextOptions);
        if version == 11 {
            self.embedded(&[g::MAPLEX_SETTINGS])?;
            self.record(&[g::MAPLEX_PLACEMENT])?;
            self.record(&[g::LABEL_PROPERTIES])?;
        } else {
            if self.in_map && self.at_guid(0, &g::MAPLEX_SETTINGS) {
                self.embedded(&[g::MAPLEX_SETTINGS])?;
            }
            self.record(&[g::OVERPOSTER])?;
            if self.in_map && self.at_guid(0, &g::PLACEMENT) {
                self.record(&[g::PLACEMENT])?;
            }
        }
        let (color, font_family, size_pt, bold) = (*options).clone();
        Ok(Object::Label(Arc::new(LabelConfig {
            name,
            expression,
            enabled,
            font_family,
            size_pt,
            color,
            bold,
            r#where,
        })))
    }

    pub(super) fn text_options(&mut self, version: u32) -> Result<Object, Error> {
        let color = required!(self, COLOR, Color);
        self.skip(46)?;
        self.record(COLOR)?;
        self.skip(70)?;
        self.expect_guid(&g::TEXT_SYMBOL)?;
        self.optional(&[g::BALLOON_CALLOUT])?;
        let multi = self.at_guid(0, &g::MULTIFILL);
        if multi {
            self.record(&[g::MULTIFILL])?;
        } else {
            self.skip(16)?;
        }
        self.text()?;
        let size = self.f64()?;
        if multi {
            self.skip(28)?;
        } else {
            self.skip(12)?;
            self.optional(&[g::FILL])?;
        }
        let font = required!(self, &[g::FONT], Font);
        self.skip(if multi {
            2
        } else if version == 3 {
            18
        } else if self.in_map {
            2
        } else {
            20
        })?;
        Ok(Object::TextOptions(Arc::new((
            color,
            font.0.clone(),
            size,
            font.1,
        ))))
    }

    pub(super) fn font(&mut self) -> Result<Object, Error> {
        self.skip(2)?;
        let bold = self.u16()? >= 700;
        self.skip(4)?;
        let size = self.u8()? as usize;
        Ok(Object::Font(Arc::new((self.ascii(size)?, bold))))
    }

    pub(super) fn balloon_callout(&mut self) -> Result<Object, Error> {
        self.skip(4)?;
        self.doubles::<4>()?;
        self.optional(SYMBOL)?;
        self.optional(&[g::POINT_GEOMETRY])?;
        self.f64()?;
        Ok(Object::Unit)
    }
}
