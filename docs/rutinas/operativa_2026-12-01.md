# Rutina Operativa/Contable — 2026-12-01

Solo análisis de estructura (modelos, métodos, signals, services) sobre `main` en `e573bd5`.
No se leyeron datos vivos ni se tocó código. Se excluye todo lo ya resuelto o decidido en la
Watchlist y la Memoria de `CLAUDE.md` y en `operativa_2026-09-05.md` (ISH directo, RESICO,
snapshot de costo, reporte de descuentos, fechas de transición, versión del contrato).

---

## Riesgos

### R1 — Editar una cotización ya confirmada mueve su precio (VERIFICADO)

`Cotizacion.save()` (`comercial/models.py:1148-1153`) recalcula conceptos y totales en **todo
guardado completo** de una cotización no histórica, sea cual sea su estado. Solo se salva un
`save(update_fields=...)` limitado a `CAMPOS_SIN_EFECTO_EN_PRECIO` (`comercial/models.py:778`).
El formulario del admin guarda completo (`CotizacionAdmin.save_model`, `comercial/admin.py:974`)
y no bloquea la edición de una CONFIRMADA, EJECUTADA o CERRADA. Dos cosas cambian solas:

1. **Barra**: `actualizar_item_cotizacion` (`comercial/services.py:426-461`) recotiza el
   «Servicio de Barra» con los costos de **hoy** (`CalculadoraBarraService._get_costo`,
   `comercial/services.py:203`, lee `Insumo.costo_unitario` vivo) y lo reescribe si difiere más de
   $0.50. Si subió el costo de un insumo y alguien corrige la hora o las notas de un evento ya
   pagado, sube `precio_final` y aparece saldo que el cliente nunca aceptó; si bajó, la cotización
   queda con saldo a favor del cliente.
2. **Retención de ISR**: `calcular_totales()` decide la retención con el `tipo_persona` **vivo** del
   cliente (`comercial/models.py:1062-1064`). El formulario manual de factura lo reescribe a partir
   del RFC (`facturacion/views.py:54-57`). Si un cliente da un RFC de 12 caracteres después de pagar,
   el siguiente guardado completo le baja 1.25 % al precio: la cotización queda sobrepagada y los
   CFDI de los pagos anteriores ya salieron sin retención.

La tasa de ISH ya se congeló por este mismo motivo (Memoria 2026-09-17, `tasa_ish_aplicada`); la
barra y la retención quedaron fuera de ese sello. El efecto llega al contrato emitido, al saldo del
portal y al recordatorio de pago, a la confirmación por porcentaje y a las comisiones (que sellan
`precio_final` al crearse, `ventas/services_comisiones.py`).

### R2 — El ISH de lo que se retiene al cancelar un hospedaje se queda como pasivo (A CONFIRMAR)

Cada pago de hospedaje abona su ISH proporcional a 208.04 (`contabilidad/signals.py:235-244`).
Al cancelar, solo lo **devuelto** reversa su ISH (`contabilidad/signals.py:607-615`). La
penalización solo pasa Anticipos a ingreso, «el IVA no se mueve» (`contabilidad/signals.py:742-751`),
y nada toca el ISH. Resultado: la parte retenida de una cancelación de hospedaje deja ISH por enterar
en 208.04 aunque nunca hubo hospedaje. Para el IVA esto se decidió a propósito (Memoria 2026-10-23,
pena convencional). Para el ISH no hay ninguna decisión documentada.

**Pregunta para el contador**: «Cuando un huésped cancela una reservación de hospedaje y la Quinta
retiene una parte de lo pagado como penalización, ¿esa parte causa el Impuesto sobre Hospedaje de
Yucatán y hay que enterarlo, o el ISH cobrado sobre ella se devuelve al cliente o se cancela del
pasivo?». Según la respuesta: dejarlo como está, o reclasificar el ISH de lo retenido al cancelar.

---

## Recomendaciones

### O1 — Sellar el precio al confirmar y avisar si cambia después

Mismo patrón ya probado con `tasa_ish_aplicada`. Fuera de BORRADOR/COTIZADA:
(a) `actualizar_item_cotizacion` no corre: la barra se recotiza solo si alguien cambia a propósito
personas, horas o bebidas, y nunca por el costo del insumo;
(b) la retención sale de un `tipo_persona` sellado en la cotización, no del cliente vivo;
(c) si el `precio_final` de una CONFIRMADA cambia, queda un `Pendiente` NORMAL a Dirección con el
antes y el después (`registrar_pendiente`, idempotente por cotización y monto).
Esto quita el R1 sin tocar `contabilidad/services.py` ni Openpay. Toca la lógica de precios, así que
**requiere aprobación explícita del propietario** antes de implementarse.

---

## Notas de método

- Revisado: `comercial/models.py` (Cotizacion, ItemCotizacion, `calcular_totales`,
  `persistir_totales`, `save`), `comercial/services.py`, `comercial/admin.py`, `facturacion/signals.py`,
  `facturacion/views.py`, `contabilidad/signals.py` (pago, reembolso, reconocimiento y penalización),
  `ventas/services_comisiones.py`.
- Sin simulaciones ni importes inventados; ningún hallazgo cita un artículo de ley.
- Descartado por bajo impacto: `CotizacionAdmin.save_model` compara el anticipo con `float`
  (`comercial/admin.py:999`). Solo afecta la comparación de la confirmación manual, no un importe
  guardado.
