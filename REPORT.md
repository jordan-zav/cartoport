# Informe de integración y evaluación ciega

## Integración con SLD y QGIS

La revisión de endurecimiento corrigió la selección del símbolo por defecto, los extremos de clases graduadas, las escalas por regla, la opacidad de relleno y contorno, los intervalos y NoData ráster, y los filtros compuestos de etiquetas. La vuelta por GeoStyler conserva los grupos, su visibilidad y el estilo y la escala de los marcadores tipográficos.

Los lectores rechazan cadenas CFB superpuestas, números no finitos y jerarquías excesivas. La lectura estricta de CIM rechaza URI duplicadas y la de SLD valida el espacio de nombres, la versión y los filtros. Se añadieron compatibilidad con UTF-16 con BOM, conservación de la descripción HTML binaria v22 y redondeo correcto del gris. QML evita colisiones entre categorías de varios campos. La CLI registra los fallos de serialización en el resumen del lote.

Tras las reauditorías se verificaron en QGIS 4.4.1-Auckland los extremos abiertos de RuleRenderer, los filtros SQL de etiquetas traducidos a expresiones QGIS y las categorías con nulos, cadenas y números. Las pruebas también cubrieron la opacidad del motivo GeoStyler, la validación de SLD, los desbordamientos de rampas y la profundidad del directorio MS-CFB.

Ruff verificó el código y el formato. Con Python 3.11 y QGIS 4.4.1-Auckland pasaron las 167 pruebas del repositorio. El sdist extraído dio 129 aprobadas y 4 omitidas por ausencia de las muestras de desarrollo. Se reconstruyeron el wheel, el sdist y el ZIP del plugin. El sdist contiene los cuatro JSON enlazados de evaluación. La matriz de integración continua abarca Python 3.10 a 3.13.

Se conservaron la versión 0.1.0, la licencia MIT y las cero dependencias de ejecución.

## Evaluación ciega previa

La versión de cartoport sigue siendo 0.1.0. La tercera evaluación usó el lector y los exportadores del commit local 5f94b6d y el evaluador del commit fba705a. El evaluador excluyó las 30 rutas del manifiesto de promoción y procesó los 584 archivos restantes una sola vez. El código del lector y los exportadores quedó congelado tras la ejecución.

## Desarrollo y renderizado

Se leyeron y exportaron en modo estricto las 35 muestras de desarrollo, repartidas en 5, 16 y 14 archivos. Las 79 pruebas pasaron y Ruff terminó sin incidencias antes de la evaluación ciega.

QGIS 4.4.1-Auckland cargó 99 estilos QML directos y 99 estilos reconstruidos a partir de GeoStyler con loadNamedStyle. Se verificaron el tipo de renderizador, el número de clases, la opacidad y, donde correspondía, los glifos de FontMarker.

En las pruebas de renderizado, QgsMapSettings y QgsMapRendererSequentialJob generaron imágenes QImage de 128 por 128 píxeles. En cada vía de conversión se verificó el píxel central del polígono, de la línea y del punto, y un píxel de cada cuadrante del ráster. Coincidieron las 14 comprobaciones RGB exactas.

| Geometría | Colores RGB esperados y observados en ambas vías |
| --- | --- |
| Polígono | 220, 60, 40 |
| Línea | 30, 140, 210 |
| Punto | 50, 180, 90 |
| Ráster, valores 1 a 4 | 255, 0, 128 · 0, 200, 100 · 64, 128, 255 · 240, 200, 40 |

## Progresión de las tres evaluaciones ciegas

| Métrica | Inicial | Segunda | Tercera |
| --- | ---: | ---: | ---: |
| Archivos evaluados | 614 | 598 | 584 |
| Archivos leídos | 55 | 460 | 580 |
| Tasa de lectura | 8,96 % | 76,92 % | 99,32 % |
| Rechazos por falta de soporte | 558 | 102 | 3 |
| Errores de formato | 1 | 36 | 1 |
| Excepciones inesperadas | 0 | 0 | 0 |
| Archivos exportados a JSON y SLD | 55 | 460 | 580 |
| Archivos exportados a GeoStyler | Sin medición | 460 | 580 |
| Estilos QML directos cargados en QGIS | 55 de 55 | 460 de 460 | 588 de 588 |
| Estilos QML cargados tras la ida y vuelta por GeoStyler | Sin medición | Sin medición | 588 de 588 |

El denominador de cada etapa refleja las muestras promovidas al conjunto de desarrollo. La tercera tasa supera la segunda en 22,39 puntos porcentuales, calculados antes de redondear. En la tercera evaluación los 580 archivos parseados generaron estilos en los cuatro formatos. El total de 588 estilos cuenta por separado las hojas de grupos. [Ejecución inicial](docs/heldout_eval.json) · [Segunda ejecución](docs/heldout_v2_eval.json) · [Tercera ejecución](docs/heldout_v3_eval.json)

Los tres rechazos quedaron registrados en los contextos de extensión, clase de leyenda y color. El error de formato se registró en text_options v4. El informe JSON conserva los contextos y desplazamientos exactos. Las comprobaciones de carga en muestras reales verifican la estructura de los estilos. La verificación RGB se hizo sobre geometrías y valores sintéticos controlados. [Cobertura y fidelidad por formato](FORMAT.md)

## Verificación del corpus completo posterior al análisis

Tras analizar los cuatro fallos de la tercera evaluación ciega, se corrigió el orden de los campos del relleno de líneas, la longitud de la cola de los marcadores compuestos, el final de la capa de entidades con renderizador v3 y la lectura de llamadas de globo con geometría puntual en las opciones de texto.

La corrida posterior a las reauditorías incluyó los cinco archivos de samples/dev y los 614 de samples/heldout. Los 619 archivos tuvieron hashes SHA-256 distintos. Se leyeron y exportaron a QML, GeoStyler, SLD y JSON los 619 archivos (100,00 %), con cero rechazos por falta de soporte, errores de formato o excepciones inesperadas. QGIS 4.4.1-Auckland cargó con loadNamedStyle los 691 estilos QML directos y los 691 regenerados mediante GeoStyler. El total de estilos cuenta por separado las hojas de los grupos. [Resultados por archivo y estilo](docs/full_corpus_eval.json)

La cifra ciega congelada sigue siendo 580 de 584 (99,32 %). La verificación posterior al análisis incluye las muestras que motivaron las correcciones y las muestras de desarrollo. [Evaluación ciega congelada](docs/heldout_v3_eval.json)
