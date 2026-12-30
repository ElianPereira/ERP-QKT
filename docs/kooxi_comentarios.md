# Kooxi en los comentarios de Facebook e Instagram

Kooxi contesta los comentarios de **todos** los anuncios y publicaciones, sin palabras clave y sin configurar
cada anuncio. Nace apagado.

## Cómo funciona

1. El comentario entra por el webhook `/api/comentarios/webhook/` al momento. Además, cada 10 minutos
   `atender_comentarios` recorre las publicaciones de los anuncios activos o en pausa y las 25 más recientes de la
   página, y recoge lo que falte (hasta 7 días atrás).
2. Si la página ya contestó en ese hilo, no se repite.
3. Kooxi redacta con datos públicos del ERP (precios, fechas, paquetes, preguntas frecuentes). Su texto pasa por la
   misma guardia que el de WhatsApp.
4. Si no sabe, falla la IA, se pasa el tope diario o la guardia detiene el texto, sale la **respuesta genérica**.
5. Una queja recibe un texto fijo y abre un pendiente urgente para el encargado.
6. Solo se omiten spam, insultos, pláticas entre personas y a quien ya recibió 3 respuestas ese día en la misma
   publicación.

Todo queda en **Comunicación → Comentarios**. Se conserva un año; si el autor borra su comentario en Facebook,
también se borra su texto y su nombre aquí (Instagram no avisa de los borrados).

No incluye mensajes privados (Messenger o Instagram Direct): la respuesta invita al WhatsApp de Kooxi.

## Puesta en marcha

**Antes:** el Aviso de Privacidad vigente (3.3 y encargados) solo describe al asistente en WhatsApp. Hay que publicar
una versión que incluya los comentarios antes de salir de `APAGADO`.

1. **Business Manager → Usuarios del sistema:** dar acceso a la página y a la cuenta de Instagram, y generar un token
   permanente de la **misma app** que usa WhatsApp con: `pages_show_list`, `pages_read_engagement`,
   `pages_read_user_content`, `pages_manage_engagement`, `pages_manage_metadata`, `instagram_basic` e
   `instagram_manage_comments`.
2. **Railway** (`web`): `META_PAGINA_ID`, `META_PAGINA_TOKEN` y `ERP_KOOXI_COMENTARIOS_MODO=BORRADOR`. En Programador,
   las mismas como `${{web.…}}`, más `META_WA_KOOXI_NUMERO`, `ANTHROPIC_API_KEY_KOOXI`, `ERP_KOOXI_MODELO`,
   `ERP_KOOXI_ESFUERZO`, `META_ADS_TOKEN` y `META_ADS_CUENTA_ID` si falta alguna.
3. **Meta for Developers → la app → Webhooks:** en *Page*, URL
   `https://erp.quintakooxtanil.com/api/comentarios/webhook/`, el token de `META_WA_WEBHOOK_TOKEN` y el campo `feed`;
   en *Instagram*, lo mismo con el campo `comments`. No tocar *WhatsApp Business Account*.
4. `python manage.py revisar_comentarios_meta --suscribir`: activa los avisos y lista los permisos que falten.
5. Revisar unos días los borradores. Los buenos se publican con la acción *Publicar los borradores*.
6. **Apagar las respuestas automáticas a comentarios de Meta** (Business Suite → Bandeja de entrada →
   Automatizaciones) y pasar a `ERP_KOOXI_COMENTARIOS_MODO=PUBLICAR`. Si ambas quedan encendidas, la de Meta contesta
   primero y Kooxi se calla.

Para detenerlo: `ERP_KOOXI_COMENTARIOS_MODO=APAGADO`.

## Por comprobar con la cuenta real

- Si Meta exige revisión de la app. Para Instagram su documentación se contradice sobre los avisos. Sin avisos, el
  repaso de cada 10 minutos sigue funcionando si el token puede leer los comentarios.
- Que el token lea los comentarios de los anuncios que no se ven en la página.
