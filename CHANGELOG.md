# Registro de cambios

## 0.1.0

- Renombrado del paquete, CLI y plugin de QGIS a CartoPort (`cartoport`).
- Lector binario limpio de documentos ArcMap `.mxd` y `.mxt` (flujo `Maps`, marcos de mapa y mapas insertos anidados) con reutilización de simbología `IPersistStream` hacia QML, GeoStyler, SLD y JSON.
- Lector de bibliotecas de estilos ArcGIS Pro `.stylx` (SQLite CIM) con exportación a XML nativo de administrador de estilos QGIS (`styles.xml`) mediante `to_qgis_style_xml` y CLI `--format qgis-style`.
- Lector de mapas y proyectos `.mapx` y `.aprx` (ZIP con JSON CIM embebido) integrado en `read_layer` y CLI.
- Exportación nativa a proyectos QGIS (`.qgs` y `.qgz`) con jerarquía de grupos, visibilidad, escalas, opacidad, etiquetas y fuentes de datos, más lectura de paquetes ArcGIS (`.lpk`, `.mpk`, `.lpkx`, `.mpkx`, `.ppkx`).
- Lector puro en Python para bases Microsoft Jet 4 (`.mdb`) y bibliotecas ArcMap `.style` con exportación directa a `styles.xml` de QGIS mediante `parse_style` y CLI `--format qgis-style`.
- Lector de diseños de impresión ArcGIS Pro `.pagx` y exportador nativo a plantillas QGIS `.qpt` (`parse_pagx`, `to_qpt`, CLI `--format qpt`).
- Crate independiente en Rust puro sin dependencias externas (`rust/cartoport-lyr`, licencia `MIT OR Apache-2.0`, compatible con `wasm32-unknown-unknown`) para `.lyr` y `.mxd` binarios, junto con el borrador de propuesta `docs/RUSTGIS_RFC.md`.

- GeoStyler conserva la opacidad multiplicativa del motivo y su trazo. Las reglas incondicionales mezcladas con reglas filtradas se rechazan en modo estricto.
- QML traduce filtros SQL de etiquetas, conserva los extremos abiertos con RuleRenderer y distingue nulos, texto y números en categorías de varios campos.
- SLD valida espacios de nombres, cantidad de filtros, sensibilidad a mayúsculas y alcance de ElseFilter. Conserva como texto los literales de igualdad y emite rampas SLD 1.0 sin el atributo type.
- Se rechazan desbordamientos al calcular rampas SLD y sumar pesos CIM. Se limita la profundidad del directorio MS-CFB y el sdist incluye los cuatro JSON de evaluación.
- Conservación de filtros categóricos, límites graduados, etiquetas compuestas, opacidad y colorización ráster al convertir GeoStyler y SLD.
- Protección frente a solapamientos CFB, jerarquías excesivas, URI CIM repetidas, números no finitos y caracteres incompatibles con XML 1.0.
- Compatibilidad con SLD UTF-16 con BOM, descripciones HTML en capas binarias v22 y categorías QGIS de varios campos sin colisión de separadores.
- Plugin con icono, enlaces del portal y correo actualizado. Distribución fuente completa, verificación de pytest desde el paquete extraído y comprobación de formato en integración continua.

- Corrección de cuatro disposiciones binarias: rellenos de líneas, marcadores compuestos, finales de capas de entidades con renderizador v3 y opciones de texto con llamadas de globo y geometría puntual.
- Verificación posterior al análisis de 619 de 619 archivos, con exportación a los cuatro formatos y carga de los estilos directos y regenerados desde GeoStyler en QGIS 4.4.1. La evaluación ciega congelada conserva su resultado de 580 de 584.

- Lectura de estilos ArcGIS .lyr y .lyrx, GeoStyler JSON y OGC SLD 1.0.0 y 1.1.0, sin dependencias de ejecución.
- Compatibilidad con rellenos tramados, degradados y de marcadores, trazos transversales y decoraciones de línea.
- Compatibilidad con efectos CIM de guiones y colocación de marcadores de carácter o vectoriales a lo largo de líneas.
- Exportación a QGIS QML, GeoStyler JSON, SLD 1.0.0 y 1.1.0 y al modelo tipado en JSON.
- Conversión de directorios con recursión opcional y resumen en JSON.
- Plugin de Processing para QGIS 3 y 4 con conversión individual, aplicación de estilos y conversión por lotes.
- Compilación reproducible del ZIP del plugin y comprobaciones de integración continua para Python 3.10 a 3.13.
