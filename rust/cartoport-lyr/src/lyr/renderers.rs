use super::*;
use crate::stream::{LegendClass, LegendGroup};
use std::collections::BTreeMap;

const MAP_PREFIX: &[u8] = &[2, 0, 0, 0, 0, 0];

impl BinaryStreamReader<'_> {
    pub(super) fn legend_group(&mut self) -> Result<Object, Error> {
        self.skip(4)?;
        let heading = self.text()?;
        let mut entries = Vec::new();
        for _ in 0..self.count(22)? {
            entries.push(required!(self, &[g::LEGEND_CLASS], LegendClass));
        }
        Ok(Object::LegendGroup(Arc::new(LegendGroup {
            heading,
            entries,
        })))
    }

    pub(super) fn legend_class(&mut self, version: u32) -> Result<Object, Error> {
        let mut allowed = SYMBOL.to_vec();
        allowed.extend([g::RASTER_SWATCH, g::RASTER_RAMP]);
        let item = self.optional(&allowed)?;
        if self.in_map && self.peek(8) == [0, 0, 2, 0, 0, 0, 0, 0] {
            self.skip(8)?;
        } else if self.in_map && self.peek(6) == MAP_PREFIX {
            if let Some(size) = self.peek_u32(6) {
                if size >= 4 && size & 1 == 0 && size as usize <= self.remaining() - 10 {
                    self.skip(6)?;
                }
            }
        }
        let label = self.text()?;
        let description = self.text()?;
        self.skip(if version == 2 { 20 } else { 16 })?;
        Ok(Object::LegendClass(Arc::new(LegendClass {
            item,
            label,
            description,
        })))
    }

    pub(super) fn vector_renderer(&mut self, guid: Guid, version: u32) -> Result<Object, Error> {
        let renderer = match guid {
            g::SIMPLE => Renderer::Simple(self.simple(version)?),
            g::UNIQUE => Renderer::UniqueValue(self.unique(version)?),
            _ => Renderer::ClassBreaks(self.class_breaks(version)?),
        };
        Ok(Object::Renderer(Arc::new(renderer)))
    }

    fn legend_symbol(&self, item: &Object) -> Result<Symbol, Error> {
        match item {
            Object::Symbol(layer) => Ok(layer.clone().into()),
            _ => Err(self.unsupported("Missing or unsupported vector symbol")),
        }
    }

    fn simple(&mut self, version: u32) -> Result<SimpleRenderer, Error> {
        let mut symbol = optional!(self, self.optional(SYMBOL)?, Symbol);
        if version == 3 && self.peek(6) == MAP_PREFIX && self.at_guid(6, &g::LEGEND_GROUP) {
            self.skip(6)?;
        }
        let group = required!(self, &[g::LEGEND_GROUP], LegendGroup);
        let mut label = String::new();
        if version == 3 {
            self.skip(36)?;
        } else {
            self.skip(18)?;
            label = self.text()?;
            self.skip(4)?;
            self.text()?;
        }
        if symbol.is_none() {
            symbol = group.entries.iter().find_map(|entry| match &entry.item {
                Object::Symbol(layer) => Some(layer.clone()),
                _ => None,
            });
        }
        if label.is_empty() {
            if let Some(first) = group.entries.first() {
                label.clone_from(&first.label);
            }
        }
        let symbol = symbol
            .ok_or_else(|| self.fail("Missing simple renderer symbol"))?
            .into();
        Ok(SimpleRenderer { symbol, label })
    }

    fn unique(&mut self, version: u32) -> Result<UniqueValueRenderer, Error> {
        let mut fields = Vec::new();
        let individually_padded = self.in_map && version == 5;
        for _ in 0..self.count(4)? {
            fields.push(self.text()?);
            if individually_padded {
                self.skip(3)?;
            }
        }
        if !individually_padded {
            self.skip(3)?;
        }
        let delimiter = self.text()?;
        let default_symbol = optional!(self, self.optional(SYMBOL)?, Symbol).map(Symbol::from);
        if self.in_map && self.at_guid(10, &g::LEGEND_GROUP) && self.read(6)? != MAP_PREFIX {
            return Err(self.unsupported("Unsupported unique renderer group header"));
        }
        let mut groups = Vec::new();
        for index in 0..self.count(22)? {
            if self.in_map {
                if index != 0 && self.peek(2) == [0, 0] && self.at_guid(2, &g::LEGEND_GROUP) {
                    self.skip(2)?;
                } else if self.peek(6) == MAP_PREFIX && self.at_guid(6, &g::LEGEND_GROUP) {
                    self.skip(6)?;
                }
            }
            groups.push(required!(self, &[g::LEGEND_GROUP], LegendGroup));
        }
        self.skip(if version == 5 { 18 } else { 16 })?;
        if self.in_map && self.peek(10) == [0, 0, 0, 0, 0, 0, 1, 0, 0, 0] {
            self.skip(6)?;
        } else if self.in_map && self.peek(4) == [0, 0, 1, 0] {
            self.skip(2)?;
        }
        let mut values = BTreeMap::<_, Vec<Vec<String>>>::new();
        for _ in 0..self.count(16)? {
            let value = self.text()?;
            let group = self.u32()? as usize;
            let index = self.u32()? as usize;
            self.skip(4)?;
            if groups
                .get(group)
                .and_then(|g| g.entries.get(index))
                .is_none()
            {
                return Err(self.fail("Unique value refers to a missing legend class"));
            }
            let keys = if fields.len() == 1 {
                vec![value]
            } else if !delimiter.is_empty() {
                value.split(&delimiter).map(str::to_owned).collect()
            } else {
                Vec::new()
            };
            if keys.is_empty() || keys.len() != fields.len() {
                return Err(self.fail("Invalid multipart unique-value key"));
            }
            values.entry((group, index)).or_default().push(keys);
        }
        let mut classes = Vec::new();
        for ((group, index), keys) in values {
            let group = &groups[group];
            let entry = &group.entries[index];
            self.charge(group.heading.len(), 0)?;
            classes.push(UniqueValueClass {
                values: keys,
                label: entry.label.clone(),
                symbol: self.legend_symbol(&entry.item)?,
                group: group.heading.clone(),
                description: entry.description.clone(),
            });
        }
        self.skip(2)?;
        let rotation_field = self.text()?;
        let rotation_type = self.u32()?;
        let expression_field = self.text()?;
        let ramp_name = self.text()?;
        let style_path = self.text()?;
        self.skip(2)?;
        let default_label = self.text()?;
        Ok(UniqueValueRenderer {
            fields,
            classes,
            default_symbol,
            default_label,
            ramp_name,
            rotation_field,
            rotation_type,
            expression_field,
            style_path,
            random_ramp_name: String::new(),
        })
    }

    fn class_breaks(&mut self, version: u32) -> Result<ClassBreaksRenderer, Error> {
        let field = self.text()?;
        let normalization_field = self.text()?;
        let count = self.count(16)?;
        let upper = self.number_array(count)?;
        let lower = self.number_array(count)?;
        let minimum = Some(self.f64()?);
        let legend = required!(self, &[g::LEGEND_GROUP], LegendGroup);
        if legend.entries.len() != count
            || legend
                .entries
                .iter()
                .any(|entry| matches!(entry.item, Object::Null))
        {
            return Err(self.fail("Classification breaks do not match legend"));
        }
        self.skip(if version == 8 { 21 } else { 19 })?;
        self.record(&[g::NUMERIC_FORMAT])?;
        self.skip(72)?;
        self.record(&[g::LEGEND_GROUP])?;
        if version == 8 {
            self.skip(2)?;
        }
        let exclusion_clause = self.text()?;
        self.skip(2)?;
        let mut classes = Vec::with_capacity(count);
        for (i, ((lower, upper), entry)) in lower
            .into_iter()
            .zip(upper)
            .zip(&legend.entries)
            .enumerate()
        {
            classes.push(ClassBreak {
                lower,
                upper,
                label: entry.label.clone(),
                symbol: self.legend_symbol(&entry.item)?,
                include_lower: i == 0,
                include_upper: true,
            });
        }
        Ok(ClassBreaksRenderer {
            field,
            classes,
            normalization_field,
            exclusion_clause,
            minimum,
        })
    }

    pub(super) fn number_array(&mut self, count: usize) -> Result<Vec<f64>, Error> {
        (0..count).map(|_| self.f64()).collect()
    }
}
