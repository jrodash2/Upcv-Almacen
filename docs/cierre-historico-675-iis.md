# Cierre monetario único del artículo 675

La operación verifica los seis movimientos reportados, sus importes, los 1H F713539, F713546 y F713559, los requerimientos 867 y 884 y la reversión de F713546. Compara el saldo físico calculado por el sistema con las unidades en Kardex. La ejecución exige confirmación del conteo físico, una cuenta activa del grupo Administrador autenticada por Django, justificación y referencia a un documento aprobado.

El importe de cierre es −Q411.60. Su registro es independiente y queda enlazado al artículo, la reversión y el administrador. Los reportes aplican el importe al saldo de la fila de la reversión, conservando los movimientos originales y su justificación. El Kardex de esta rama ofrecía web y PDF. La nueva exportación Excel usa las once columnas de la tabla web y se puede descargar desde la ruta relativa `kardex/<id-del-artículo>/excel/` del módulo, con sesión de Administrador o Almacén.

## Procedimiento en IIS

1. Respaldar el esquema y los datos PostgreSQL y restaurarlos en una copia. Revisar las migraciones aplicadas en la copia con la siguiente consulta de solo lectura.

   ```sql
   SELECT name, applied
   FROM django_migrations
   WHERE app = 'almacen_app' AND left(name, 4) BETWEEN '0062' AND '0066'
   ORDER BY applied;
   ```

   Si la copia conserva la migración `0064_despachos_valorizados`, validar primero la compatibilidad entre la versión que ejecuta IIS y sus restricciones. El código revertido de despacho espera un único Kardex por detalle y el esquema anterior de valoración permitió múltiples entregas. Esta operación agrega una bitácora y no cambia dicha restricción, ni hace compatible por sí sola la operación habitual de IIS en ese escenario. La comprobación de esta tarea usó los dos esquemas locales y datos aislados. La copia de producción y la autorización están pendientes.

2. Desde `upcv_app`, con el entorno virtual y la configuración de la copia, aplicar únicamente la nueva migración aditiva. Esta migración crea la bitácora vacía.

   ```powershell
   python manage.py check
   python manage.py migrate almacen_app 0062_cierre_historico_675 --plan
   python manage.py migrate almacen_app 0062_cierre_historico_675
   python manage.py conciliar_historico_675
   ```

   El comando sin argumentos abre una transacción de solo lectura. Si la evidencia coincide, muestra **Q411.60 − Q411.60 = Q0.00**, **0 unidades antes y después** y una huella de la evidencia. Si encuentra un ajuste de la versión anterior, muestra su referencia, importe, saldo, usuario y fecha y termina sin crear otro. Si los costos persistidos contradicen el Kardex reconstruido, falta evidencia o cambió la secuencia, el comando bloquea la ejecución.

3. Para producción, esperar autorización expresa. Ejecutar de nuevo la simulación sobre la base de producción y contrastarla con el conteo físico y el acta. Durante la ventana aprobada, detener el Application Pool y los demás escritores de inventario. La ejecución bloquea el artículo y las tablas que usa para comprobar la evidencia. Si no obtiene los bloqueos a tiempo, termina sin guardar el ajuste.

   ```powershell
   python manage.py conciliar_historico_675 --ejecutar --huella '<huella de la simulación>' --usuario '<usuario administrador>' --documento '<referencia real del acta>' --justificacion '<justificación aprobada>' --fisico-verificado
   ```

   La contraseña se solicita de forma interactiva. El comando verifica de nuevo el saldo y la huella en la transacción de escritura.

4. Volver a ejecutar la simulación para consultar el registro existente. Verificar en Kardex las seis filas originales y un saldo final de cero unidades y Q0.00. Los importes de entradas y salidas conservan sus valores originales. La diferencia entre sus totales y el saldo final queda respaldada en la bitácora. El despliegue nunca ejecuta el ajuste por sí mismo.
