# RFC draft — binary ArcGIS layer styles for RustGIS

## Proposal

Consider integrating **cartoport-lyr 0.1.0** as a focused reader for observed binary ArcGIS LYR and MXD layer styles. The crate uses Rust 2021, has an empty Cargo dependency list, and is offered under **MIT OR Apache-2.0**.

This complements the ArcGIS Pro import proposal in [RustGIS #2001](https://github.com/opengeos/RustGIS/issues/2001) by covering binary ArcMap styles and layer trees. A dedicated issue would keep review of the binary reader self-contained.

The byte-slice API exposes `parse_lyr`, `parse_mxd` and `read_cfb_layer`. Parsed documents carry typed layers, vector and raster renderers, symbols, colors, scales, labels and datasource metadata where present. Deterministic JSON lets downstream tools exchange the model without adding a serialization dependency. Datasource references are returned as metadata. The reader recognizes the observed surround and display records needed to recover maps and insets. Its output covers the layer tree and style metadata.

## Provenance and portability

The implementation is a clean-room port of Cartoport's own Python CFB and IPersistStream readers, model and format notes. The scope follows the layouts observed and documented by Cartoport. Synthetic container and style fixtures exercise the public parser independently of development samples.

The parser uses safe Rust and the standard library. The public entry points accept in-memory bytes and require no filesystem, native library or operating-system service, making them suitable for a browser WASM wrapper. The library passes `cargo check` for `wasm32-unknown-unknown`.

## Failure semantics

**Never crash / Never silent.** The reader bounds sector chains, object references, recursion and framed reads. Malformed input returns `Error::Format` and unsupported classes, versions or layouts return `Error::Unsupported`, with stream and offset context. MXD parsing defaults to strict mode. Callers opting into lenient MXD parsing receive a warning for each failed framed layer, and parsing resumes at its declared boundary. Container and unframed map failures remain errors.

The initial integration could expose the byte parsers and typed model, then use synthetic and opt-in sample parity tests as acceptance checks. Feedback on module placement and the public API is welcome.
