---
titulo: Efectivo y arqueo de caja
capitulo: Contabilidad
orden: 1215
roles: [DIRECCION]
---
La **Caja** (cuenta 102.01) es el efectivo del negocio. Según el ERP, sube con los cobros en efectivo y los depósitos en garantía recibidos en efectivo. Baja con las compras pagadas en efectivo, las devoluciones y comisiones pagadas en efectivo, y cada depósito al banco. El **arqueo** compara ese saldo contra el dinero que de verdad hay.

### Cuándo hacerlo

- Al menos cada **2 semanas** si hubo movimientos de efectivo. El resumen del lunes dice cuánto efectivo hay según libros y hace cuántos días fue el último arqueo; si pasan más de 14 días, te llega un pendiente.
- Antes de depositar un monto grande al banco.
- El **primer arqueo** fija el saldo real de Caja: antes de él, el ERP no sabe con cuánto efectivo empezó.

### Hacer el arqueo

1. Cuenta todo el efectivo de la caja (incluidos los sobres de cobros ya entregados por ventas).
2. Entra a **Contabilidad → Arqueos** y toca **Agregar**.
3. Captura la **fecha** y el **efectivo contado**, o las piezas de cada billete y moneda: el total se calcula solo.
4. Guarda. El sistema muestra:
    - **Saldo según libros**: lo que debería haber.
    - **Efectivo aún en manos de ventas**: cobros en efectivo que la vendedora todavía no entrega. Cuentan como si estuvieran en la caja.
    - **Diferencia**: contado + por entregar − libros. Negativa = falta dinero.
5. Si la diferencia no es cero, elige **¿Qué fue la diferencia?**:

    | Si… | Elige |
    |---|---|
    | Falta porque tomaste efectivo para ti | Faltante: retiro del dueño |
    | Falta y no sabes por qué | Faltante sin explicar (gasto no deducible 601.05.06) |
    | Sobra porque pusiste dinero propio | Sobrante: aportación del dueño |
    | Sobra y no sabes por qué | Sobrante sin explicar (otros ingresos 402.03) |

6. En la lista, selecciona el arqueo y usa **Aplicar arqueo**. Solo entonces se asienta la póliza de ajuste; desde ese momento, Caja a esa fecha queda en lo contado.

:::nota
Un arqueo en borrador se recalcula cada vez que lo guardas. Al aplicarlo queda fijo. Si te equivocaste, usa **Cancelar arqueo** con el motivo: también se cancela su póliza (no se borra). Solo se cancela el más reciente.
:::

:::nohagas
Aplicar una diferencia como «sin explicar» sin buscar antes un cobro en efectivo sin registrar o una compra en efectivo que no se capturó. Primero registra lo que falte y vuelve a guardar el arqueo.
:::

### Qué hacer si…

:::quehacer Llega el pendiente «Caja queda en negativo»
Una compra en efectivo dejó la Caja por debajo de cero. O falta registrar un cobro en efectivo, o esa compra la pagaste de tu bolsa: en ese caso, cambia su forma de pago a *Pagado por el dueño*.
:::

:::quehacer Un depósito de efectivo al banco no se asentó
Si el estado de cuenta trae un «DEPOSITO EFECTIVO» y Caja no tenía saldo, el sistema no lo toma como traspaso y te deja un pendiente. Revisa si es el pago de un cliente que no se registró.
:::
