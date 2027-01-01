# Rutina Operativa/Contable — 2027-01-01

Solo análisis de estructura sobre `main` en `e58970a`. No se leyeron datos vivos ni se tocó código.
Se excluye lo ya resuelto o decidido (Watchlist, Memoria de `CLAUDE.md`, `operativa_2026-12-01.md`):
el precio sellado (R1 anterior, PR #523) y el ISH de cancelaciones de hospedaje (R2 anterior) ya no
aplican, porque Hospedaje salió de la venta (Issue #567) y no quedan reservaciones vivas.

---

## Riesgos

### R1 — «Impuestos del mes» y el cierre mensual omiten el ISR retenido al personal eventual (VERIFICADO)

Al pagar una dispersión de eventuales, la póliza abona el ISR retenido a la cuenta
`ISR_RETENIDO_PROVEEDORES` (208.02, `contabilidad/signals.py:1174`). El importe sale de
`TurnoEventual.isr`, que captura el contador (`nomina/models_eventuales.py:129`).

El reporte «Impuestos del mes» no lee esa cuenta. Arma las retenciones a enterar solo con
`Compra.ret_isr` / `Compra.ret_iva` (`reportes/services/impuestos.py:111-113`) y con eso calcula
`total_federal` (`reportes/services/impuestos.py:150`). Su único aviso de retenciones habla solo de
compras (`reportes/services/impuestos.py:253-255`). El cierre mensual que recibe el contador usa ese
mismo servicio (`contabilidad/services_cierre.py:192` y `:240`).

Resultado: en un mes en que se retenga ISR a un eventual, la guía y el PDF del cierre dan un total por
pagar al SAT menor al real, y nada avisa del faltante. En libros, 208.02 sí lo guarda, así que la
diferencia solo se ve revisando la balanza. Hoy el importe suele ser $0.00 (lo dice la ayuda del
campo); el riesgo es que el primer mes en que no lo sea se declare de menos, sin aviso.

**Corrección posible** (sin zonas restringidas; `reportes/` no lo es): sumar al reporte, en un renglón
aparte («ISR retenido por salarios»), el haber de 208.02 de las pólizas `origen='NOMINA'` del mes, y
avisar si es mayor que cero. Se declara con otra clave que la de honorarios y arrendamiento, por eso
va en su propio renglón.

### R2 — Las comisiones de la vendedora se pagan completas, sin retener ISR y sin CFDI (A CONFIRMAR)

Al pagar un corte, la póliza carga `COMISIONES_VENTA` (601.05.05, dentro del grupo de no deducibles,
`contabilidad/migrations/0046_*.py:7`) y abona al banco o a Caja el total del corte
(`contabilidad/signals.py:1096-1120`). Ni `ventas/models.py` ni `ventas/services_cortes.py` tienen un
campo o un cálculo de ISR. Las Condiciones (`nomina/templates/nomina/pdf_propuesta.html`) no dicen
bajo qué régimen se paga. La Memoria (2026-11-17) dejó pendiente revisar con el contador la cuenta
601.05.05, pero no la obligación de retener y timbrar, que es otro tema.

Con el personal eventual sí se retiene el ISR y se timbra el CFDI (paso «CFDI» de
`services_eventuales.pasos()`). A la vendedora, que recibe pagos recurrentes por visitas y comisiones,
no le toca ninguno de los dos.

**Pregunta para el contador**: «A la asesora de ventas le pagamos cada semana por visitas y cada quincena
comisiones por contratación, por transferencia o en efectivo. ¿Bajo qué régimen se le paga (sueldos,
asimilados a salarios u honorarios)? ¿Hay que retenerle ISR y timbrarle un CFDI de nómina o pedirle su
factura? Y, según lo anterior, ¿ese gasto debe seguir en 601.05.05 como no deducible?».
Según la respuesta: dejarlo como está, o agregar la retención al corte (igual que en
`DispersionEventual`) y el paso del CFDI.

---

## Recomendaciones

### O1 — Que el reporte de impuestos lea las retenciones de los libros y no de una sola fuente

R1 pasa porque las retenciones salen de un modelo (`Compra`) y no de la cuenta donde quedan. Si la sección
«Retenciones a enterar» se arma con el saldo del mes de 208.02 y 208.03, desglosado por el origen de la
póliza (COMPRA, NOMINA y, si R2 lo pide, COMISION_VENTAS), cualquier retención que se agregue después
aparece sola en la guía y en el cierre. Se puede comparar contra la suma actual de `Compra` para detectar
pólizas capturadas a mano. Toca solo `reportes/services/impuestos.py` y su plantilla; no toca
`contabilidad/services.py` ni las zonas restringidas.

---

## Notas de método

- Revisado: `contabilidad/signals.py` (personal eventual, cortes de comisión), `reportes/services/impuestos.py`,
  `contabilidad/services_cierre.py`, `nomina/models_eventuales.py`, `nomina/calculo_eventuales.py`,
  `comercial/models.py` (`calcular_totales`), `comercial/services.py` (`calcular_desglose_proporcional`),
  `comercial/services_cancelacion.py` (cálculo y cambio de fecha), `ventas/`.
- Sin simulaciones ni importes inventados; ningún hallazgo cita un artículo de ley.
- Descartado: el cambio de fecha por solicitud usa `update()` sin signals, pero ya mueve a mano las tareas de
  preparación y los pedidos a proveedor (`comercial/services_cancelacion.py:522-525`).
