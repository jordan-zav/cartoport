"""QGIS Processing plugin entry point."""


def classFactory(iface):
    """Instantiate the plugin for QGIS."""
    from .plugin import CartoPortPlugin

    return CartoPortPlugin(iface)
