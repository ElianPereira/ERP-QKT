---
titulo: Dar seguimiento a las cotizaciones
capitulo: Cotizar
orden: 510
roles: [VENTAS, ENCARGADO, DIRECCION]
---
Una cotización enviada que nadie retoma se pierde. El sistema ayuda con mensajes automáticos, pero la venta la cierra una persona.

### Lo que el sistema hace solo

A los clientes que **aceptaron recibir comunicaciones promocionales**, el sistema les manda por WhatsApp recordatorios de su cotización: a los 3 días y, si falta poco para su fecha o ya hay otra reservación avanzada para el mismo día, un aviso de que la **fecha está por ocuparse**. No se manda más de un seguimiento cada 20 horas y nunca uno que ya no corresponde.

Un cliente que responde **BAJA** deja de recibirlos. Respétalo.

### Lo que haces tú

Escribe o llama desde el teléfono de ventas que te asignó la Dirección, nunca desde tu número personal. Si el cliente contesta, sigue la conversación normal; esta secuencia es solo para quien no ha respondido:

| Cuándo | Cómo | Qué decir |
|---|---|---|
| Día 1 después de enviarla | Mensaje | Confirmar que recibió la cotización y preguntar si tiene dudas |
| Día 3 | Llamada | Resolver dudas, revisar si cambió algo (personas, fecha, servicios) |
| Día 7 | Mensaje | Invitarlo a conocer la Quinta en una visita |
| Día 14 | Mensaje | Último aviso: la fecha sigue libre y se aparta con el anticipo |

Mensaje base del día 1:

> Hola, {nombre}. Soy {tu nombre}, de Quinta Ko'ox Tanil. Te escribo para confirmar que te llegó la cotización {folio} para tu {evento} del {fecha}. ¿Tienes alguna duda o quieres ajustar algo?

Después del cuarto intento sin respuesta, la cotización se da por perdida: no insistas más. Si nadie paga, el sistema la marca como expirada a los {{ dias_expiracion_sin_pago }} días.

:::nota
Si el cliente ya recibió ese día un recordatorio automático del sistema, deja tu mensaje para el día siguiente. Si respondió **BAJA**, no le escribas para promover; solo contesta lo que él pregunte.
:::

### Dónde ves tus pendientes

En **Eventos → Cotizaciones**, filtra por estado *Cotización Enviada* y revisa el saldo y la fecha del evento. Las más cercanas a su fecha son las más urgentes.
