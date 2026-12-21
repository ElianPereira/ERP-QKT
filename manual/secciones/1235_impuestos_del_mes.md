---
titulo: Declaración mensual y pago de impuestos
capitulo: Contabilidad
orden: 1235
roles: [CONTADOR, DIRECCION]
---
El contador presenta cada mes la declaración de IVA e ISR en el SAT y manda el **acuse** con la línea de captura. El sistema lo lee solo, avisa a la Dirección por WhatsApp cuánto pagar y hasta cuándo, y registra el pago.

:::rol CONTADOR
### Qué mandar cada mes

A **impuestos@quintakooxtanil.com**, en uno o varios correos:

1. **Acuse** de la declaración mensual con su línea de captura (PDF).
2. **Facturas de ingreso** del mes en un ZIP sin contraseña, con el **XML** de cada una (el PDF es opcional). El sistema liga cada factura con su solicitud.
3. **Factura de tus honorarios**: XML y PDF. Se registra como gasto.

Sin el XML, una factura no se puede registrar. No importa si el sistema ya la había bajado del SAT: no se duplica.

### Cómo mandar el acuse

1. Al presentar la declaración, manda el PDF del acuse a **impuestos@quintakooxtanil.com** desde el correo registrado como contador en el sistema. Puedes copiar a la Dirección como siempre.
2. Sirve el acuse impreso a PDF o el que descargas del SAT; el sistema confirma la línea de captura con el código de barras.
3. Si la línea se vence sin pagarse, te llegará un correo pidiendo una **línea nueva** (con actualización y recargos). Mándala a la misma dirección y el sistema la cambia sola.

:::correcto
Un correo puede traer varios acuses (por ejemplo, una declaración complementaria). Cada PDF se registra por separado.
:::
:::

:::rol DIRECCION
### Qué llega por WhatsApp

- Al registrarse el acuse: periodo, importe, **línea de captura**, vencimiento de la obligación y vigencia de la línea, más un botón **Ya la pagué**. Si la conversación está abierta, llega además la línea sola para copiarla.
- Aviso al llegar la línea, recordatorio a los 3 días si sigue sin pagar y un último aviso un día antes del vencimiento.
- Si vence la obligación sin pago: aviso urgente (ya corren actualización y recargos, pero la línea sigue sirviendo hasta su vigencia).
- Si vence la línea: pendiente urgente; el sistema ya le pidió al contador una nueva.
- Si algún adjunto del contador no se pudo usar (falta el XML, ZIP con contraseña): un pendiente con el detalle.

### Pagar

1. En la app de BBVA: **Pagos › Impuestos › SAT línea de captura**. Pega la línea y el importe.
2. Toca **Ya la pagué** en el WhatsApp. Si tienes el comprobante, mándalo en ese mismo chat como PDF o foto.
3. Si no tocaste el botón, el sistema lo registra solo cuando el cargo aparece en el estado de cuenta.

:::nohagas
No pagues una línea cuya vigencia ya pasó: el banco la rechaza. Espera la línea nueva del contador.
:::
:::

### En el sistema

En **Contabilidad → Declaraciones** está cada mes con su estado:

| Estado | Qué significa |
|---|---|
| Por pagar | La línea está vigente y falta el pago |
| Línea vencida | Se venció sin pago; se pidió una nueva al contador |
| Pagada | Ya se pagó y se generó la póliza |
| Sin pago | Saldo a favor o en ceros: no hay nada que pagar |
| Por revisar | La lectura del acuse no se pudo confirmar |

- **Subir acuse**: para uno que llegó a otro correo.
- **Registrar pago**: dentro de la declaración, si pagaste y no usaste el botón.
- **Por revisar**: compara los datos con el acuse, corrígelos, guarda y usa la acción **Confirmar lectura revisada**.

:::nota
Cada declaración muestra la comparación con el reporte **Impuestos del mes**. Una diferencia no es un error: el contador puede tener información que el sistema no tiene, pero conviene revisarla con él.
:::

### Cómo se registra el pago en contabilidad

| Concepto pagado | Cuenta |
|---|---|
| ISR RESICO | 114.01 Pagos provisionales de ISR (se acreditan en la anual) |
| IVA | 208.01 IVA trasladado |
| Retenciones de ISR e IVA a proveedores | 208.02 y 208.03 |
| Actualización y recargos | No deducible financiero |
| Salida del dinero | Banco desde el que se pagó |
