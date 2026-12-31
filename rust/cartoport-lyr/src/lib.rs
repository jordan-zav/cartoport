//! Clean-room readers for the observed binary Cartoport layer layouts.
#![forbid(unsafe_code)]

pub mod cfb;
pub mod clsid;
pub mod lyr;
pub mod model;
pub mod mxd;
pub mod stream;

pub use lyr::parse_layer_stream;
pub use model::LayerDocument;
use std::fmt;

/// A malformed input or a layout outside the supported set.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    Format {
        stream: String,
        offset: usize,
        message: String,
    },
    Unsupported {
        stream: String,
        offset: usize,
        message: String,
    },
}

impl Error {
    fn new(stream: &str, offset: usize, message: impl Into<String>, unsupported: bool) -> Self {
        let stream = stream.into();
        let message = message.into();
        if unsupported {
            Self::Unsupported {
                stream,
                offset,
                message,
            }
        } else {
            Self::Format {
                stream,
                offset,
                message,
            }
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (kind, stream, offset, message) = match self {
            Self::Format {
                stream,
                offset,
                message,
            } => ("invalid", stream, offset, message),
            Self::Unsupported {
                stream,
                offset,
                message,
            } => ("unsupported", stream, offset, message),
        };
        write!(f, "{stream} at byte {offset}: {kind}: {message}")
    }
}

impl std::error::Error for Error {}

/// Extract the root Layer stream from a compound file.
pub fn read_cfb_layer(data: &[u8]) -> Result<Vec<u8>, Error> {
    cfb::CompoundFile::new(data)?.read_stream("Layer")
}

/// Parse a complete binary LYR compound file.
pub fn parse_lyr(data: &[u8]) -> Result<LayerDocument, Error> {
    parse_layer_stream(&read_cfb_layer(data)?)
}

/// Parse a complete binary MXD compound file in strict mode.
pub fn parse_mxd(data: &[u8]) -> Result<LayerDocument, Error> {
    parse_mxd_with_options(data, true)
}

/// With strict mode disabled, failed framed layers are skipped with warnings.
/// Container, map header and map footer errors remain fatal.
pub fn parse_mxd_with_options(data: &[u8], strict: bool) -> Result<LayerDocument, Error> {
    mxd::parse_maps_stream(&cfb::CompoundFile::new(data)?.read_stream("Maps")?, strict)
}
