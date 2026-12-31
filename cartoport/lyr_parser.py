"""Reader for the observed ArcGIS binary layer layouts."""

import re
from dataclasses import replace
from math import isfinite
from pathlib import Path

from . import models as m
from .cfb import CompoundFile
from .clsid import GUIDS, REGISTRY
from .exceptions import LyrError
from .stream import BinaryStreamReader

NULL_GUID = "00000000-0000-0000-0000-000000000000"
COLOR = ("rgb_lab", "hsv_lab", "cmyk", "gray")
MARKER = ("simple_marker", "multimarker", "character_marker", "arrow_marker")
LINE = ("line", "multiline", "cartographic_line", "marker_line", "hash_line")
SYMBOL = (
    "fill",
    "multifill",
    "line_fill",
    "marker_fill",
    "gradient_fill",
    *LINE,
    *MARKER,
)
MAX_DEPTH = 64
MAX_LAYERS = 10_000
LAYER = ("feature_layer", "raster_layer", "group_layer")
DISPLAY_FIELD = (
    "display_field",
    "display_field_simple",
    "display_field_alt",
    "display_field_alt2",
    "display_field_alt3",
    "display_field_alt4",
)
MARKER_STYLES = ("circle", "square", "cross", "x", "diamond")
FILL_STYLES = (
    "solid",
    "no",
    "horizontal",
    "vertical",
    "f_diagonal",
    "b_diagonal",
    "cross",
    "diagonal_x",
)
LINE_STYLES = ("solid", "dash", "dot", "dash dot", "dash dot dot", "no")


class LayerStream(BinaryStreamReader):
    def __init__(
        self, data, *, objects=None, start_id=0, stream_name="Layer", strict=True
    ):
        super().__init__(data, stream_name)
        if objects is not None:
            self.objects = objects
        self.next_id = start_id
        self.in_map = stream_name == "Maps"
        self.context_is_raster = False
        self.strict = strict
        self.warnings = []
        self.skipped_objects = False
        self.layer_depth = 0
        self.layer_count = 0

    def layer_record(self):
        self.layer_count += 1
        self.layer_depth += 1
        try:
            if self.layer_count > MAX_LAYERS or self.layer_depth > MAX_DEPTH:
                raise self.error("Layer hierarchy exceeds the supported size or depth")
            return self.record(*LAYER)
        finally:
            self.layer_depth -= 1

    def record(self, *expected, nullable=False, embedded=False, **layout):
        start = self.offset
        clsid = self.guid()
        if clsid == NULL_GUID and nullable:
            return None
        spec = REGISTRY.get(clsid)
        if spec is None:
            with self.object_context(clsid, None, "/".join(expected) or "object"):
                raise self.error("Unknown CLSID", offset=start, unsupported=True)
        obj_id = None if embedded else self.u32()
        with self.object_context(clsid, None, spec.name):
            if obj_id is not None:
                found, value = self.reference(clsid, obj_id)
                if found:
                    if expected and spec.name not in expected:
                        raise self.error(
                            "Unexpected object reference",
                            offset=start,
                            unsupported=True,
                        )
                    return value
            version = self.record_version(spec)
        with self.object_context(clsid, version, spec.name):
            if version not in spec.versions:
                raise self.error(
                    "Unsupported IPersistStream version", offset=start, unsupported=True
                )
            if expected and spec.name not in expected:
                raise self.error(
                    "Unsupported object in this position",
                    offset=start,
                    unsupported=True,
                )
            handler = getattr(self, spec.name, None)
            if handler is None:
                raise self.error(
                    "Unsupported object layout", offset=start, unsupported=True
                )
            value = handler(version, **layout)
            if obj_id is not None:
                self.objects[obj_id] = clsid, value
            return value

    def record_version(self, spec):
        # StdFont stores a byte version followed by a 16-bit character set.
        if spec.name == "font":
            return self.u8()
        return self.u16() if spec.width == 2 else self.u32()

    def metadata_object(self, *kinds, end=None):
        """Locate a numbered object after a known opaque metadata block."""
        end = self.end if end is None else end
        candidates = (self.data.find(GUIDS[kind], self.offset, end) for kind in kinds)
        return min((offset for offset in candidates if offset >= 0), default=-1)

    def resume_objects(self, offset):
        if offset < self.offset or offset + 20 > self.end:
            raise self.error("Missing object after metadata", unsupported=True)
        self.offset = offset
        object_id = int.from_bytes(self.peek(20)[16:], "little")
        if object_id not in self.objects:
            if object_id < self.next_id:
                raise self.error("Invalid metadata object ID")
            self.next_id = object_id

    def rgb_lab(self, version):
        self.skip(3)
        values = tuple(self.f64() for _ in range(3))
        if not (0 <= values[0] <= 100 and all(-150 <= c <= 150 for c in values[1:])):
            raise self.error("Lab color outside supported range")
        is_null, alpha_flag = self.unpack("2B")
        return m.Color("Lab", values, float(not (is_null and alpha_flag == 255)))

    hsv_lab = rgb_lab

    def cmyk(self, version):
        self.skip(2)
        values = self.unpack("4B")
        if max(values) > 100:
            raise self.error("Invalid CMYK component")
        is_null = self.u8()
        self.skip(1)
        return m.Color("CMYK", values, float(not is_null))

    def style(self, styles, *, fallback=None):
        index = self.u32()
        if index < len(styles):
            return styles[index]
        if fallback and index in fallback:
            value = fallback[index]
            self.warnings.append(
                f"Extended symbol style {index} approximated as {value}"
            )
            return value
        raise self.error(f"Unsupported symbol style {index}", unsupported=True)

    def line(self, version):
        line = m.Line(self.record(*COLOR), self.f64(), self.style(LINE_STYLES))
        self.skip(8)
        return line

    def fill(self, version):
        outline = self.record(*LINE, nullable=True)
        color = self.record(*COLOR)
        self.skip(4)
        style = self.style(FILL_STYLES, fallback={79: "solid"})
        self.skip(4)
        return m.Fill(color, outline, style)

    def multifill(self, version):
        self.skip(8)
        self.record(*COLOR)
        layers = tuple(self.record(*SYMBOL) for _ in range(self.count(20)))
        self.skip(8 * len(layers) if version == 1 else 14)
        return m.MultiLayer(layers, "fill")

    def line_fill(self, version):
        color = self.record(*COLOR, nullable=True)
        line = self.record(*LINE)
        outline = self.record(*LINE, nullable=True)
        angle, offset, separation = self.f64(), self.f64(), self.f64()
        self.skip(8)
        return m.LineFill(line, angle, offset, separation, outline, color)

    def marker_fill(self, version):
        style = self.style(("grid", "random"))
        offset = self.f64(), self.f64()
        separation = self.f64(), self.f64()
        color = self.record(*COLOR, nullable=True)
        marker = self.record(*MARKER)
        outline = self.record(*LINE, nullable=True)
        self.skip(16)
        return m.MarkerFill(marker, style, offset, separation, outline, color)

    def gradient_fill(self, version):
        ramp = self.record("algorithmic", "multipart")
        color = self.record(*COLOR, nullable=True)
        outline = self.record(*LINE, nullable=True)
        percentage, intervals, angle = self.f64(), self.u32(), self.f64()
        style = self.style(("linear", "rectangular", "circular", "buffered"))
        self.skip(8)
        return m.GradientFill(ramp, angle, percentage, intervals, style, outline, color)

    def simple_marker(self, version):
        color = self.record(*COLOR)
        size, style = self.f64(), self.style(MARKER_STYLES)
        self.skip(4)
        angle, x, y = (self.f64() for _ in range(3))
        self.skip(1)
        outlined, width = self.u32(), self.f64()
        outline = self.record(*COLOR)
        self.skip(2)
        return m.Marker(
            color,
            size,
            style,
            angle,
            m.Line(outline, width) if outlined else None,
            (x, y),
        )

    def multimarker(self, version):
        self.skip(8)
        size, angle, x, y = (self.f64() for _ in range(4))
        self.record(*COLOR)
        self.skip(12)
        self.record("fill", nullable=True)
        layers = tuple(self.record(*MARKER) for _ in range(self.count(20)))
        self.skip(16 + 8 * len(layers))
        return m.MultiLayer(layers, "marker", size, angle, (x, y))

    def character_marker(self, version):
        color = self.record(*COLOR)
        index = self.u32()
        if index > 0x10FFFF or 0xD800 <= index <= 0xDFFF:
            raise self.error("Invalid character marker code point")
        angle, size, x, y, sx, sy = (self.f64() for _ in range(6))
        if version == 4:
            start = self.offset
            font_at = self.data.find(GUIDS["font"], start, min(start + 128, self.end))
            if font_at < 0:
                raise self.error("Missing character marker font", unsupported=True)
            self.skip(font_at - start)
        font, bold = self.record("font")
        if version == 2:
            self.skip(10)
        elif self.peek(16) != GUIDS["character_marker"]:
            self.skip(6)
        return m.FontMarker(
            chr(index),
            font,
            "Bold" if bold else "Regular",
            color,
            size,
            angle,
            (x, y),
            scale=(sx, sy),
        )

    def arrow_marker(self, version):
        color = self.record(*COLOR)
        length, width, angle, x, y = (self.f64() for _ in range(5))
        self.skip(14)
        return m.Marker(
            color, length, "arrowhead", angle, offset_pt=(x, y), width_pt=width
        )

    def multiline(self, version):
        self.skip(8)
        layers = tuple(self.record(*LINE) for _ in range(self.count(20)))
        if version == 1:
            self.skip(8 * len(layers))
        elif self.in_map:
            self.skip(14 * len(layers))
        elif layers:
            self.skip(14)
        return m.MultiLayer(layers, "line")

    def cartographic_line(self, version):
        self.skip(8)
        width, offset = self.f64(), self.f64()
        self.skip(1)
        color = self.record(*COLOR)
        pattern = self.record("line_properties", nullable=True)
        decoration = self.record("line_decoration", nullable=True)
        self.skip(25)
        return m.Line(
            color,
            width,
            dash_pattern_pt=pattern or (),
            offset_pt=offset,
            decorations=decoration or (),
        )

    def hash_line(self, version):
        angle, offset, width = self.f64(), self.f64(), self.f64()
        self.skip(1)
        interval = self.f64()
        stroke = self.record(*LINE)
        color = self.record(*COLOR)
        pattern = self.record("line_properties", nullable=True)
        decoration = self.record("line_decoration", nullable=True)
        self.skip(25)
        return m.HashLine(
            color,
            width,
            dash_pattern_pt=pattern or (),
            offset_pt=offset,
            decorations=decoration or (),
            hash_angle=angle,
            hash_interval_pt=interval,
            hash_symbol=stroke,
        )

    def marker_line(self, version):
        self.skip(1)
        interval = self.f64()
        marker = self.record(*MARKER)
        pattern = self.record("line_properties", nullable=True)
        decoration = self.record("line_decoration", nullable=True)
        self.skip(33)
        return m.MarkerLine(marker, interval, pattern or (), decoration or ())

    def line_properties(self, version):
        interval = self.f64()
        return tuple(interval * self.f64() for _ in range(2 * self.count(16)))

    def line_decoration(self, version):
        return tuple(self.record("decoration_element") for _ in range(self.count(22)))

    def decoration_element(self, version):
        self.skip(5)
        marker = self.record(*MARKER)
        positions = tuple(self.f64() for _ in range(self.count(8)))
        return m.LineDecoration(marker, positions)

    def legend_group(self, version):
        self.skip(4)
        heading = self.text()
        classes = []
        for _ in range(self.count(22)):
            if self.peek(22) == bytes(2) + b"\xff" * 4 + GUIDS["legend_class"]:
                self.skip(6)
            classes.append(self.record("legend_class"))
        return heading, tuple(classes)

    def legend_class(self, version):
        symbol = self.record(*SYMBOL, "raster_swatch", "raster_ramp", nullable=True)
        self.legend_label_prefix()
        label = self.text()
        description = self.text()
        self.skip(20 if version == 2 else 16)
        return symbol, label, description

    def legend_label_prefix(self):
        # Some classes prepend 32-bit flags and tagged null fields to the label.
        pair = b"\x02" + bytes(5)
        if self.in_map:
            if self.peek(8) == bytes(2) + pair:
                self.skip(8)
            elif self.peek(10).startswith(pair):
                size = int.from_bytes(self.peek(10)[6:], "little")
                if 4 <= size <= self.remaining - 10 and not size % 2:
                    self.skip(6)
            return
        data = self.data
        end = self.end
        offset = self.offset
        if self.peek(2) == bytes(2):
            cursor = offset + 2
            while cursor + 4 <= end and data[cursor : cursor + 4] in (
                bytes(4),
                b"\x01" + bytes(3),
            ):
                cursor += 4
            start = cursor
            while cursor + 6 <= end and data[cursor : cursor + 6] == pair:
                cursor += 6
            if cursor - start >= 12 or (cursor > start > offset + 2):
                self.offset = cursor

    def unique(self, version):
        field_count = self.count(4)
        if self.in_map and version == 5:
            fields = []
            for _ in range(field_count):
                fields.append(self.text())
                self.skip(3)
            fields = tuple(fields)
        else:
            fields = tuple(self.text() for _ in range(field_count))
            self.skip(3)
        delimiter = self.text()
        default = self.record(*SYMBOL, nullable=True)
        if (
            self.in_map
            and self.peek(26)[10:26] == GUIDS["legend_group"]
            and self.read(6) != b"\x02" + bytes(5)
        ):
            raise self.error(
                "Unsupported unique renderer group header", unsupported=True
            )
        group_count = self.count(22)
        groups = []
        for index in range(group_count):
            header = self.peek(22)
            if index and header[:18] == bytes(2) + GUIDS["legend_group"]:
                self.skip(2)
            elif header[6:] == GUIDS["legend_group"] and header[:6] in (
                b"\x02" + bytes(5),
                bytes(2) + b"\x02" + bytes(3),
            ):
                self.skip(6)
            groups.append(self.record("legend_group"))
        self.skip(18 if version == 5 else 16)
        values = {}
        header = self.peek(14)
        extra_count = int.from_bytes(header[6:10], "little")
        first_size = int.from_bytes(header[10:], "little")
        if (
            self.in_map
            and header[:10] == bytes(6) + b"\x01" + bytes(3)
            or (
                version == 5
                and header[:6] == bytes(6)
                and 0 < extra_count <= (self.remaining - 10) // 16
                and 2 <= first_size <= self.remaining - 14
                and first_size % 2 == 0
            )
        ):
            self.skip(6)
        elif self.in_map and self.peek(4) == b"\0\0\x01\0":
            self.skip(2)
        for _ in range(self.count(16)):
            value = self.text()
            group, index = self.unpack("2I")
            self.skip(4)
            if group >= len(groups) or index >= len(groups[group][1]):
                raise self.error("Unique value refers to a missing legend class")
            row = (
                (value,)
                if len(fields) == 1
                else tuple(value.split(delimiter))
                if delimiter
                else ()
            )
            if len(row) != len(fields) or not row:
                raise self.error("Invalid multipart unique-value key")
            values.setdefault((group, index), []).append(row)
        classes = []
        for group_index, (heading, entries) in enumerate(groups):
            for index, (symbol, label, description) in enumerate(entries):
                keys = values.get((group_index, index))
                if keys:
                    classes.append(
                        m.UniqueValueClass(
                            tuple(keys),
                            label,
                            self.symbol(symbol),
                            heading,
                            description,
                        )
                    )
        self.skip(2)
        rotation_field = self.text()
        rotation_type = self.u32()
        expression_field, ramp_name, style_path = self.text(), self.text(), self.text()
        self.skip(2)
        return m.UniqueValueRenderer(
            fields,
            tuple(classes),
            self.symbol(default) if default else None,
            default_label=self.text(),
            ramp_name=ramp_name,
            rotation_field=rotation_field,
            rotation_type=rotation_type,
            expression_field=expression_field,
            style_path=style_path,
        )

    def symbol(self, layer):
        if isinstance(layer, m.MultiLayer):
            kind = layer.symbol_type
        elif isinstance(layer, (m.Line, m.MarkerLine)):
            kind = "line"
        elif isinstance(layer, (m.Marker, m.FontMarker)):
            kind = "marker"
        elif isinstance(layer, (m.Fill, m.LineFill, m.MarkerFill, m.GradientFill)):
            kind = "fill"
        else:
            raise self.error("Missing or unsupported vector symbol", unsupported=True)
        return m.Symbol(kind, (layer,))

    def simple(self, version):
        symbol = self.record(*SYMBOL, nullable=True)
        if version == 3 and self.peek(22) == b"\x02" + bytes(5) + GUIDS["legend_group"]:
            self.skip(6)
        _, entries = self.record("legend_group")
        if version == 3:
            self.skip(36)
            label = ""
        else:
            self.skip(18)
            label = self.text()
            self.skip(4)
            self.text()
        if symbol is None:
            symbol = next((entry[0] for entry in entries if entry[0] is not None), None)
        if symbol is None:
            raise self.error("Missing simple renderer symbol")
        return m.SimpleRenderer(
            self.symbol(symbol), label or (entries[0][1] if entries else "")
        )

    def class_breaks(self, version):
        field, normalization = self.text(), self.text()
        count = self.count(16)
        uppers = tuple(self.f64() for _ in range(count))
        lowers = tuple(self.f64() for _ in range(count))
        minimum = self.f64()
        _, entries = self.record("legend_group")
        if len(entries) != count or any(symbol is None for symbol, _, _ in entries):
            raise self.error("Classification breaks do not match legend")
        self.skip(21 if version == 8 else 19)
        self.record("numeric_format")
        self.skip(72)
        self.record("legend_group")
        if version == 8:
            self.skip(2)
        exclusion = self.text()
        self.skip(2)
        classes = tuple(
            m.ClassBreak(lo, hi, label, self.symbol(symbol), include_lower=index == 0)
            for index, (lo, hi, (symbol, label, _)) in enumerate(
                zip(lowers, uppers, entries)
            )
        )
        return m.ClassBreaksRenderer(field, classes, normalization, exclusion, minimum)

    def workspace(self, version, *, feature_dataset=False):
        path = self.text()
        if self.peek(6) == b"\x02" + bytes(5):
            self.skip(6)
            self.text()
        else:
            self.text()
            self.text()
        # File geodatabase and raster workspaces store a factory inline after
        # their absent property records. Shapefile persists a numbered object.
        if self.peek(16) == GUIDS["shapefile_factory"]:
            self.workspace_factory(feature_dataset=feature_dataset)
        else:
            flag = self.read(17)
            if flag != bytes(16) + b"\x01":
                raise self.error("Unsupported workspace properties", unsupported=True)
            self.workspace_properties(
                "filegdb_factory",
                "raster_factory",
                "property_set",
                feature_dataset=feature_dataset,
            )
        return path

    def filegdb_factory(self, version):
        self.skip(4)

    def enterprise_workspace_factory(self, version, *, feature_dataset):
        self.skip(4 if feature_dataset else 2)

    def shapefile_factory(self, version):
        for _ in range(self.count(10)):
            self.text()
            variant = self.u16()
            if variant == 8:
                self.text()
            elif variant == 3:
                self.i32()
            elif variant == 0x2011:  # VT_ARRAY | VT_UI1
                self.skip(self.u32())
            else:
                raise self.error("Unsupported property variant", unsupported=True)

    def workspace_factory(self, *, feature_dataset):
        self.record("shapefile_factory")
        if self.u8() != 1:
            raise self.error("Invalid property set marker")
        self.workspace_properties(
            "property_set",
            "filegdb_factory",
            "enterprise_workspace_factory",
            feature_dataset=feature_dataset,
        )

    def workspace_properties(self, *expected, feature_dataset):
        header = self.peek(16)
        if header == GUIDS["enterprise_workspace_factory"]:
            self.record(*expected, embedded=True, feature_dataset=feature_dataset)
            return
        has_property_set = header == GUIDS["property_set"]
        self.record(*expected, embedded=True)
        if feature_dataset and has_property_set:
            self.skip(2)

    def property_set(self, version):
        pass

    def raster_factory(self, version):
        self.skip(6)

    def filegdb_dataset(self, version):
        self.skip(2)
        return self.feature_dataset()

    def shapefile_dataset(self, version):
        return self.feature_dataset()

    def feature_dataset(self):
        name = self.text()
        self.skip(6)
        source_type, geometry = self.text(), self.text()
        self.skip(10)
        return m.DataSourceInfo(
            source_type,
            self.record("workspace", feature_dataset=True),
            name,
            geometry_field=geometry,
        )

    def raster_dataset(self, version):
        dataset, connection, kind = self.text(), self.text(), self.text()
        self.skip(6)
        if version == 4 and self.peek(18).endswith(GUIDS["workspace"]):
            self.skip(2)
        workspace = self.record("workspace")
        if version == 4:
            if self.u16() != 0xFFFF:
                raise self.error(
                    "Unsupported raster dataset path marker", unsupported=True
                )
            self.text()
        original = re.search(r"Workspace\s*=\s*([^;]+)", connection)
        return m.DataSourceInfo(
            kind, original[1].strip() if original else workspace, dataset, connection
        )

    def feature_layer(self, version):
        name, description = self.text(), self.text()
        visible = bool(self.u16())
        if self.u32() != 0:
            raise self.error("Unsupported feature datasource flags", unsupported=True)
        datasource = self.record("filegdb_dataset", "shapefile_dataset")
        renderer_kind = self.peek(16)
        renderer_version = int.from_bytes(self.peek(22)[20:22], "little")
        renderer = self.record("unique", "simple", "class_breaks")
        if version == 34:
            self.skip(104)
            if renderer_version != 3:
                ramp = self.feature_color_ramp(renderer_version)
                if ramp is not None and isinstance(renderer, m.UniqueValueRenderer):
                    renderer = replace(renderer, random_ramp_name=ramp)
            if (
                self.in_map
                and renderer_version == 8
                and self.peek(12) == bytes(12)
                and self.peek(28)[12:] in tuple(GUIDS[key] for key in DISPLAY_FIELD)
            ):
                self.skip(12)
        clsid = self.guid()
        spec = REGISTRY.get(clsid)
        if clsid != NULL_GUID and (spec is None or spec.name not in DISPLAY_FIELD):
            with self.object_context(clsid, None, "display_field"):
                raise self.error(
                    "Unknown display field CLSID",
                    offset=self.offset - 16,
                    unsupported=True,
                )
        display_field = self.text()
        max_scale, min_scale = self.f64(), self.f64()
        if min(min_scale, max_scale) < 0:
            raise self.error("Negative layer scale")
        labels_visible = bool(self.u16())
        self.skip(20)
        definition_query, hyperlink = self.text(), self.text()
        self.skip(4)
        fields = tuple(
            m.FieldInfo(self.text(), *self.record("field_info"))
            for _ in range(self.count(26))
        )

        labels = ()
        opacity = 1.0
        extended = False
        html_description = ""
        if self.peek(16) == GUIDS["annotation"]:
            labels = self.record("annotation")
            if self.peek(16) == GUIDS["template"] and version == 34:
                extended = True
                self.record("template")
                opacity = self.extended_feature_display()
            else:
                opacity = self.record("templates")
        elif (
            version == 34 and renderer_kind == GUIDS["unique"] and renderer_version == 5
        ):
            self.skip(18)
            editor_opacity = self.record("editor_state")
            opacity = 1.0 if editor_opacity is None else editor_opacity
            if self.in_map and self.peek(36)[20:] == GUIDS["template_categories"]:
                self.skip(20)
                opacity = self.template_selection()
        else:
            self.expect_guid("annotation")
        selection = self.record(*SYMBOL)
        self.skip(6)
        crs = self.record("projected_crs")
        precision_id = int.from_bytes(self.peek(20)[16:20], "little")
        precision_reference = precision_id in self.objects
        self.record("precision")
        if extended:
            if not precision_reference:
                if self.u8() != 1:
                    raise self.error("Invalid extended feature footer marker")
                self.expect_guid("extended_label")
                if self.u32() != 0:
                    raise self.error("Invalid extended label identifier")
            self.text()
            self.display_footer(extended=True)
        elif self.in_map and version == 34:
            html_description = self.map_feature_footer(precision_reference)
        elif precision_reference:
            if version != 22:
                raise self.error(
                    "Unsupported precision reference footer", unsupported=True
                )
            html_description = self.text()
            self.skip(24)
        else:
            html_description = self.feature_footer(version, renderer_version)
        return m.FeatureLayer(
            name,
            visible,
            opacity,
            m.ScaleRange(min_scale, max_scale),
            datasource=replace(datasource, definition_query=definition_query),
            renderer=renderer,
            geometry_type=self.symbol(selection).type,
            labels=labels,
            labels_enabled=labels_visible and any(label.enabled for label in labels),
            spatial_reference=crs,
            display_field=display_field,
            hyperlink_field=hyperlink,
            fields=fields,
            description=description,
            html_description=html_description,
        )

    def feature_color_ramp(self, renderer_version):
        if self.in_map:
            kind = self.peek(16)
            if kind in tuple(GUIDS[key] for key in DISPLAY_FIELD):
                return None
            if kind == GUIDS["multipart"]:
                self.record("multipart")
                self.skip(2)
                return None
            if kind != bytes(16):
                # The Map v34 renderer may include two additional numbers
                # before the optional ramp or its null CLSID.
                if self.peek(30)[14:] in (bytes(16), GUIDS["random_ramp"]):
                    self.skip(14)
                elif self.peek(32)[16:] == GUIDS["random_ramp"]:
                    self.skip(16)
        ramp = self.record("random_ramp", nullable=True)
        self.skip(18 if self.in_map and renderer_version == 8 else 4)
        return ramp

    def map_feature_footer(self, precision_reference):
        if not precision_reference:
            if self.u8() != 1:
                raise self.error("Invalid trailing label marker")
            self.expect_guid("label_engine")
            if self.u32() != 0:
                raise self.error("Invalid trailing label identifier")
        description = self.text()
        extension_start = self.end - 48
        if extension_start >= self.offset + 4 and self.data.startswith(
            b"\x08\0\0\0" + GUIDS["extension"], extension_start - 4, self.end
        ):
            self.resume_objects(extension_start)
            self.record("extension")
        elif self.remaining == 224:
            self.skip(224)
        elif self.peek(80)[64:] == GUIDS["display_expression"]:
            self.skip(64)
            self.record("display_expression")
            self.skip(2)
            self.record("popup_properties", nullable=True)
            if self.remaining < 22 or self.data[
                self.end - 22 : self.end
            ] != b"\x08" + bytes(21):
                raise self.error("Unsupported map popup footer", unsupported=True)
            self.skip(self.remaining)
        else:
            raise self.error("Unsupported map feature footer", unsupported=True)
        return description

    def feature_footer(self, version, renderer_version):
        if self.u8() != 1:
            raise self.error("Invalid trailing label marker")
        self.expect_guid("label_engine")
        if self.u32() != 0:
            raise self.error("Invalid trailing label identifier")
        if version == 17:
            return ""
        description = self.text()
        if version < 34:
            self.skip({22: 24, 23: 26, 25: 64}[version])
            return description
        if description:
            self.display_footer(renderer_version=renderer_version)
            return description
        if self.peek(80)[64:] == GUIDS["display_expression"]:
            self.temporal_display_footer()
            return description
        self.skip(204 if renderer_version == 3 else 224)
        if self.peek(16) == GUIDS["extension"]:
            self.record("extension")
        elif renderer_version == 3:
            if self.remaining == 18 and self.peek(18) == bytes(18):
                self.skip(18)
            else:
                self.expect_guid("extension")
        return ""

    def display_footer(self, *, extended=False, renderer_version=None):
        self.skip(64)
        self.record("display_expression")
        self.skip(2)
        self.record("popup_properties")
        self.skip(54 if extended or renderer_version == 5 else 52)
        self.record("extension")

    def temporal_display_footer(self):
        # A time-enabled display stores three UTF-16 fields after the popup flags.
        self.skip(64)
        self.record("display_expression")
        self.skip(2)
        self.record("popup_properties", temporal=True)
        self.skip(60)
        if self.u32() != 8:
            raise self.error("Unsupported temporal display extension", unsupported=True)
        self.record("extension")

    def field_info(self, version):
        self.skip(2 if version == 1 else 4)
        alias = self.text()
        self.record("numeric_format", nullable=True)
        self.skip({1: 0, 2: 0, 3: 6, 4: 10}[version])
        return alias, version

    def editor_state(self, version):
        if (
            self.peek(26)[10:] == GUIDS["editor_relationship_settings"]
            and self.peek(70)[54:] == GUIDS["memory_relationship_class"]
        ):
            self.skip(10)
            relationships = self.record("editor_relationship_settings")
        else:
            self.skip(52)
            relationships = self.count(20)
        for _ in range(relationships):
            self.record("memory_relationship_class")
        self.text()
        self.skip(20)
        extension_count = self.u32()
        if self.peek(30)[6:] == bytes((68,)) + bytes(7) + GUIDS["server_extension"]:
            self.skip(6)
            self.layer_extension()
            return self.opacity()
        if extension_count:
            self.skip(8)
            return None
        return self.opacity(allow_unset=True)

    def editor_relationship_settings(self, version):
        self.skip(2)
        count = self.count(20)
        self.skip(16)
        return count

    def random_ramp(self, version):
        name = self.ramp_text()
        self.skip(22)
        return name

    def table_name(self, version):
        name = self.text()
        self.text()
        source_type = self.text()
        return m.DataSourceInfo(source_type, self.record("workspace"), name)

    def memory_relationship_class(self, version):
        self.text()
        self.text()
        self.text()
        self.skip(12)
        for _ in range(2):
            self.record("shapefile_dataset", "filegdb_dataset", "table_name")
        for _ in range(4):
            self.text()

    def templates(self, version):
        self.skip(76)
        return self.record("template")

    def template(self, version, *, between_labels=False):
        if self.peek(4) == b"\x04\0\0\0":
            # Extended template with Maplex settings in a fixed editor block.
            self.skip(74)
            self.expect_guid("maplex_template")
            if self.u32() != self.next_id or self.u16() != 3:
                raise self.error("Unsupported Maplex template header", unsupported=True)
            self.skip(3084 if between_labels else 3090)
            self.next_id += 4
            if not between_labels:
                self.record("editor_state")
            return 1.0
        self.skip(76)
        if self.peek(16) == GUIDS["popup_properties"]:
            self.record("popup_properties")
        else:
            for size in (0, 20, 68, 88):
                at = self.offset + size
                if (
                    at + 16 <= self.end
                    and self.data[at : at + 16] == GUIDS["editor_state"]
                ):
                    self.skip(size)
                    break
        opacity = self.record("editor_state")
        if self.in_map and self.peek(36)[20:] == GUIDS["template_categories"]:
            self.skip(20)
            return self.template_selection()
        if self.peek(16) == GUIDS["template_categories"]:
            return self.template_selection()
        elif self.peek(16) == GUIDS["server_extension"]:
            self.record("server_extension", embedded=True)
            return self.opacity()
        return 1.0 if opacity is None else opacity

    def extended_feature_display(self):
        if self.peek(16) == GUIDS["server_extension"]:
            self.record("server_extension", embedded=True)
            return self.opacity()
        if self.peek(16) == GUIDS["definition_queries"]:
            self.expect_guid("definition_queries")
        else:
            self.expect_guid("template_categories")
        # The editor metadata ends at the tagged server extension. The
        # extension's property object resumes the numbered object table.
        at = self.data.find(GUIDS["server_extension"], self.offset, self.end)
        if (
            at < self.offset + 9
            or at + 38 > self.end
            or self.data[at - 9 : at - 7] != b"\x01\x44"
        ):
            raise self.error(
                "Missing extended feature display record", unsupported=True
            )
        property_id = int.from_bytes(self.data[at + 34 : at + 38], "little")
        if property_id < self.next_id:
            raise self.error("Invalid extension object ID sequence")
        self.next_id = property_id
        self.offset = at - 8
        self.layer_extension()
        return self.opacity()

    def template_selection(self):
        # The category block contains opaque editor records before selection.
        self.expect_guid("template_categories")
        crs_at = self.data.find(GUIDS["projected_crs"], self.offset, self.end)
        if crs_at < 0:
            raise self.error("Missing template coordinate system")
        if self.in_map:
            # The selection is the last numbered symbol before the CRS.
            symbol_at = max(
                self.data.rfind(GUIDS[kind], self.offset, crs_at)
                for kind in ("fill", "line", "simple_marker")
            )
            # A fill's outline is a SimpleLine, so prefer the enclosing fill.
            fill_at = self.data.rfind(GUIDS["fill"], self.offset, symbol_at)
            if fill_at >= 0 and symbol_at == fill_at + 22:
                symbol_at = fill_at
        else:
            symbol_at = self.data.rfind(GUIDS["fill"], self.offset, crs_at)
        if symbol_at < self.offset + 8 or symbol_at + 20 > crs_at:
            raise self.error("Missing template selection")
        selection_id = int.from_bytes(
            self.data[symbol_at + 16 : symbol_at + 20], "little"
        )
        if selection_id < self.next_id:
            raise self.error("Invalid template object ID sequence")
        self.next_id = selection_id
        self.offset = symbol_at - 8
        return self.opacity(allow_unset=True)

    def display_expression(self, version):
        return self.text()

    def popup_properties(self, version, *, maplex=False, temporal=False):
        if temporal:
            self.skip(46)
            for _ in range(3):
                self.text()
        else:
            self.skip(60 if maplex else 74)

    def group_layer(self, version):
        name = self.text()
        visible = bool(self.u16())
        self.skip(2)
        max_scale, min_scale = self.f64(), self.f64()
        self.skip(2)
        children = []
        for _ in range(self.count(20 if version == 9 else 28)):
            if version == 9:
                children.append(self.layer_record())
            else:
                child = self.framed_layer(self.unpack("Q")[0])
                if child is not None:
                    children.append(child)
        self.skip(18)
        if self.in_map and self.peek(8) == b"\0\0\0\0\0\0\x69\x40":
            # The v12 map group uses 200 for inherited opacity.
            self.skip(8)
            opacity = 1.0
        else:
            opacity = self.opacity(allow_unset=True)
        if version == 9:
            self.skip(4)
        else:
            for _ in range(self.count(14)):
                self.layer_extension()
        self.text()
        self.skip(20 if version == 9 else 42)
        if self.in_map and version == 12 and self.remaining == 18:
            obj_id, extension_version, tag = self.unpack("IHH")
            if obj_id != self.next_id or extension_version != 1 or tag != 128:
                raise self.error("Unsupported map group footer", unsupported=True)
            self.next_id += 1
            self.skip(10)
        return m.GroupLayer(
            name,
            visible,
            opacity,
            m.ScaleRange(min_scale, max_scale),
            layers=tuple(children),
        )

    def framed_layer(self, size):
        """Read a layer within an explicit size and share its numbered objects."""
        if not 20 <= size <= self.remaining:
            raise self.error("Layer size exceeds its enclosing record or header")
        outer_end, start = self.end, self.offset
        self.end = start + size
        first_id = self.next_id
        object_id = int.from_bytes(self.peek(20)[16:20], "little")
        if self.skipped_objects and object_id >= self.next_id:
            self.next_id = object_id
            self.skipped_objects = False
        try:
            layer = self.layer_record()
            if self.remaining:
                raise self.error("Unrecognized framed layer tail", unsupported=True)
            return layer
        except LyrError as exc:
            if self.strict:
                raise
            # Publish only objects from fully decoded layer records.
            while self.objects and next(reversed(self.objects)) >= first_id:
                self.objects.popitem()
            self.next_id = first_id
            self.skipped_objects = True
            self.warnings.append(str(exc))
            self.offset = self.end
            return None
        finally:
            self.end = outer_end

    def opacity(self, *, allow_unset=False):
        percent = self.f64()
        if allow_unset and percent == -1:
            return 1.0
        value = percent / 100
        if not 0 <= value <= 1:
            raise self.error("Layer opacity outside supported range")
        return value

    def layer_extension(self):
        if self.u32() != 68 or self.u32() != 0:
            raise self.error("Unsupported layer extension envelope", unsupported=True)
        self.record("server_extension", embedded=True)

    def server_extension(self, version):
        self.record("shapefile_factory")

    def annotation(self, version):
        classes = []
        for index in range(self.count(22)):
            if index and version == 2 and self.peek(16) == GUIDS["template"]:
                self.record("template", between_labels=True)
            classes.append(self.record("label_engine", "extended_label"))
        return tuple(classes)

    def label_engine(self, version):
        expression = self.text()
        enabled = bool(self.u16())
        self.skip(40)
        name = self.text()
        sql_query = self.text()
        color, font, size, bold = self.record("text_options")
        if version == 11:
            if self.peek(16) == GUIDS["popup_properties"]:
                self.record("popup_properties", maplex=True)
            else:
                self.record("maplex_settings", embedded=True)
                self.record("maplex_placement")
            self.record("label_properties")
        else:
            if self.in_map and self.peek(16) == GUIDS["maplex_settings"]:
                self.record("maplex_settings", embedded=True)
            self.record("overposter")
            if self.in_map and self.peek(16) == GUIDS["placement"]:
                self.record("placement")
        return m.LabelConfig(
            name, expression, enabled, font, size, color, bold, sql_query
        )

    def maplex_settings(self, version):
        pass

    def maplex_placement(self, version):
        self.skip(60)

    def label_properties(self, version):
        self.skip(50)

    def extended_label(self, version):
        return self.label_engine(version)

    def text_options(self, version):
        color = self.record(*COLOR)
        self.skip(46)
        self.record(*COLOR)
        self.skip(70)
        self.expect_guid("text_symbol")
        self.record("balloon_callout", nullable=True)
        if self.peek(16) == GUIDS["multifill"]:
            self.record("multifill")
            self.text()
            size = self.f64()
            self.skip(28)
            font, bold = self.record("font")
            self.skip(2)
            return color, font, size, bold
        self.skip(16)
        self.text()
        size = self.f64()
        self.skip(12)
        self.record("fill", nullable=True)
        font, bold = self.record("font")
        self.skip(18 if version == 3 else 2 if self.in_map else 20)
        return color, font, size, bold

    def balloon_callout(self, version):
        self.skip(4)
        for _ in range(4):
            self.f64()
        self.record(*SYMBOL, nullable=True)
        self.record("point_geometry", nullable=True)
        self.f64()

    def point_geometry(self, version):
        self.skip(self.u32())
        self.record("coordinate_system", nullable=True)

    def font(self, version):
        self.skip(3)
        weight = self.u16()
        self.skip(4)
        encoding = "ascii"
        try:
            return self.read(self.u8()).decode(encoding), weight >= 700
        except UnicodeDecodeError as exc:
            raise self.error("Unsupported font encoding", unsupported=True) from exc

    def overposter(self, version):
        self.skip(18)
        self.record("placement")

    def placement(self, version):
        self.skip(32)

    def projected_crs(self, version):
        self.skip(36)
        if version == 3 and self.peek(32)[16:] == GUIDS["geographic_crs"]:
            self.skip(16)
        return self.record("coordinate_system", "geographic_crs", "unknown_crs")

    def coordinate_system(self, version):
        reference = m.SpatialReferenceInfo(wkt=self.wkt())
        self.skip({2: 17, 3: 73, 6: 99}[version])
        return reference

    def geographic_crs(self, version):
        reference = m.SpatialReferenceInfo(wkt=self.wkt())
        self.skip(115)
        return reference

    def unknown_crs(self, version):
        return None

    def precision(self, version):
        return version

    def extension(self, version):
        self.skip(26)

    def expect_guid(self, name):
        offset = self.offset
        clsid = self.guid()
        if GUIDS[name] != self.data[offset : self.offset]:
            with self.object_context(clsid, None, name):
                raise self.error(
                    "Unexpected embedded CLSID", offset=offset, unsupported=True
                )

    def raster_layer(self, version):
        name = self.text()
        if version == 17:
            self.text()
            self.skip(10)
        else:
            self.skip(18)
        visible = True
        datasource = self.record("raster_dataset")
        renderer = self.record("classify", "stretch", "raster_rgb")
        # The v11 footer starts with the inline no-data property. Its
        # position is relative to this layer, even in an unframed v9 group.
        self.offset = self.inline_property(
            b"\x06\0\0\0\xff\xff\xff\xff", COLOR, "raster no-data footer"
        )
        nodata = self.record(*COLOR, embedded=True)
        if version == 17:
            return self.map_raster_footer(name, datasource, renderer, nodata)
        self.skip(70)
        self.f64()
        extent = tuple(self.f64() for _ in range(4))
        if extent[0] >= extent[2] or extent[1] >= extent[3]:
            raise self.error("Invalid raster extent")
        self.skip(92)
        return m.RasterLayer(
            name, visible, datasource=datasource, renderer=renderer, extent=extent
        )

    def map_raster_footer(self, name, datasource, renderer, nodata):
        # The tagged no-data color precedes display properties, optional
        # histogram data, and the layer coordinate system.
        crs = None
        crs_at = self.metadata_object("projected_crs")
        if crs_at >= 0:
            # The full coordinate system can precede the extent object which
            # uses its numbered reference.
            for _ in range(3):
                coordinate_at = self.metadata_object(
                    "coordinate_system", "geographic_crs", "unknown_crs", end=crs_at
                )
                if coordinate_at < 0:
                    break
                object_id = int.from_bytes(
                    self.data[coordinate_at + 16 : coordinate_at + 20], "little"
                )
                if object_id < self.next_id and object_id not in self.objects:
                    self.offset = coordinate_at + 20
                    continue
                self.resume_objects(coordinate_at)
                self.record("coordinate_system", "geographic_crs", "unknown_crs")
            self.resume_objects(crs_at)
            crs = self.record("projected_crs")
            if self.peek(120)[104:] == GUIDS["statistics"]:
                self.skip(104)
                self.record("statistics")
                while (
                    self.peek(16) == GUIDS["statistics"]
                    or self.peek(32)[16:] == GUIDS["statistics"]
                ):
                    if self.peek(16) != GUIDS["statistics"]:
                        self.skip(16)
                    self.record("statistics")
                if self.remaining not in (0, 16, 20, 36):
                    raise self.error(
                        "Unsupported raster statistics tail", unsupported=True
                    )
            elif self.remaining not in (120, 152, 164):
                raise self.error("Unsupported raster display footer", unsupported=True)
        elif self.peek(8) != b"\x07\0\0\0\x18\0\0\0" or self.remaining not in (
            367,
            451,
        ):
            raise self.error(
                "Missing raster coordinate-system footer", unsupported=True
            )
        self.skip(self.remaining)
        if crs_at < 0:
            # The display-only variant can use IDs for embedded renderer
            # settings without exposing a numbered coordinate system.
            self.skipped_objects = True
        return m.RasterLayer(
            name,
            datasource=datasource,
            renderer=replace(renderer, nodata_color=nodata),
            spatial_reference=crs,
        )

    def raster_rgb(self, version):
        if self.read(8) != b"\xff\0\xff" + bytes(5):
            raise self.error("Unsupported RGB renderer header", unsupported=True)
        bands = []
        for channel in (1, 2, 3):
            if self.unpack("II") != (channel, 4):
                raise self.error("Unsupported RGB channel property", unsupported=True)
            bands.append(self.u32() + 1)
        return m.RasterRgbRenderer(*bands)

    def raster_swatch(self, version):
        color = self.record(*COLOR)
        self.skip(12)
        return color

    def numeric_format(self, version):
        self.skip(66 if getattr(self, "context_is_raster", False) else 22)

    def classify(self, version):
        self.text()
        self.text()
        if self.u8() != 1:
            raise self.error("Unsupported raster ramp reference", unsupported=True)
        self.expect_guid("named_ramp")
        ramp_name = self.text()
        if self.u32() != 1:
            raise self.error("Unsupported raster legend group count", unsupported=True)
        heading, entries = self.record("legend_group")
        if version == 5:
            expected = len(entries) + 1
            for padding in (18, 16, 20):
                if (
                    int.from_bytes(self.peek(padding + 4)[padding:], "little")
                    == expected
                ):
                    self.skip(padding)
                    break
        else:
            self.skip(16)
        breaks = tuple(self.f64() for _ in range(self.count(8)))
        if len(breaks) != len(entries) + 1 or sorted(breaks) != list(breaks):
            raise self.error("Invalid raster classification breaks")
        self.skip(2)
        self.context_is_raster = True
        try:
            self.record("numeric_format")
            nodata, _, _ = self.record("legend_class")
            self.record("histogram")
        finally:
            self.context_is_raster = False
        return m.RasterClassifyRenderer(
            breaks[0],
            tuple(
                m.RasterClass(value, color, label)
                for value, (color, label, _) in zip(breaks[1:], entries)
            ),
            nodata_color=nodata,
            heading=heading,
            ramp_name=ramp_name,
        )

    def ramp_text(self):
        size = self.u32()
        raw = self.read((size + 1) * 2)
        if not raw.endswith(b"\0\0"):
            raise self.error("Unterminated ramp name")
        try:
            return raw[:-2].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise self.error("Invalid ramp name") from exc

    def histogram(self, version):
        self.skip(self.count(28) * 28)

    def algorithmic(self, version):
        name = self.ramp_text()
        self.skip(4)
        return m.AlgorithmicColorRamp(
            (m.ColorStop(0, self.record(*COLOR)), m.ColorStop(1, self.record(*COLOR))),
            name,
        )

    def multipart(self, version, *, bounded_weights=False):
        name = self.ramp_text()
        parts = tuple(self.record("algorithmic") for _ in range(self.count(22)))
        if not parts:
            raise self.error("Empty multipart ramp")
        weights = [1.0] * len(parts)
        if version == 2:
            weights = [self.f64() for _ in parts]
            if not bounded_weights:
                self.skip(2 * len(parts) - 2)
        total = sum(weights)
        if min(weights) <= 0 or not isfinite(total):
            raise self.error("Invalid multipart ramp weights")
        offset = 0.0
        stops = [m.ColorStop(offset, parts[0].stops[0].color)]
        for index, (part, weight) in enumerate(zip(parts, weights), start=1):
            offset += weight / total
            stops.append(
                m.ColorStop(
                    1.0 if index == len(parts) else offset, part.stops[-1].color
                )
            )
        return m.MultiPartColorRamp(tuple(stops), name, parts)

    def raster_ramp(self, version):
        self.record(*COLOR)
        self.skip(12)
        ramp = self.record("multipart", "algorithmic")
        self.skip(6)
        return ramp

    def inline_property(self, marker, kinds, description):
        allowed = tuple(GUIDS[kind] for kind in kinds)
        at = self.data.find(marker, self.offset, self.end)
        while at >= 0:
            start = at + len(marker)
            if start + 16 <= self.end and self.data.startswith(
                allowed, start, self.end
            ):
                return start
            at = self.data.find(marker, start, self.end)
        raise self.error(f"Missing {description} property")

    def stretch(self, version):
        self.text()
        # This renderer starts with a lookup table of numeric records. Its
        # ramp and no-data properties use the sentinel-prefixed inline form.
        self.offset = self.inline_property(
            b"\x07\0\0\0\xff\xff\xff\xff", ("multipart", "algorithmic"), "stretch ramp"
        )
        if version == 9:
            return self.map_stretch()
        ramp = self.record("multipart", "algorithmic", embedded=True)
        if self.unpack("2I") != (8, 0xFFFFFFFF):
            raise self.error("Missing stretch no-data property")
        nodata = self.record(*COLOR, embedded=True)
        if self.unpack("2I") != (9, 0xFFFFFFFF):
            raise self.error("Missing stretch legend property")
        heading, entries = self.record("legend_group", embedded=True)
        if len(entries) != 3:
            raise self.error(f"Unsupported stretch legend {heading}", unsupported=True)
        self.skip(42)
        minimum, maximum = self.f64(), self.f64()
        if minimum >= maximum:
            raise self.error("Invalid raster stretch range")
        self.skip(48)
        self.record("statistics", embedded=True)
        return m.RasterStretchRenderer(minimum, maximum, ramp, nodata_color=nodata)

    def map_stretch(self):
        color_at = self.inline_property(
            b"\x08\0\0\0" + b"\xff" * 4, COLOR, "stretch no-data"
        )
        ramp_end = color_at - 8
        outer = self.end
        self.end = ramp_end
        try:
            if self.peek(16) == GUIDS["multipart"]:
                ramp = self.record("multipart", embedded=True, bounded_weights=True)
            else:
                ramp = self.record("algorithmic", embedded=True)
            if self.remaining:
                raise self.error("Unexpected stretch ramp tail", unsupported=True)
        finally:
            self.end = outer
        self.offset = color_at
        nodata = self.record(*COLOR, embedded=True)
        self.offset = self.inline_property(
            b"\x11\0\0\0" + b"\xff" * 4, ("statistics",), "stretch statistics"
        )
        self.expect_guid("statistics")
        if self.u32() != 5:
            raise self.error("Unsupported stretch statistics version", unsupported=True)
        minimum, maximum = self.f64(), self.f64()
        if minimum >= maximum:
            raise self.error("Invalid raster stretch range")
        return m.RasterStretchRenderer(minimum, maximum, ramp, nodata_color=nodata)

    def statistics(self, version):
        if version == 5:
            self.skip(50)
            self.skip(self.count(8) * 8)
            self.skip(28)
            return
        self.skip(4)
        for _ in range(6):
            self.f64()


def parse_layer_stream(
    data: bytes, *, objects=None, start_id: int = 0
) -> m.LayerDocument:
    """Read a layer payload, optionally continuing a numbered object table.

    Pass the shared table and the next ID for a stream containing definitions
    from another layer payload. With the default arguments the first object
    must be ID zero.
    """
    reader = LayerStream(data, objects=objects, start_id=start_id)
    layer, version = _read_layer_payload(reader)
    return m.LayerDocument((layer,), "lyr", version, warnings=tuple(reader.warnings))


def _read_layer_payload(reader: LayerStream):
    object_id = int.from_bytes(reader.peek(20)[16:20], "little")
    is_reference = object_id in reader.objects
    start = reader.offset
    try:
        layer = reader.layer_record()
    except RecursionError as exc:
        raise reader.error("Layer object nesting exceeds the supported depth") from exc
    if reader.remaining:
        raise reader.error("Unrecognized root layer tail", unsupported=True)
    _check_hierarchy(reader, (layer,))
    spec = REGISTRY[reader.objects[object_id][0]]
    version = (
        None
        if is_reference
        else int.from_bytes(reader.data[start + 20 : start + 20 + spec.width], "little")
    )
    return layer, version


def _check_hierarchy(reader, layers):
    # References may reuse a subtree without reading its children again.
    pending = [(iter(layers), 1)]
    count = 0
    while pending:
        siblings, depth = pending[-1]
        child = next(siblings, None)
        if child is None:
            pending.pop()
            continue
        count += 1
        if count > MAX_LAYERS or depth > MAX_DEPTH:
            raise reader.error("Layer hierarchy exceeds the supported size or depth")
        if isinstance(child, m.GroupLayer) and child.layers:
            pending.append((iter(child.layers), depth + 1))


def parse_lyr(source: bytes | str | Path) -> m.LayerDocument:
    """Read bytes or a filesystem path containing a binary layer file."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    return parse_layer_stream(CompoundFile(data).read_stream("Layer"))


class _StyleStream(LayerStream):
    """Embedded IPersistStream records in an ArcMap style object."""

    def __init__(self, data):
        super().__init__(data, stream_name="STYLE")
        self.depth = 0
        self.font_italic = False

    def record(self, *expected, nullable=False, embedded=True, **layout):
        if self.depth >= MAX_DEPTH:
            raise self.error("Style object exceeds supported nesting depth")
        self.depth += 1
        try:
            return super().record(
                *expected, nullable=nullable, embedded=embedded, **layout
            )
        finally:
            self.depth -= 1

    def font(self, version):
        self.font_italic = bool(int.from_bytes(self.peek(3)[2:], "little") & 2)
        return super().font(version)

    def text_options(self, version):
        color, family, size, bold = super().text_options(version)
        attributes = [
            name
            for name, enabled in (("Bold", bold), ("Italic", self.font_italic))
            if enabled
        ]
        return m.TextSymbol(
            "text", (m.Fill(color),), family, " ".join(attributes) or "Regular", size
        )


def _decode_style_object(data, *expected):
    reader = _StyleStream(data)
    value = reader.record(*expected)
    if reader.remaining:
        raise reader.error("Unexpected data after style object")
    return value
