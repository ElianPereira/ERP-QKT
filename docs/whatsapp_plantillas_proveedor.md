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

¿Me confirmas?
```

Botones: `Sí, confirmo` · `No puedo` · `Cambia el precio`

Ejemplos: `{{1}}` = `Luis` · `{{2}}` = `Te hago este pedido: Taquiza para 80 personas · $4,640.00` ·
`{{3}}` = `sábado 20 de febrero de 2027, de 6:00 p.m. a 11:00 p.m.` · `{{4}}` = `$4,640.00 con IVA y factura`

## `aviso_proveedor` → `META_WA_PLANTILLA_PROVEEDOR_AVISO`

```
Hola, {{1}}. Soy Kooxi, el asistente con inteligencia artificial de Quinta Ko'ox Tanil.

{{2}}

Pedido: {{3}}
Fecha: {{4}}

Responde con un botón o escríbeme por aquí.
```

Botones: `Enterado` · `Tengo un problema`

Ejemplos: `{{1}}` = `Luis` · `{{2}}` = `Mañana te esperamos. Este es tu pedido` ·
`{{3}}` = `Taquiza para 80 personas` · `{{4}}` = `sábado 20 de febrero de 2027, de 6:00 p.m. a 11:00 p.m.`

## Cuando Meta las apruebe

En Railway, servicio `web` (el Programador las lee como `${{web.…}}`):

```
META_WA_PLANTILLA_PROVEEDOR_PEDIDO=pedido_proveedor
META_WA_PLANTILLA_PROVEEDOR_AVISO=aviso_proveedor
```

Después, en **Eventos → Proveedores**, captura el WhatsApp del proveedor y activa **Kooxi le escribe**.
