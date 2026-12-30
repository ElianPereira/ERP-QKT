---
titulo: Cierre mensual para el contador
capitulo: Contabilidad
orden: 1240
roles: [CONTADOR, DIRECCION]
---
Cada mes el sistema arma **un solo PDF** con todo lo que el contador necesita para revisar. El contador lleva su propia contabilidad; la meta es que sus resultados y los del sistema terminen siendo iguales, y que él se dedique a supervisar.

### Qué trae

| Sección | Contenido |
|---|---|
| 1. Estado de cuenta | Los movimientos de cada cuenta bancaria, con la póliza de cada uno |
| 2. Movimientos contables | Todas las pólizas aplicadas del mes, renglón por renglón |
| 3. Conciliación bancaria | Banco contra libros y las partidas pendientes |
| 4. Facturas de ingreso | Base, IVA, retenciones y folio fiscal de cada cobro; las notas de crédito restan |
| 5. Propuesta de resultado | Ingresos, costos y gastos del mes y del año, con la balanza |
| 6. ISR e IVA | Lo mismo que el reporte *Impuestos del mes* |
| 7. Notas | Lo que escribió la Dirección y lo que el sistema detectó pendiente |

Para consultarlo cuando quieras, entra al **Generador de reportes**, elige el mes en *Cierre mensual* y oprime **PDF**. Sale con los libros como están en ese momento y no se le envía a nadie.

Al final viene la **Revisión del contador**, para que anote sus cifras, y el seguimiento del mes anterior.

:::nota
El ingreso del resultado no es igual a la base del ISR. Un cobro anticipado se vuelve ingreso el día del evento, y el ISR se paga sobre lo cobrado.
:::

:::rol DIRECCION
### Se envía solo

No tienes que revisarlo ni enviarlo. A las 9:40 de la mañana, en cuanto están procesados los estados de cuenta de **todas** las cuentas, el sistema genera la conciliación que falte, arma el PDF y lo manda al contador por correo. Kooxi se lo manda también por WhatsApp. Es **uno por mes con todas las cuentas**, no uno por cuenta.

Lo que no cuadre no detiene el envío: sale escrito en las notas para que el contador lo vea. Si no se pudo enviar, te llega un pendiente con el motivo y se intenta otra vez al día siguiente.

### Lo que contesta el contador

Kooxi anota sus observaciones y sus cifras en **Contabilidad → Cierres**, en la pestaña **Respuesta del contador**, y te deja un pendiente por cada observación. Lo que llegue por correo se captura ahí a mano. El siguiente cierre lleva impresa la comparación. Su ISR y su IVA salen del acuse que manda.

Si corriges algo en los libros, abre el cierre y toca **Volver a enviar**: le llega como *actualizado*.

### De qué número se aceptan respuestas

Del contador capturado en **Comunicación → Responsables**. Si no hay, del WhatsApp de **Facturación → Contador**.
:::

:::rol CONTADOR
### Qué se espera de ti

1. Revisa el PDF. Te llega al correo y Kooxi te lo manda por WhatsApp; si solo ves un aviso, contéstalo y te llega el archivo.
2. Toca **Todo correcto**, o escríbele a Kooxi qué corregir y tus totales de ingresos y de costos y gastos. Kooxi solo lee texto: un archivo va por correo.
3. Manda el acuse de la declaración como siempre, a **impuestos@quintakooxtanil.com**. Con él, el sistema compara solo el ISR y el IVA.
:::

:::nohagas
Tomar el PDF como declaración. Es una propuesta del sistema: la contabilidad y la declaración las define el contador.
:::
