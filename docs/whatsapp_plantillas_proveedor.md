# Plantillas de WhatsApp para proveedores (para someter a Meta)

Issue #587, fase 5. Con ellas Kooxi le escribe a un proveedor que no ha escrito en las últimas 24 h.
Categoría **Utilidad**, idioma **Español (MX)**, sin encabezado. Los botones son de **respuesta rápida** y van en este
orden: el sistema identifica cada uno por su posición.

Solo se le escribe a los proveedores con **Kooxi le escribe** activo. Avísales antes: Meta exige que acepten recibir
mensajes.

## `pedido_proveedor` → `META_WA_PLANTILLA_PROVEEDOR_PEDIDO`

```
Hola, {{1}}. Soy Kooxi, el asistente con inteligencia artificial de Quinta Ko'ox Tanil.

{{2}}

Fecha: {{3}}
Total: {{4}}
Lugar: Carretera Tanil – Ticimul KM 1.920, Umán, Yucatán
https://www.google.com/maps/place/Quinta+Ko%C2%B4ox+Tanil/@20.8889293,-89.7032089,17z/data=!3m1!4b1!4m6!3m5!1s0x8f5613ea09962ecf:0x3a487596f790346c!8m2!3d20.8889293!4d-89.7032089!16s%2Fg%2F11h8f9592m

¿Me confirmas?
```

Botones: `Sí, confirmo` · `No puedo` · `Cambia el precio`

Ejemplos: `{{1}}` = `Luis` · `{{2}}` = `Te hago este pedido: Taquiza para 80 personas · $4,640.00` ·
`{{3}}` = `sábado 20 de febrero de 2027, listo a más tardar a las 5:00 p.m.` · `{{4}}` = `$4,640.00 con IVA y factura. El pago se hace al recibir tu factura`

## `aviso_proveedor` → `META_WA_PLANTILLA_PROVEEDOR_AVISO`

```
Hola, {{1}}. Soy Kooxi, el asistente con inteligencia artificial de Quinta Ko'ox Tanil.

{{2}}

Pedido: {{3}}
Fecha: {{4}}

Responde con un botón o escríbeme por aquí.
```

Botones, en este orden: `Enterado` · `Tengo un problema` · `Ver ubicación` (Ir al sitio web, URL estática: la misma de arriba)

Ejemplos: `{{1}}` = `Luis` · `{{2}}` = `Mañana te esperamos. Este es tu pedido` ·
`{{3}}` = `Taquiza para 80 personas` · `{{4}}` = `sábado 20 de febrero de 2027, listo a más tardar a las 5:00 p.m.`

## Cuando Meta las apruebe

En Railway, servicio `web` (el Programador las lee como `${{web.…}}`):

```
META_WA_PLANTILLA_PROVEEDOR_PEDIDO=pedido_proveedor
META_WA_PLANTILLA_PROVEEDOR_AVISO=aviso_proveedor
```

Después, en **Eventos → Proveedores**, captura el WhatsApp del proveedor y activa **Kooxi le escribe**.
