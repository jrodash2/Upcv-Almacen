# Cierre monetario único del artículo 675

La operación verifica los seis movimientos históricos, sus importes, los 1H F713539, F713546 y F713559, los requerimientos 867 y 884 y la reversión de F713546. La reversión debe dejar 0 unidades y Q411.60. Se admite el caso de seis filas y el caso en que le sigue únicamente el ingreso confirmado del 1H F713580 por 1,200 unidades a Q20.80, con importe de Q24,960.00. La existencia actual calculada por el sistema debe coincidir con las unidades actuales del Kardex. La ejecución exige confirmación de ese conteo físico, una cuenta activa del grupo Administrador autenticada por Django, justificación y referencia a un documento aprobado.

El importe de cierre es −Q411.60. Su registro es independiente y queda enlazado al artículo, la reversión y el administrador. Los reportes aplican el importe al saldo de la fila de la reversión, conservando los movimientos originales y su justificación. El Kardex de esta rama ofrecía web y PDF. La nueva exportación Excel usa las once columnas de la tabla web y se puede descargar desde la ruta relativa `kardex/<id-del-artículo>/excel/` del módulo, con sesión de Administrador o Almacén.

## Procedimiento en IIS

1. Respaldar el esquema y los datos PostgreSQL y restaurarlos en una copia. Revisar las migraciones aplicadas en la copia con la siguiente consulta de solo lectura.

   ```sql
   SELECT name, applied
   FROM django_migrations
   WHERE app = 'almacen_app' AND left(name, 4) BETWEEN '0062' AND '0066'
   ORDER BY applied;
   ```

   Si la copia conserva la migración `0064_despachos_valorizados`, validar primero la compatibilidad entre la versión que ejecuta IIS y sus restricciones. El código revertido de despacho espera un único Kardex por detalle y el esquema anterior de valoración permitió múltiples entregas. Verificar la copia restaurada antes de autorizar el ajuste en producción.

2. Desde `upcv_app`, con el entorno virtual de IIS activo y la configuración de PostgreSQL apuntando a la copia restaurada, verificar el esquema de la versión instalada y simular. Esta corrección reutiliza la bitácora existente y requiere las migraciones vigentes de cierre y valoración preventiva.

   ```powershell
   python manage.py check
   python manage.py migrate --check
   python manage.py conciliar_historico_675
   ```

   El comando sin argumentos abre una transacción de solo lectura. Muestra **Q411.60 − Q411.60 = Q0.00** en la reversión y, si existe F713580, **Q25,371.60 − Q411.60 = Q24,960.00** como saldo actual proyectado, con **1,200 unidades antes y después**. Copiar la huella de esa simulación. La huella incluye la evidencia de F713580 cuando está presente. Si ya existe un cierre o un ajuste previo, el comando lo detecta. Si hay otros movimientos posteriores, costos incompatibles o evidencia insuficiente, indica el motivo del bloqueo.

3. Para producción, esperar autorización expresa. Ejecutar de nuevo la simulación sobre la base de producción y contrastarla con el conteo físico y el acta. Durante la ventana aprobada, detener el Application Pool y los demás escritores de inventario. La ejecución bloquea el artículo y las tablas que usa para comprobar la evidencia. Si no obtiene los bloqueos a tiempo, termina sin guardar el ajuste.

   ```powershell
   python manage.py conciliar_historico_675 --ejecutar --huella '<huella de la simulación>' --usuario '<usuario administrador>' --documento '<referencia real del acta>' --justificacion '<justificación aprobada>' --fisico-verificado --conteo-fisico 1200
   ```

   Usar `--conteo-fisico 0` para el caso original de seis filas. La contraseña se solicita de forma interactiva. El comando verifica de nuevo los saldos, la huella y el conteo confirmado en la transacción de escritura.

4. Volver a ejecutar la simulación para consultar el registro existente. Verificar en web, PDF y Excel que se conservan las filas, los importes documentados y la justificación de la reversión. En ambos casos, la fila de reversión debe mostrar 0 unidades y Q0.00. En el caso de siete filas, el saldo tras F713580 debe ser de 1,200 unidades y Q24,960.00. Para verificar el arrastre de la reversión en el nuevo formato del PDF, seleccionar únicamente la fila de F713580 y confirmar que «VIENEN» muestra 0 unidades y Q0.00. La diferencia monetaria queda respaldada en la bitácora.
