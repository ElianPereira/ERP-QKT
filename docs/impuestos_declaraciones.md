# Declaraciones de impuestos y líneas de captura

Registro de la declaración mensual que presenta el contador, su línea de captura y su pago. Pantalla:
**Contabilidad → Declaraciones** (y **Contabilidad → Buzón**, bitácora de correos, solo Dirección).

## Flujo

1. El contador manda el acuse (PDF) a `impuestos@quintakooxtanil.com`.
2. Cloudflare Email Routing → Worker (`docs/cloudflare/email_worker_estados.js`, el mismo de los estados
   de cuenta) → `POST /api/contabilidad/impuestos/correo/` firmado con `ERP_ESTADOS_CORREO_SECRET`.
3. El ERP guarda el `.eml` (`CorreoImpuesto`), exige que el From sea el correo del contador activo
   (Facturación → Contador) o de un superusuario, y una firma DKIM válida alineada con ese dominio.
4. Cada PDF adjunto se lee (`contabilidad/services_acuses.py`):
   - **Código de barras / QR** de la sección «Línea de captura»: `LINEA(20) IMPORTE`. Referencia exacta.
   - **Texto** del PDF (acuse descargado del SAT).
   - **IA** (llave y modelo de Kooxi) cuando el PDF es imagen (acuse impreso con «Microsoft Print to PDF»,
     como los que manda hoy el contador).
   - `validar()`: línea e importe contra el código de barras, RFC del negocio, suma de conceptos contra el
     total, vencimiento y vigencia. Cualquier diferencia → **Por revisar** (pendiente urgente, sin mandar la
     línea dudosa).
   - El importe que se registra es siempre el del código de barras (lo que cobra el banco) cuando se puede leer.
     `incongruencias()` compara línea, declaración, conceptos y código de barras, y con cualquier diferencia no deja
     confirmar ni registrar el pago (admin, botón de WhatsApp o estado de cuenta).
5. Aviso a Dirección por WhatsApp con la línea, el importe, el vencimiento de la obligación, la vigencia de
   la línea y el botón **Ya la pagué** (`imp:<id>:ok`, solo el teléfono activo de Dirección). Se compara con
   el reporte «Impuestos del mes» y las diferencias van en el aviso (tolerancia $10: el SAT redondea a pesos).
6. `revisar_declaraciones_impuestos` (programador, diario 09:20): reprocesa correos con error, recuerda a los 3 días de llegar la línea y un día
   antes del vencimiento (y el último día de la línea si la obligación ya venció), avisa cuando ya corren recargos y, si la línea se vence sin pago, la marca
   vencida, deja un pendiente urgente y pide al contador (correo y WhatsApp) una línea nueva.
7. La línea nueva llega igual por correo: sustituye a la vencida y la declaración vuelve a «Por pagar».
8. Pago: botón, «Registrar pago» en el admin o solo, cuando el estado de cuenta trae un cargo por el importe
   exacto con texto del SAT en el concepto (`asentar_pagos_desde_estado`, antes de las reglas para que no
   caiga en «Gastos – Impuestos»). El comprobante de BBVA se puede mandar por WhatsApp.
   Si es el PDF «Pago Referenciado SAT», `leer_comprobante()` toma línea, importe, fecha y cuenta de cargo: en «Registrar
   pago» cualquier diferencia detiene el registro; por WhatsApp se responde y queda un pendiente urgente.

Dos fechas distintas: **vencimiento de la obligación** (después corren actualización y recargos) y
**vigencia de la línea** (después el banco ya no la acepta).

## Criterio contable del pago

Póliza E, origen `IMPUESTOS`, ligada a la declaración:

| Concepto | Cuenta | Razón |
|---|---|---|
| ISR RESICO | 114.01 Pagos provisionales de ISR (activo) | Acreditable en la anual (art. 113-F LISR), igual que el ISR retenido por clientes (113.02) |
| IVA | 208.01 IVA trasladado | Liquida el pasivo neto del mes; la compensación trasladado/acreditable es la póliza de determinación del contador |
| Retenciones de ISR / IVA a proveedores | 208.02 / 208.03 | Se enteran |
| Actualización y recargos (del concepto, o línea mayor a lo declarado) | No deducible financiero | Art. 28-I LISR |
| Salida | Bancos de la cuenta que pagó | |

Si falta una cuenta configurada o la línea es menor que lo declarado, la póliza queda en BORRADOR con un
pendiente. La migración `contabilidad.0049` crea 114.01 y la operación `PAGOS_PROVISIONALES_ISR`.

## Puesta en marcha (una vez)

1. Cloudflare → Email Routing → Routes: `impuestos@quintakooxtanil.com` → «Send to a Worker» → el Worker de
   estados de cuenta, ya con el código actualizado de `docs/cloudflare/email_worker_estados.js`.
2. Revisar que **Facturación → Contador** tenga el correo desde el que el contador manda los acuses.
3. Pedir al contador que mande los acuses a `impuestos@quintakooxtanil.com` (puede seguir copiando a
   Dirección). También sirve que Dirección reenvíe el acuse desde su correo (superusuario).
4. El acuse de noviembre 2026 se puede subir a mano en **Declaraciones → Subir acuse**.
