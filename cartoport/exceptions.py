"""Errors with location and feature context."""


class LyrError(ValueError):
    def __init__(
        self,
        message,
        *,
        stream_name=None,
        offset=None,
        clsid=None,
        version=None,
        feature=None,
    ):
        self.stream_name = stream_name
        self.offset = offset
        self.clsid = clsid
        self.version = version
        self.feature = feature
        context = ", ".join(
            f"{key}={value}"
            for key, value in (
                ("stream", stream_name),
                ("offset", offset),
                ("clsid", clsid),
                ("version", version),
                ("feature", feature),
            )
            if value is not None
        )
        super().__init__(f"{message} ({context})" if context else message)


class LyrFormatError(LyrError):
    """Malformed or truncated input."""


class UnsupportedLyrFeatureError(LyrError):
    """An input feature whose serialization or semantics are unsupported."""
