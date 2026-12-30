"""Plugin lifecycle management for CartoPort."""

from __future__ import annotations

from qgis.core import QgsApplication

from .provider import CartoPortProvider


class CartoPortPlugin:
    """QGIS plugin registering the CartoPort Processing provider."""

    def __init__(self, iface=None) -> None:
        self.iface = iface
        self.provider: CartoPortProvider | None = None

    def initProcessing(self) -> None:
        """Register the Processing provider with QgsApplication."""
        if self.provider is None:
            self.provider = CartoPortProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self) -> None:
        """Initialize GUI / Processing integration."""
        self.initProcessing()

    def unload(self) -> None:
        """Unregister the Processing provider on plugin unload."""
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
