# Kooxi en Facebook e Instagram: comentarios y mensajes

Kooxi contesta los comentarios de **todos** los anuncios y publicaciones y los mensajes privados de Messenger e
Instagram. Todo nace apagado y se conecta directo con Meta, en la misma app que WhatsApp.

## Qué hace en cada lugar

| | Comentarios | Messenger e Instagram |
| --- | --- | --- |
| Dónde se ve | Comunicación → Comentarios | Comunicación → Conversaciones |
| Contesta | La pregunta concreta; si no tiene el dato, la respuesta genérica | Precios, fechas, catálogo, estimados y visitas |
| No contesta | Spam, insultos, pláticas entre personas | Reservaciones, saldos y cotización formal: manda a WhatsApp con el mensaje ya escrito |
| Una persona | Queja: texto fijo y pendiente urgente | Pase a una persona, igual que en WhatsApp |

Meta no da el teléfono de quien escribe por Messenger o Instagram, así que ahí no se puede acreditar a nadie: por eso
no se consultan reservaciones ni se crean cotizaciones.

**Cómo se verifica el teléfono.** El enlace a WhatsApp que da Kooxi lleva un código de un solo uso, `(Ref. K-7F3KQ2)`,
válido hasta 7 días. Cuando el cliente manda ese mensaje, WhatsApp entrega el número desde el que escribe y el ERP liga
los dos chats: el prospecto toma ese número y conserva el anuncio que lo trajo. Si borra el código, entra como un chat
de WhatsApp normal. Quien reenvía el enlace liga el número de quien lo use, por eso ligar solo sirve para medir y dar
contexto, nunca para dar datos de reservaciones en Messenger o Instagram.

**Para reportes.** Cada chat tiene un folio (`MSG-0012`, `IG-0015`, `WA-0003`) y guarda el identificador que Meta da a esa
persona. La misma persona en Messenger e Instagram tiene dos identificadores, hasta que siga por WhatsApp en ambos. Todo
chat lleva cómo llegó: anuncio, historia o publicación, enlace o QR, página web, Messenger o Instagram, u orgánico (llegó por su cuenta).
Los chats de WhatsApp anteriores sin anuncio registrado salen como «Orgánico».

Los comentarios entran por el webhook y, además, un repaso cada 10 minutos (`atender_comentarios`) recorre los anuncios
activos o en pausa y las 25 publicaciones más recientes, hasta 7 días atrás. Los mensajes solo entran por el webhook.
Los mensajes admiten respuesta 24 horas después del último del cliente.

## Modos

`ERP_KOOXI_COMENTARIOS_MODO` y `ERP_KOOXI_MENSAJES_MODO`:

- `APAGADO`: no guarda ni contesta nada.
- `PRUEBA`: contesta de verdad, pero solo el comentario que trae la palabra de prueba y los chats donde se escribió. Lo
  de los demás no se guarda.
- `BORRADOR` (solo comentarios): redacta todos sin publicar.
- `PUBLICAR`: contesta a todos.

La palabra es `ERP_KOOXI_PALABRA_PRUEBA` (por omisión `pruebakooxi`). Kooxi la quita antes de leer el mensaje.

## Puesta en marcha (una sola vez)

1. **Instagram** (5 min): cuenta profesional ligada a la página de Facebook. En la app: *Configuración → Mensajes y
   respuestas a historias → Controles de mensajes → Herramientas conectadas → Permitir acceso a los mensajes*.
2. **Business Manager → Configuración → Usuarios del sistema** (15 min): dar acceso a la página y a la cuenta de
   Instagram con control total, y generar un token **sin vencimiento** de la app de WhatsApp con estos permisos:
   `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_engagement`,
   `pages_manage_metadata`, `pages_messaging`, `instagram_basic`, `instagram_manage_comments`,
   `instagram_manage_messages`. Si alguno no aparece, agregar a la app los casos de uso de Messenger e Instagram.
3. **Railway** (10 min), servicio `web`: `META_PAGINA_ID`, `META_PAGINA_TOKEN`, `ERP_KOOXI_COMENTARIOS_MODO=PRUEBA` y
   `ERP_KOOXI_MENSAJES_MODO=PRUEBA`. En Programador, como `${{web.…}}`: `META_PAGINA_ID`, `META_PAGINA_TOKEN`,
   `ERP_KOOXI_COMENTARIOS_MODO`, y si faltan `ERP_KOOXI_PALABRA_PRUEBA`, `META_WA_KOOXI_NUMERO`,
   `ANTHROPIC_API_KEY_KOOXI`, `ERP_KOOXI_MODELO`, `ERP_KOOXI_ESFUERZO`, `META_ADS_TOKEN` y `META_ADS_CUENTA_ID`.
4. **Meta for Developers → la app → Webhooks** (10 min). URL `https://erp.quintakooxtanil.com/api/redes/webhook/`, con el
   token de `META_WA_WEBHOOK_TOKEN`:
   - *Page*: `feed`, `messages`, `message_echoes`, `messaging_postbacks`, `messaging_referrals`.
   - *Instagram*: `comments`, `messages`, `messaging_postbacks`, `messaging_referral`.
   - No tocar *WhatsApp Business Account*.
5. `python manage.py revisar_redes_meta --suscribir`: activa los avisos y dice qué permiso falta.

## Prueba (20 min)

Con tu cuenta personal, no la de la página:

1. En un anuncio de Facebook: «pruebakooxi ¿cuánto cuesta para 50 personas?». Repetir en uno de Instagram.
2. En Messenger: «pruebakooxi hola». Después, sin la palabra: precio, fecha, visita y «quiero hablar con una persona».
   Repetir en Instagram. Pide la cotización, abre el enlace y manda el mensaje tal cual: los chats deben quedar ligados.
3. En el ERP: revisar Comentarios, Conversaciones (contestar, pausar y reactivar) y el Tablero de Kooxi.
4. **Repetir con la cuenta de alguien sin ningún acceso a la página ni a la app.** Es la prueba que cuenta: Meta puede
   dejar pasar a los administradores y bloquear al público. Si falla solo ahí, falta la revisión de la app.

## Publicar

1. Publicar el Aviso de Privacidad nuevo (borrador en `docs/borradores/aviso_privacidad_v2.11.md`).
2. Apagar las respuestas automáticas de Meta (Business Suite → Bandeja de entrada → Automatizaciones). Si quedan
   encendidas, contestan primero: en comentarios Kooxi se calla y en los chats queda en pausa.
3. Cambiar los dos modos a `PUBLICAR`.

Para detenerlo: `APAGADO`. Los comentarios se conservan un año; las conversaciones, los mismos plazos que WhatsApp.
