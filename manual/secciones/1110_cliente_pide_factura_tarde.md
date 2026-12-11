---
titulo: Qué hacer si el cliente pide factura tarde
capitulo: Facturación
orden: 1110
roles: [CONTADOR, DIRECCION]
---
Un pago ya registrado genera su solicitud de factura en el momento, con los datos fiscales que el cliente tenía capturados. Si no tenía, la solicitud salió a *Público en general*.

### Lo que ya sabes del sistema

- Cada solicitud tiene un estado: *Pendiente de enviar*, *Enviada al contador*, *Factura recibida* o *Cancelada*.
- Cuando el contador sube el XML y el PDF de la factura, la solicitud pasa a *Factura recibida* y el cliente recibe sus archivos por correo. A *Público en general* no se le manda nada.
- El sistema también descarga solo los CFDI emitidos del SAT y los liga a su solicitud.

### Si el cliente manda sus datos después

- **Si la factura a Público en general es del mismo mes**: el contador la cancela en el SAT, captura en la solicitud los datos fiscales del cliente (RFC, razón social, código postal, régimen y uso de CFDI) y sube la nueva factura.
- **Si ya pasó el mes**: no se puede corregir. La factura a Público en general se queda como está.

Quien reciba los datos del cliente (vendedora, encargado o Dirección) los captura también en la ficha del cliente, para que sus siguientes pagos ya salgan a su nombre. La Dirección le avisa al cliente cuál fue el resultado y, si no le llegó la nueva factura por correo, se la reenvía.

:::nota
Para evitar el caso, pide los datos fiscales antes de cobrar y recuérdale al cliente que solo se pueden cambiar dentro del mismo mes del pago.
:::
