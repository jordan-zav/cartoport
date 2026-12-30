"""Processing provider for CartoPort."""

from __future__ import annotations

from qgis.core import QgsProcessingProvider

from .algorithms import (
    ApplyStyleToLayerAlgorithm,
    BatchConvertStylesAlgorithm,
    ConvertStyleAlgorithm,
)


class CartoPortProvider(QgsProcessingProvider):
    """Exposes CartoPort style conversion and application algorithms."""

    def id(self) -> str:
        return "cartoport"

    def name(self) -> str:
        return "CartoPort"

    def longName(self) -> str:
        return "CartoPort — ArcGIS & Open Style Converter"

    def loadAlgorithms(self) -> None:
        self.addAlgorithm(ConvertStyleAlgorithm())
        self.addAlgorithm(ApplyStyleToLayerAlgorithm())
        self.addAlgorithm(BatchConvertStylesAlgorithm())
