# Cotizaciones de servicios · Arco Iris

Esta herramienta para Windows lee las partidas, compara importes y rellena una pantalla nueva en el ERP local. La lectura y los cálculos se ejecutan en la computadora. No usan servicios de IA ni requieren tokens. La versión entregada **solo precarga para revisión**. Nunca crea, actualiza ni elimina cotizaciones.

## Uso diario

1. Arrastra uno o varios archivos sobre **Revisar.cmd**. Con doble clic se procesan todos los PDF, XLSX y XLSM de esta carpeta. También admite una carpeta sin recorrer subcarpetas.
2. Deja en blanco el tipo de cambio para respetar el documento. Para mostrar el total en dólares, introduce soles por dólar según la [consulta oficial de SUNAT](https://e-consulta.sunat.gob.pe/cl-at-ittipcam/tcS01Alias). La consulta es manual. La opción de redondear hacia arriba a la siguiente décima convierte tanto 3.58 como 3.52 en 3.60, y conserva 3.60. Úsala solo si corresponde a la política comercial. Se asume que los precios de las partidas están en soles. El programa rechaza importes marcados en dólares.
3. Se abre el informe local, o la carpeta **Revision** si hay varios. Cada archivo tiene su propio HTML. Un nuevo procesamiento del mismo nombre sustituye ese informe. Usa nombres distintos si deseas conservar versiones. Los informes incluyen datos del cliente, consérvalos en un lugar de acceso restringido.
4. Revisa los importes y filtra las filas. Si estás en la red de la empresa y quieres ver la digitación, vuelve a la ventana del programa, responde **s** y completa el área y el servicio si faltan. Los valores indicados se aplican a todos los documentos del lote que carecen de ellos. Separa lotes con criterios distintos.
5. Ingresa tu usuario y clave del ERP en la consola. La contraseña se solicita sin eco y no se guarda en ningún archivo. Mantén abierta la consola mientras revisas Chrome. Actualiza el informe HTML después de la precarga para consultar las diferencias observadas en el ERP.
6. Cierra las pestañas para descartar la revisión. Recargar también pierde el contenido. Para repetir el proceso vuelve a ejecutar el programa.

El sistema abre una sesión temporal separada. Solo el inicio de sesión permite un POST. Los catálogos y la búsqueda por código son consultas de lectura. El programa únicamente rellena `/Venta/CotizacionServicio/Nuevo` vacío, oculta el botón de guardar, bloquea el envío y comprueba lo que el ERP interpreta mediante `nuevo.ObtenerModelo()`. La sesión de revisión es de solo lectura y no admite navegar por el resto del ERP. La conexión local del ERP es HTTP. Úsala solo en la red de confianza de la empresa.

## Archivos compatibles

- **Excel**. Una tabla con descripción, unidad de medida, cantidad o metrado y precio unitario. Puede incluir ítem, agrupador, código de servicio y parcial. Encima de la tabla pueden ir etiquetas y sus valores, por ejemplo RUC, cliente, fecha, área, asunto, gastos generales, utilidad, forma de pago y validez. Las fórmulas requieren resultados previamente calculados en Excel. El programa no ejecuta macros. Para varias hojas compatibles indica `--hoja`. Los casos de prueba son sintéticos. Aún falta contrastar los libros reales de la empresa.
- **PDF del ERP**. Informe de seis columnas con texto seleccionable, agrupadores y totales como el ejemplo de SIGMA. Se conservan las partidas repetidas.
- **Propuesta comercial en imágenes**. Plantilla de CONELSUR con cuadros de seis columnas y resumen de seis renglones. Requiere las dimensiones, tipografías y separadores compatibles. Las cifras se reconocen mediante plantillas de dígitos y los textos mediante tipografías locales y OCR de Windows. Una captura reescalada o un PDF escaneado en papel puede necesitar otro lector. No se infieren precios a partir de totales.

Cada precio directo se representa como un único concepto en **Otros**. No se reconstruyen presupuestos desglosados en jornales, materiales o equipos, ni recargos de tamaño o condición de pago. Los códigos de servicio se contrastan con el catálogo.

## Unidades al crear o completar

El programa consulta las unidades activas del ERP y muestra los cambios en **Ver cambios por partida** antes de enviar. El Excel original se conserva.

- Para M se usa M2 cuando está disponible. Solo cambia la etiqueta. Comprueba que el metrado corresponda a una superficie. Si el ERP admite ambos códigos, puedes desactivar el cambio en las opciones de la cotización.
- Las abreviaturas equivalentes usan el código del catálogo. Por ejemplo, si el catálogo contiene UNID y el archivo indica UND., se conserva la cantidad y se registra UNID.
- HH, SC/D y las unidades sin equivalencia se registran como 1 global por partida. El precio global es el metrado por el precio unitario en soles, con sus decimales. Una partida que ya venía en GLB conserva su cantidad y precio.
- La comparación al completar usa estas mismas unidades. Si una partida guardada contiene un código retirado, hay que revisar su reemplazo antes de enviar cambios. Un catálogo incompleto o la falta de la unidad global necesaria detienen la preparación.

## Agrupadores y ficha guardada

Las filas sin cantidad ni precio pueden ser títulos. Los renglones en blanco solo separan secciones. En un título compuesto, los ceros finales de la numeración indican el nivel. Por ejemplo, 2.03.00 y 2.03.05 producen **OBRAS DE CONCRETO ARMADO - ESCALERAS CON IP** para las partidas 2.03.05.xx. Un capítulo simple como «2 ESTRUCTURAS» se aplica a sus partidas directas. El siguiente título independiente lo sustituye. Si una fila numerada en .00 tiene precio y abre un subgrupo, se cuenta una sola vez.

Para comparar, responde **s** cuando el programa pregunte por la ficha guardada o añade `--cotejar` a `--erp` o `--comprobar`. Se requiere el mismo código y RUC. El programa consulta la ficha sin hacer cambios. Abre la sección **Comparación con la ficha guardada** del informe actualizado. Las coincidencias por cantidad, precio y orden son orientativas. Una fila repetida, movida o con precio distinto puede quedar sin par. La comparación no reemplaza ningún importe ni agrupador del archivo.

En **Partidas** puedes filtrar por agrupador y ver la suma de los parciales de ese grupo. En la precarga, el nombre completo del agrupador se muestra en la primera columna de datos.

## Descripciones

La importación elimina espacios repetidos y une las líneas que se cortaron por el ancho de la tabla. Mantiene las viñetas explícitas y recompone códigos como `UC-02` si el PDF los dividió después del guion. Se separan las palabras tras las comas, respetando los números decimales y los separadores de millares. El programa comprueba que se conserve la secuencia de todos los caracteres salvo los espacios en blanco. Los paréntesis sin pareja se señalan en el informe sin añadir ni quitar signos.

La altura de las descripciones se ajusta al contenido en la vista temporal. Con `--comprobar` el programa también comprueba en **Otros** las filas con comillas, apóstrofos, símbolos de grados, diámetro o ampersand.

## Cómo interpretar diferencias

En el informe local sin conexión, la opción `--m-como-m2` cambia la etiqueta `M` por `M2` y habilita el filtro «Cambio de M a M2». Sin esta opción, el informe conserva las unidades del documento. La preparación del formulario del ERP aplica las reglas de su catálogo.

- La suma de parciales utiliza las cifras impresas. El cálculo independiente suma cantidad por precio sin redondear entre partidas. Gastos y utilidad se aplican sobre ese costo. Después se resta el descuento. El IGV del informe se calcula por separado.
- **Diferencias de cálculo** compara el parcial de origen con el producto decimal redondeado a dos posiciones. **Diferencias en ERP** aparece después de la conexión y compara con lo que muestra cada fila del navegador. Pueden existir diferencias de un céntimo por la aritmética de JavaScript.
- Los avisos y las diferencias permanecen visibles. No se corrigen importes ni se descartan duplicados automáticamente. Si hay diferencias, solicita el libro original para revisar los decimales y partidas faltantes.
- Que todas las filas estén en pantalla no demuestra que el servidor acepte una solicitud de ese tamaño. El envío no está implementado ni se ha probado.

## Ejecución por consola

En esta máquina `Revisar.cmd` detecta el entorno local. Para usar Python propio en otra computadora con Windows, instala Python 3.12, Chrome o Edge, las fuentes Arial y el reconocimiento de texto en español de Windows. Crea un entorno dentro de la carpeta del proyecto.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe cotizaciones.py "C:\Cotizaciones\Lote"
.\.venv\Scripts\python.exe cotizaciones.py "obra.xlsx" --hoja "Presupuesto" --ver
.\.venv\Scripts\python.exe cotizaciones.py "obra.xlsx" --area "Servicios Industriales" --servicio "OBRAS CIVILES" --erp
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`--tc 3.58 --decima` calcula una presentación en dólares con redondeo hacia arriba. `--comprobar` hace la precarga en el ERP sin mostrar ni conservar la ventana. `--navegador msedge` usa Edge. El modo sin opciones genera informes sin conectarse al ERP.

