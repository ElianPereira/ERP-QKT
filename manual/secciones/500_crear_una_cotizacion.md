---
titulo: Crear una cotización
capitulo: Cotizar
orden: 500
roles: [VENTAS, ENCARGADO, DIRECCION]
---
La cotización es el documento con el que el cliente decide. Cuando la creas tú, el sistema te asigna como la vendedora que la atiende. Cuando el cliente la pide desde la página web o por Kooxi, ya llega creada y solo la revisas.

### Antes de empezar

- Confirma la **fecha** con el cliente y revisa que esté libre (ver *Los servicios de la Quinta*).
- Ten a la mano nombre y teléfono del cliente. El correo es muy útil, pero no es obligatorio.
- Decide el **servicio**: Evento o Pasadía.

### Crear la cotización

1. Entra a **Eventos → Cotizaciones** y toca **Agregar Cotización**.
2. En **Cliente** busca al cliente. Si es nuevo, toca el **+** junto al campo y captura su nombre, teléfono y correo.
3. Elige el **Tipo de servicio**, el **Tipo de evento** y escribe un **Nombre del evento** corto (por ejemplo, "XV años de Ana").
4. Captura la **Fecha del evento**, la **hora de inicio y fin** y el **número de personas**.
5. En la pestaña **Conceptos**, agrega un renglón por cada producto: escribe parte del nombre y elígelo. Deja la **cantidad vacía**: el sistema la calcula con el número de personas. El precio también se llena solo.
6. Guarda. El sistema agrega la renta de la Quinta (o la Pasadía) y las horas o personas adicionales, y calcula el subtotal, el IVA y el **precio final con IVA incluido**: ese es el importe que le dices al cliente.

:::correcto
El estado queda en *Borrador*. Una cotización puede guardarse en borrador las veces que haga falta hasta que esté lista.
:::

### Cómo se calcula cada cosa

| Se cobra… | Ejemplo para 80 personas |
|---|---|
| Por cada 10 personas (mobiliario, comida, bebidas) | 8 veces el precio |
| Por evento (la renta, un DJ) | 1 vez |
| Por hora adicional, después de las {{ horas_base_evento }} incluidas | Una por hora |

- Son las mismas cuentas que hacen la página web y Kooxi: el cliente recibe el mismo total por cualquier lado.
- Si cambian las personas o el horario, corrígelos y guarda: las cantidades se ajustan solas y un aviso te dice qué cambió. Una cantidad que escribiste a mano no se toca.
- Eventos: de {{ min_personas_evento }} a {{ max_personas_evento }} personas. Los paquetes cerrados, desde {{ min_personas_paquete }}; con menos, se arma a la medida.
- La barra se vende como producto: Cerveza, Licores y Refrescos. La cerveza y los licores incluyen barman, hielo y vasos.
- ¿Dudas con un campo? Toca el **?** junto a su nombre.

### Enviarla al cliente

En la lista de cotizaciones, cada renglón tiene botones al final:

| Botón | Para qué sirve |
|---|---|
| **PDF de la cotización** | Descarga el PDF para mostrarlo o enviarlo tú |
| **Enviar por email** | Manda la cotización al correo del cliente |
| **Portal del cliente** | Abre lo que ve el cliente (con su enlace propio) |
| Menú **⋯** → **Enviar portal por WhatsApp** | Le manda al cliente el enlace del portal por WhatsApp |
| Menú **⋯** → **Copiar enlace del portal** | Copia el enlace para pegarlo en un chat |

En el portal el cliente ve su cotización, paga en línea, sube su identificación y firma el contrato.

:::nota
Una cotización sin ningún pago **expira a los {{ dias_expiracion_sin_pago }} días**. Si el cliente regresa después, avisa a la Dirección: una cotización expirada no se revive sola.
:::

### Qué no puedes hacer (y está bien)

Como vendedora no cambias precios, no aplicas descuentos ni cortesías y no cancelas cotizaciones. Si el cliente pide un descuento, **no lo prometas**: pásalo a la Dirección.

### Qué hacer si…

:::quehacer El sistema dice que la fecha no está disponible
Otra reservación o un bloqueo ocupa ese día. Ofrece otra fecha; no insistas. Solo la Dirección puede liberar un bloqueo.
:::

:::quehacer El cliente quiere un producto que no aparece en el catálogo
No lo inventes ni lo captures como un concepto libre. Avisa a la Dirección para ver si se puede ofrecer y a qué precio.
:::

:::quehacer La cotización la creó Kooxi o la página web y quieres cambiarle algo
Ábrela en **Eventos → Cotizaciones**, ajusta los conceptos y guarda. Antes de cambiar el total, avisa al cliente: el precio que ya vio es el que espera pagar.
:::
