# Prevención de descuadres de valoración

Las entradas 1H confirmadas conservan el importe del documento. Las salidas nuevas usan el promedio ponderado móvil del artículo completo y redondean su importe total a centavos con Decimal y ROUND_HALF_EVEN. Si una salida ordinaria agota las unidades, se imputa todo el valor pendiente a esa salida. Cada entrega parcial guarda su incremento y su importe. El identificador acumulado evita duplicar el movimiento al reenviar un despacho.

Una reversión conserva el importe original y requiere existencia y trazabilidad consistentes. Si deja cero unidades y el residuo es atribuible a ella, se registra una compensación de signo contrario, de forma atómica con la reversión. La bitácora `CompensacionInventario` guarda la reversión, el usuario, la fecha, la justificación, el saldo anterior, el importe y el saldo posterior. La compensación se refleja en la columna de saldo existente. Los importes de entradas y salidas y la numeración de Kardex se conservan.

Kardex web, PDF y Excel, stock valorizado y Libro Mayor consumen la misma valoración. El Libro Mayor mantiene sus renglones 300–399. En los informes filtrados por departamento, una compensación global queda en el ámbito global y los despachos conservan su importe contabilizado. Las transferencias administrativas conservan sus cantidades y reglas. Un saldo previo incompatible, como un despacho parcial histórico sin movimiento de respaldo, se bloquea y queda para revisión documental.

El cierre histórico del 675 sigue en su bitácora original. Las migraciones agregan las tablas de importes y compensaciones y el identificador de cada entrega. En la base con la restricción de una salida por detalle, la migración la retira para permitir entregas incrementales. En el esquema que ya había eliminado esa restricción con `0064_despachos_valorizados`, conserva el esquema existente. Los campos e importes y ajustes que agregó la versión de valoración anterior se leen como históricos. Las migraciones no contabilizan ajustes, ni actualizan importes, cantidades o conciliaciones anteriores.

## Despliegue IIS

1. Respaldar PostgreSQL y probar en una copia con la misma configuración de IIS. Verificar el historial de migraciones, los despachos parciales existentes y el cierre histórico del 675 mediante la simulación de solo lectura.
2. Detener el Application Pool y los demás escritores de inventario antes de desplegar los archivos. Usar el entorno virtual de IIS y ejecutar desde `upcv_app`.

   ```powershell
   python manage.py check
   python manage.py makemigrations --check --dry-run
   python manage.py migrate --plan
   python manage.py migrate --noinput
   python manage.py conciliar_historico_675
   ```

   Usar nombres completos si se ejecuta una migración específica. En una base que recibió la versión anterior pueden existir nombres antiguos con la misma numeración. Si la simulación indica que existe un cierre histórico, usar su referencia para contrastar el PDF del 675.

3. En la copia, validar ingreso confirmado, despacho parcial y completo, reversión autorizada y los tres formatos del Kardex. Verificar las reservas y el rango del Libro Mayor. Una vez autorizado el despliegue, reciclar el Application Pool y verificar esas consultas en IIS. No crear movimientos de prueba en producción.
4. Planificar cualquier reversión por separado. Volver a imponer la unicidad anterior puede fallar o invalidar entregas parciales legítimas. Una vez emitidos los primeros importes o compensaciones, preservar las tablas nuevas y la evidencia antes de resolver la compatibilidad entre versiones.
