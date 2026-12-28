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

Al final viene la **Revisión del contador**, para que anote sus cifras, y el seguimiento del mes anterior.

:::nota
El ingreso del resultado no es igual a la base del ISR. Un cobro anticipado se vuelve ingreso el día del evento, y el ISR se paga sobre lo cobrado.
:::

:::rol DIRECCION
### Enviarlo

1. Cuando ya están procesados los estados de cuenta de **todas** las cuentas, el sistema abre el cierre y te deja un pendiente. No envía nada solo.
2. Abre **Contabilidad → Cierres** y el mes. Arriba aparece lo que falta; lo marcado *Falta para poder enviar* se resuelve primero (casi siempre, generar la conciliación).
3. Toca **Ver PDF** y revísalo.
4. Escribe tus **notas**: dudas, movimientos raros, qué quieres que revise.
5. Toca **Enviar al contador**. Guarda las notas y manda el PDF a su correo.

Si después corriges algo, usa **Volver a enviar**: le llega como *actualizado*. Con **El que se envió** descargas la última versión que recibió.

### Cuando conteste

En el mismo cierre, pestaña **Respuesta del contador**, captura sus ingresos, sus costos y gastos y sus observaciones. El sistema muestra la diferencia contra lo que se le envió, y el siguiente cierre la lleva impresa. Su ISR y su IVA no se capturan: salen del acuse que manda.
:::

:::rol CONTADOR
### Qué se espera de ti

1. Revisa el PDF y anota tus cifras en la tabla del final.
2. Responde al correo con ellas y con lo que haya que corregir o clasificar distinto.
3. Manda el acuse de la declaración como siempre, a **impuestos@quintakooxtanil.com**. Con él, el sistema compara solo el ISR y el IVA.
:::

:::nohagas
Tomar el PDF como declaración. Es una propuesta del sistema: la contabilidad y la declaración las define el contador.
:::
