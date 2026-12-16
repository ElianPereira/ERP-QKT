---
titulo: Compras y facturas recibidas (CFDI)
capitulo: Contabilidad
orden: 1220
roles: [CONTADOR, DIRECCION]
---
Una **compra** es un gasto de la Quinta con su factura (CFDI). Las compras entran solas desde el SAT; también se pueden cargar a mano.

### Cómo entran

1. **Descarga automática del SAT**: cada hora el sistema pide al SAT los CFDI recibidos y emitidos y crea la compra de cada uno. Se revisa en **Contabilidad → Descargas** y **Contabilidad → Comprobantes**.
2. **Carga manual de XML**: en **Eventos → Compras**, la opción de subir XML. Solo entran facturas a nombre del RFC del negocio con régimen 626; las de sueldos y salarios (605) no entran.

### Clasificación

Cada compra se clasifica por **categoría de gasto**, que decide la cuenta contable. La categoría nace del proveedor: clasifica al **Proveedor** una vez y sus facturas futuras entran ya clasificadas.

| Si la compra… | Va a |
|---|---|
| Es comisión bancaria o de cobro | Gasto financiero (602.03) |
| Es staff externo | Costo (501.03) |
| Es mobiliario | Activo (115.03) |
| Está sin clasificar | 601.99 «Gastos por clasificar» (cuenta transitoria: su saldo distinto de cero son compras pendientes) |

Una compra **sin CFDI** no es deducible: va a la subcuenta de no deducibles de su grupo, nunca a «Otros».

### Cómo se pagó

Cada compra dice **cómo se pagó** (campo **Forma de pago**), porque de eso depende de dónde sale el dinero en la póliza:

| Si se pagó… | Forma de pago | Sale de |
|---|---|---|
| Con tarjeta o transferencia de la cuenta del negocio | Cuenta bancaria | La cuenta bancaria elegida; se concilia con el estado de cuenta |
| Con efectivo de la caja | Efectivo de caja | Caja (102.01) |
| Con dinero propio del dueño | Pagado por el dueño | Aportaciones del dueño |

- Si el CFDI dice forma de pago **01 (efectivo)**, la compra entra ya como *Efectivo de caja*.
- Una compra pagada en efectivo por **más de $2,000** no es deducible ni acredita su IVA, aunque traiga factura (art. 27-III LISR): el sistema la marca así y carga el IVA al gasto. Arriba de ese monto conviene pagar con la tarjeta del negocio.
- Para corregir cómo se pagó una compra ya guardada, selecciónala en **Eventos → Compras** y usa la acción **Cambiar forma de pago**. La póliza conserva su folio. Se rechaza si ya está conciliada con el estado de cuenta o si ya hay un arqueo de caja aplicado en esa fecha o después.

### Compras que no hay que duplicar

- La factura de comisiones de BBVA solo es comprobante: el cargo ya está en libros. Su proveedor está marcado para que **no genere póliza**.
- La factura mensual de Openpay se registra contra la cuenta puente 106.02, no contra Bancos.

### Qué hacer si…

:::quehacer Una factura de proveedor llega con un RFC o régimen incorrecto
Pide al proveedor que la cancele y emita otra. No la cargues: el sistema la rechaza o la clasifica mal.
:::

:::quehacer Una compra quedó en «Gastos por clasificar»
Abre la compra, elige su categoría y guarda: la póliza se reapunta sola a la cuenta correcta. Mejor aún, clasifica al proveedor para que las siguientes ya salgan bien.
:::

:::quehacer Un cargo del estado de cuenta busca una compra que se pagó en efectivo
No la ligues: una compra en efectivo nunca sale del banco. Si en realidad se pagó con la cuenta, cambia su forma de pago a *Cuenta bancaria* y vuelve a emparejar.
:::
