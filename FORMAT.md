# Formato y compatibilidad

## Contenedor binario .lyr

El lector reconoce MS-CFB v3 y v4, con sectores de 512 y 4096 bytes. Comprueba los índices, los ciclos, los tamaños y la asignación exclusiva de sectores en FAT, DIFAT, MiniFAT, directorio, miniflujo raíz y flujos de datos. Los objetos numerados incluyen un CLSID COM de 16 bytes, un identificador de 32 bits y una versión de 16 o 32 bits según la clase. Las referencias reutilizan el CLSID y el identificador. Los objetos incrustados prescinden del identificador. Las cadenas habituales usan longitud en bytes y UTF-16LE. Los nombres de rampa usan longitud en caracteres en los registros que así lo especifican.

| Componente | Cobertura |
| --- | --- |
| Capas vectoriales | FeatureLayer v17, v22, v23, v25 y v34 con las variantes verificadas de shapefile y geodatabase de archivos. La cola v22 conserva el texto HTML de la descripción y contiene 24 bytes adicionales. |
| Grupos | GroupLayer v9 con hijos consecutivos y v12 con longitud de 64 bits por hijo. La cola v9 tiene 18 bytes antes de la opacidad. El valor −1 representa opacidad sin asignar. |
| Renderizadores | SimpleRenderer v2, ClassBreaksRenderer v5 y UniqueValueRenderer v2, v3 y v5. Se leen los campos de rotación y expresión, los nombres y las rutas de estilo y el registro opcional RandomColorRamp v1. |
| Marcadores | Círculo, cuadrado, cruz, aspa y rombo. Símbolos multicapa, de carácter y de flecha. |
| Líneas | Simples, multicapa, cartográficas, con marcadores y con trazos transversales. MarkerLine v2 termina con 33 bytes. Los elementos de decoración admiten marcadores de distintos tipos y una secuencia de posiciones. |
| Rellenos | Simples, multicapa, tramados por líneas, con marcadores y con degradado. Las colas v1 de MultiLine y MultiFill ocupan 8 bytes por capa de símbolo. |
| Ráster | RasterLayer v11 con RasterDatasetName v2. Clasificación y estiramiento v4, rampas algorítmicas y de varias partes. |
| Metadatos | FieldInfo v1 a v4, sistemas de coordenadas v2, v3 y v6, consultas de definición y etiquetas, descripciones HTML y registros de relaciones MemoryRelationshipClass y TableName v1. El bloque PropertySet v0 carece de cuerpo dentro de TableName. |
| Colores | Lab D65 y CMYK, con conversión a sRGB y conservación de transparencia. |

Las estructuras internas de plantillas de edición y Maplex se recorren en las variantes delimitadas verificadas. Un CLSID o una versión binaria desconocidos producen un error explícito en los puntos donde se interpretan los objetos. El lector conserva referencias a las fuentes de datos sin abrirlas. En .lyr y .lyrx la jerarquía admite hasta 64 niveles y 10 000 capas, incluidas las apariciones repetidas. Los hijos v12 limitan las lecturas a su propio registro sin copiar el prefijo del búfer.

Las rutas del directorio MS-CFB admiten hasta 64 componentes. En los grupos v9 el formato carece de una longitud por hijo y las búsquedas heurísticas usan el límite del grupo.

## Disenos de impresion .pagx y plantillas .qpt

parse_pagx acepta un CIMLayoutDocument con layoutDefinition o un CIMLayout directo. Lee medidas en pulgadas, milimetros, centimetros y puntos, y convierte el origen inferior izquierdo de la geometria de pagina al origen superior izquierdo del modelo. Los grupos conservan sus hijos y el JSON de inspeccion conserva las propiedades de cada elemento. En modo flexible, los elementos no admitidos o invalidos se omiten con un aviso. [Especificacion publica de CIM](https://github.com/Esri/cim-spec/blob/main/docs/v3/CIMDocument.md#cimlayoutdocument)

to_qpt crea paginas, marcos de mapa, etiquetas, leyendas, escalas graficas, imagenes, formas, polilineas y grupos nativos de QGIS. La rotacion de camara cambia de signo para ajustarse a la convencion de QGIS. La extension explicita tiene prioridad sobre la estimada a partir del centro y la escala cuando se conocen las unidades del CRS. Las leyendas, escalas y flechas mantienen sus vinculos a los marcos. [Camara de ArcGIS Pro](https://doc.esri.com/en/arcgis-pro/latest/arcpy/mapping/camera-class.html) · [API de QgsLayoutItemMap](https://api.qgis.org/api/classQgsLayoutItemMap.html)

La plantilla usa las capas del proyecto receptor. Las polilineas conservan sus vertices, el color y el ancho del trazo, y cada trayecto se exporta como un elemento editable. Los poligonos se representan con su rectangulo envolvente y la flecha de norte con un SVG de QGIS. Las referencias a imagenes se conservan, con soporte para imagenes que ya vienen codificadas en base64. Los estilos Esri detallados, las expresiones de texto dinamico y las series de mapas quedan fuera de esta conversion. Se verifico la carga de la plantilla con QgsPrintLayout en QGIS 4.4.1.

## Documentos binarios de ArcMap .mxd y .mxt

parse_mxd acepta bytes o una ruta a un contenedor MS-CFB con flujo Maps. read_layer usa la presencia de Maps y la ausencia de Layer para detectarlo. Los dos tipos de archivo se identifican como mxd en LayerDocument. Cada mapa raiz se devuelve como GroupLayer con su nombre y su referencia espacial. Los mapas insertos se conservan como grupos dentro de su mapa contenedor.

Maps empieza con un contador de mapas raiz de 32 bits. Cada definicion Map v51 contiene el CLSID, el ID de 32 bits, la version de 16 bits, el nombre UTF-16LE con prefijo de longitud, la cabecera espacial HI=(2, 0), el sistema de coordenadas numerado y el contador de capas de 32 bits. Cada capa lleva una etiqueta u16 de valor 2, una longitud u32 y un reservado u32 de valor 0. La longitud cubre solo la carga IPersistStream. Las capas y los mapas comparten la secuencia de IDs, incluidas las referencias a objetos de mapas anteriores. Los archivos .lyr independientes empiezan en ID cero.

El bloque de graficos v6 sigue a las capas. El lector comprueba su cabecera y el marcador de fin de mapa. El caso de un mapa inserto lleva una referencia al mapa contenedor y una cabecera de visualizacion antes de su definicion. Las referencias tras el inserto pueden llevar un bloque de visualizacion predeterminado con diez escalas. El lector conserva los CRS numerados que reaparecen como referencias en capas posteriores. El resto de los graficos, la composicion de pagina y los ajustes de edicion quedan fuera del modelo de estilos.

| Registros observados en Maps | Variantes |
| --- | --- |
| Renderizadores vectoriales | Simple v3, valores unicos v5 con indicadores por campo y cortes de clase v8 |
| Simbolos | Marcador multicapa v3, marcador de caracter v4 y cola por componente en linea multicapa v2 |
| Raster | Capa v17, origen v4, clasificacion v5, estiramiento v9 y tres canales v9 |
| Rampas y metadatos | Rampa multiparte v2 con pesos, estadisticas v5, sistema geografico v7 y CRS sin asignar v0/v3 |

El modo estricto produce un error con el nombre del flujo, el desplazamiento y el contexto disponible para objetos o estructuras incompatibles. strict=False permite omitir capas con fallos dentro de un registro delimitado y devuelve los avisos en LayerDocument.warnings. Un fallo que impide delimitar el flujo Maps detiene la lectura en ambos modos.

Las pruebas de ArcMap usan las tres muestras de desarrollo en samples/v02_dev/mxd. La variable LYR_MXD_DEV_SAMPLES permite indicar ese directorio desde un worktree aislado. LYR_QGIS_PYTHON selecciona el lanzador que verifica la carga de los estilos con loadNamedStyle.

## Documento CIM .lyrx

El lector acepta JSON UTF-8 con BOM opcional. Comprueba el tipo de documento y la versión principal de CIM, resuelve referencias internas y detecta ciclos. Admite capas vectoriales, ráster y grupos. Conserva la fuente, las escalas, la opacidad, la extensión, la referencia espacial y las clases de etiquetas en las estructuras compatibles.

La simbología admite trazos y rellenos sólidos, marcadores vectoriales rectangulares o circulares y marcadores de carácter con su fuente y anclaje absoluto. CIMGeometricEffectDashes aporta una secuencia de guiones y espacios en puntos, conservando los segmentos positivos. CIMMarkerPlacementAlongLineSameSize aporta el intervalo, el desplazamiento longitudinal y transversal y el indicador de rotación respecto a la línea. El lector invierte las capas de símbolo de polígono y línea para dibujarlas de abajo hacia arriba en QGIS.

En modo estricto, los tipos CIM desconocidos, las versiones principales ajenas a CIM 1, 2 y 3 y las URI de capa duplicadas producen un error. El modo tolerante avisa de las URI duplicadas y conserva la primera definición. Se rechazan números no finitos, incluidos los que llegan como texto en campos numéricos o resultan de sumar los pesos de una rampa. Los errores de lectura pueden incluir stream_name, offset, clsid, version y feature.

## Mapas .mapx y proyectos ZIP .aprx

parse_mapx resuelve las URI de capas del CIMMapDocument en el orden del mapa y aplica las comprobaciones de jerarquía de .lyrx. parse_aprx admite proyectos ZIP con documentos .mapx o JSON CIMMapDocument/CIMMap autocontenidos. Cada mapa se convierte en un grupo. El lector comprueba las rutas de los miembros y limita el número de entradas y el tamaño descomprimido del JSON. Los archivos se leen dentro del ZIP sin extraerlos al disco. La importación de proyectos se limita a mapas con sus definiciones de capa disponibles en el propio JSON.

Las pruebas de los 14 archivos p?blicos buscan samples/open_public de forma predeterminada. CARTOPORT_OPEN_PUBLIC_SAMPLES indica otro directorio del mismo corpus y LYR_QGIS_PYTHON activa la comprobaci?n en QGIS 4.4.1.

## Bibliotecas .stylx y estilos QGIS

parse_stylx consulta CLASSES, ITEMS, meta y el recuento de BINARIES en SQLite de solo lectura. Conserva nombre, categoría, etiquetas, clave y clase. Admite colores RGB, HSV, CMYK, gris y Lab, rampas lineales, algorítmicas, multipartes, fijas y HSV aleatorias, y símbolos de punto, línea, polígono y texto. Las cuadrículas, flechas de norte, escalas y ajustes de colocación de etiquetas se registran como omisiones. El modo tolerante también omite elementos malformados o incompatibles.

to_qgis_style_xml convierte colores individuales en rampas constantes y las rampas HSV aleatorias en paletas reproducibles de 16 colores. Exporta los formatos de texto con fuente, tamaño, relleno y halo compatibles. Los nombres repetidos reciben un sufijo numérico por tipo de entidad. Los símbolos con todas las capas deshabilitadas se conservan como entradas transparentes. [Especificación CIM de Esri](https://github.com/Esri/cim-spec) · [API de QgsStyle](https://api.qgis.org/api/classQgsStyle.html)

## GeoStyler de ida y vuelta

parse_geostyler acepta bytes UTF-8 o una ruta. Puede reconstruir un estilo individual o el conjunto de estilos por ruta que devuelve to_geostyler_layers. La extensión de jerarquía conserva el orden, los grupos vacíos, la visibilidad, la opacidad y las escalas propias. Los estilos individuales del mapa llevan las propiedades acumuladas. La extensión de marcadores tipográficos conserva el estilo de la fuente y los factores de escala. read_layer autodetecta .lyr, .mxd/.mxt, .lyrx, GeoStyler JSON y SLD por contenido.

Los simbolizadores Fill, Line y Mark generan capas de símbolo. Text se convierte en una clase de etiqueta y Raster conserva selección de bandas, color de NoData y colorización por rampa, intervalos o valores. Los filtros de igualdad, sus conjunciones y disyunciones forman categorías. Una negación representa el símbolo por defecto cuando abarca la unión de las categorías. Las clases graduadas conservan por separado la inclusión de los límites inferior y superior. El lector convierte píxeles CSS a puntos. La opacidad general multiplica el alfa del color y la opacidad específica del relleno o del contorno. El intervalo ráster exportado distingue el mínimo de los cortes de clase.

En GraphicFill, el producto de opacity y fillOpacity multiplica tanto el alfa del marcador como el de su trazo. La extensión cartoPortBackgroundOpacity conserva la opacidad independiente del fondo en estilos exportados por LYR. Una regla de simbología incondicional junto a reglas filtradas produce un error en modo estricto. El modo tolerante la omite y avisa.

## Lectura de SLD 1.0.0 y 1.1.0

parse_sld acepta XML UTF-8 o UTF-16 con BOM, texto XML o una ruta. Exige el espacio de nombres SLD en la raíz, una versión compatible y espacios de nombres reconocidos en los hijos. Dentro de Filter exige OGC o FES. Rechaza filtros vacíos, varios filtros en una regla y resultados no finitos al calcular los extremos y las posiciones relativas de una rampa. Conserva como texto todos los literales de PropertyIsEqualTo. Con matchCase="false", el modo estricto produce un error y el tolerante avisa y aplica una comparación sensible a mayúsculas. Lee estilos de usuario de NamedLayer y UserLayer. Los parámetros CssParameter y SvgParameter aportan colores, opacidad y medidas en píxeles, que se convierten a puntos. El lector admite símbolos de punto, línea y polígono, incluidas marcas tipográficas y patrones de relleno o trazo. Las reglas de igualdad y de rango se interpretan como categorías o clases graduadas cuando se ajustan al modelo. TextSymbolizer aporta la configuración de etiquetas y los denominadores se registran en la escala de la capa.

El lector admite selección de canales RGB y escala de grises, así como mapas ráster de rampa, intervalos y valores. En SLD 1.0.0 la rampa usa el modo predeterminado del estándar OGC y omite el atributo type. Para clases discretas y valores exactos, type="intervals" y type="values" usan la extensión de GeoServer. Para describir ambos modos con elementos del estándar OGC, usa SE 1.1 con Categorize o Recode. Las instrucciones de procesamiento de LYR guardan el mínimo explícito, NoData y, en SE 1.1, la opacidad individual de cada clase para la ida y vuelta. Un cliente que ignore esas instrucciones puede mostrar diferencias en los límites, los píxeles NoData o la transparencia. La lectura de un Categorize externo conserva los intervalos abiertos y la pertenencia de los cortes. [Especificación OGC SE 1.1](https://docs.ogc.org/is/05-077r4/05-077r4.pdf#page=53)

En SLD, ElseFilter representa el símbolo por defecto de categorías compatibles del mismo FeatureTypeStyle. Si la conversión ampliaría su alcance o se usa en TextSymbolizer, el modo estricto produce un error y el tolerante omite esa simbología o etiqueta y avisa. En ambos lectores, las escalas incompatibles entre reglas producen un error en modo estricto y una advertencia en modo tolerante, que conserva la escala de la primera regla. El modo tolerante omite negaciones arbitrarias de reglas de simbología y emite una advertencia.

## Exportación y fidelidad

- JSON conserva la jerarquía, los componentes originales de los colores, los valores sRGB y las referencias de origen.
- QML genera un estilo por hoja de grupo. Usa milímetros para las medidas y capas nativas de QGIS para líneas tramadas, patrones de relleno y degradados. Las reglas de etiquetas traducen los identificadores SQL a expresiones QGIS. Las categorías de varios campos distinguen NULL, cadena vacía y texto con apariencia numérica. Si dos valores distintos aún producen la misma clave, la exportación devuelve un error. Los intervalos con extremos que el renderizador graduado de QGIS no puede representar usan RuleRenderer, con comparaciones explícitas para cada límite. Las posiciones terminales de las decoraciones se trasladan a vértices y las intermedias al centro. La colocación repetida se representa mediante el intervalo resultante.
- GeoStyler usa reglas, escalas y medidas en píxeles CSS. Los degradados de polígonos se aproximan con el primer color de la rampa. Los rellenos de marcadores conservan las marcas, con separación aproximada al reconstruirse. Los estilos exportados incorporan la opacidad y las escalas aplicables de los grupos.
- SLD genera capas con nombre en SLD 1.0 o SLD/SE 1.1. Emite GraphicFill y GraphicStroke para patrones y aproxima los degradados con el primer color de la rampa. SLD 1.0 usa ColorMapEntry. SLD 1.1 usa Interpolate, Categorize o Recode según el colorizador.

Los filtros de etiquetas admiten comparaciones, predicados de nulos, AND, OR, NOT y paréntesis. QML y SLD rechazan caracteres prohibidos por XML 1.0 en los valores que serializan. Los marcadores tipográficos requieren la fuente correspondiente. La ida y vuelta conserva la simbología representable. Los estilos GeoStyler carecen de los metadatos del origen ArcGIS, como las conexiones y referencias espaciales.

## Validación

QGIS 4.4.1-Auckland cargó los estilos directos y los reconstruidos mediante GeoStyler. Las pruebas renderizaron polígonos, líneas, puntos y un ráster sintético con QgsMapSettings y QgsMapRendererSequentialJob y comprobaron los valores RGB de QImage.

La tasa de lectura ciega pasó de 8,96 % a 76,92 % y a 99,32 % en la tercera evaluación, sobre 584 archivos. [Informe de evaluación](REPORT.md)

La verificación posterior al análisis cubrió 619 archivos únicos de desarrollo y reserva. Se leyeron y exportaron los 619 (100,00 %). QGIS 4.4.1 cargó 691 estilos QML directos y 691 estilos regenerados desde GeoStyler. La tercera evaluación ciega conserva su cifra congelada de 580 de 584 (99,32 %). [Verificación del corpus completo](docs/full_corpus_eval.json)
