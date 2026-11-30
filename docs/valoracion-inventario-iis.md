# Valoración y conciliación de inventario

## Diagnóstico

| Flujo | Comportamiento anterior | Tratamiento actual |
|---|---|---|
| Formulario 1H y DetalleFactura | El detalle calculaba el total con su precio documentado. Su señal creaba una entrada incluso en borrador. El reporte descartaba las entradas de documentos sin confirmar. | Se conserva el ingreso en borrador vinculado, fuera de la valoración. La confirmación registra el importe y su fecha de efecto. Las facturas confirmadas quedan protegidas en las rutas de edición. |
| Kardex y despacho | Kardex guardaba las unidades y su saldo. La vista volvía a calcular el valor: costo unitario promedio redondeado a centavos por cantidad. El saldo físico consideraba parciales aún ausentes del Kardex. | Cada despacho nuevo guarda el importe de su incremento. Las reservas y los consumos mantienen sus propias reglas. Un parcial histórico que se completa puede contabilizar unidades aún ausentes del Kardex en esa fecha. Las incidencias de cobertura histórica quedan disponibles para auditoría. |
| Reversiones | El vínculo al original existía. El Kardex tomaba su costo, mientras que el Libro Mayor aplicaba su propia fórmula. | Se conserva el módulo de reversiones. Una salida restituye el importe exacto registrado o reconstruido. Una reversión de ingreso usa su costo documentado y requiere existencia libre, trazabilidad y un saldo consistente. |
| Asignación directa, división, ubicación y liberación | Las asignaciones y reservas registraban disponibilidad o compromisos administrativos. El despacho se registraba contra el requerimiento. | La valoración usa el movimiento físico y evita valorar nuevamente las transferencias internas. Un ajuste de valor no modifica estos registros. |
| Stock y Libro Mayor | La existencia del stock se calculaba con facturas confirmadas, Kardex y parciales. El Libro Mayor reconstruía costos de entrada y salida por separado. | El stock muestra el saldo monetario del Kardex y mantiene sus fuentes de cantidades. El Libro Mayor comparte los importes del Kardex y muestra ajustes en una columna de importe. Conserva los renglones 300–399. Un informe por departamento proyecta los movimientos de ese ámbito a costos globales y excluye los ajustes sin departamento. |

## Política implementada

El código previo evidencia el promedio ponderado móvil. La implementación conserva ese método y el costo documentado de los ingresos. La normativa interna de UPCV y la cuenta contable aplicable a ajustes no pudieron verificarse desde el repositorio. La autoridad administrativa debe validar el criterio antes de autorizar operaciones de cierre.

- Un movimiento nuevo guarda su importe en `Kardex.valor_movimiento`. Se divide el saldo monetario por las unidades con 38 dígitos de precisión, se multiplica por la cantidad y se redondea el importe total a centavos con `ROUND_HALF_EVEN`. El costo unitario mostrado a dos decimales es informativo. La salida que agota la existencia toma el valor pendiente del inventario.
- Los importes históricos que nunca se persistieron se reconstruyen con el criterio previo del Kardex. Las migraciones no recalculan ni sobrescriben esos movimientos. Si un importe histórico no tiene respaldo suficiente, la auditoría identifica la situación para revisión.
- Las entradas conservan su factura, folio, nomenclatura y registros individuales. Una salida explícitamente enlazada a su factura usa el costo identificado si es compatible con los saldos. La distribución de un 1H a una división acredita disponibilidad y por sí sola no identifica un lote despachado. Una reversión de ingreso se detiene ante asignaciones documentadas, compromisos, despachos posteriores sin revertir o un saldo inconsistente. La anulación administrativa de un ingreso ya utilizado necesita evidencia y una resolución fuera de la reversión simple.
- El modelo no crea un flujo nuevo de devoluciones. Una restitución vinculada a la salida original usa Reversiones y repone su valor exacto. Si el caso requiere una corrección documental, corresponde identificar el documento y el tratamiento aprobado antes de contabilizarlo.
- Cuando el saldo es cero y queda un importe, se exige resolverlo antes de reabrir el stock. Con saldo físico consistente, un Administrador puede autorizar un ajuste con evidencia para cerrar un residuo. Para existencias con valor cero o negativo, debe ingresar el valor total positivo que acredita el documento. Un descuadre de unidades, de vínculos de reversión o de documentos requiere primero revisión.
- `ConciliacionValoracion` conserva la detección y su huella. `DecisionConciliacion` conserva revisiones y rechazos. `AjusteValoracion` registra saldo anterior, importe firmado, saldo posterior, usuario, fecha y documento. El ajuste se incorpora como línea de cantidad cero en Kardex y Libro Mayor. El documento de respaldo permite una eventual conciliación con contabilidad externa.

## Artículo 675

El Kardex reconstruido tiene entradas por **Q45,240.00** y salidas por **Q44,828.40**. Ambas cantidades suman 1,880 unidades. Tras el primer par de movimientos, la existencia partió de cero y recibió 1,260 unidades con valor de Q26,640.00.

- El despacho histórico de 60 unidades se calculó a Q21.14 por unidad y totalizó Q1,268.40.
- La reversión del ingreso de 1,200 unidades retiró Q24,960.00 a costo original.
- El saldo es **Q26,640.00 − Q1,268.40 − Q24,960.00 = Q411.60**. Usar el promedio sin redondeo unitario arrojaría Q1,268.57 para un despacho nuevo equivalente. La diferencia de Q0.17 explica solo el efecto del redondeo. El resto proviene de retirar un ingreso a su costo original después de haber despachado unidades al promedio.
- La corrección prevista, si se aprueba un acta, es un ajuste de **−Q411.60** con cero unidades. Los seis movimientos, sus valores históricos reconstruidos y la justificación de la reversión permanecen en el Kardex.

## Despliegue en Windows Server con IIS

1. Respaldar PostgreSQL y la versión desplegada. Validar las migraciones y los reportes en una copia de pruebas. Durante el cambio, detener el Application Pool que atiende Almacén para evitar escrituras con versiones mezcladas.
2. Desplegar Python, plantillas y migraciones juntos. Desde la carpeta real `upcv_app`, usar el Python del entorno virtual configurado para IIS y la conexión PostgreSQL del servidor. Conservar la configuración FastCGI y las bibliotecas PDF del despliegue vigente. No hay paquetes Python nuevos.

   ```powershell
   python manage.py check
   python manage.py makemigrations --check --dry-run
   python manage.py migrate --plan
   python manage.py migrate --noinput
   python manage.py auditar_valoracion_inventario --codigo 675
   ```

3. Iniciar el Application Pool y verificar el formulario de acceso. Con sesión Administrador, comprobar Kardex, Reportes → Conciliación de inventario y las exportaciones. Revisar el rango 300–399 del Libro Mayor. Hacer la verificación de escrituras con datos aislados.
4. El comando anterior es de solo lectura. Para incorporar una incidencia histórica al reporte, usar `python manage.py auditar_valoracion_inventario --codigo 675 --registrar`. Registra la detección sin aplicar un ajuste. La autorización del ajuste ocurre en el detalle de la incidencia con el acta de respaldo.
5. Una vez que se hayan registrado importes o ajustes con la versión nueva, no revertir las migraciones como parte de un rollback de código. Conservar los registros y acordar la recuperación con el responsable del respaldo y el cierre contable.

La validación automatizada se ejecuta en PostgreSQL con `python manage.py test almacen_app --noinput`. El despliegue y la validación en IIS requieren acceso al servidor. La prueba del 675 usa datos aislados.

## Inventario de cambios

- Motor y persistencia en `valoracion_inventario.py`, `models.py` y las migraciones `0062_valoracion_inventario` a `0066_decisiones_conciliacion`.
- Entradas, despachos y controles de edición en `confirmacion_1h.py`, `signals.py`, `views.py`, `admin.py` y `management/commands/cargar_productos.py`.
- Rutas y reportes en `urls.py`, `vistas_valoracion.py` y el comando `management/commands/auditar_valoracion_inventario.py`.
- Plantillas en `templates/almacen/`: `base.html`, `detalle_requerimiento.html`, `historial_kardex.html`, `pdf_kardex.html`, `stock_formulario_1h.html`, `libro_mayor.html`, `libro_mayor_movimientos.html`, `libro_mayor_pdf.html`, `conciliaciones.html`, `tabla_conciliaciones.html`, `detalle_conciliacion.html` y `conciliacion_pdf.html`.
- Pruebas en `test_valoracion_inventario.py`, `tests.py`, `test_disponibilidad.py` y `test_formatos_cantidades.py`. Las pruebas preexistentes de reversión y Kardex usan facturas confirmadas y reutilizan el grupo Gestor que crea la migración.
