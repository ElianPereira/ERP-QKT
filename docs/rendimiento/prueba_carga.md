# Prueba de carga local (Issue #543)

Mide si el admin sigue respondiendo mientras la página pública recibe un pico. Es el
peor caso: sin Cloudflare enfrente, todo el tráfico público llega al origen.

**Criterio de aceptación:** el pico no degrada el admin: el p95 de cada página del admin
en el pico no pasa de su p95 sin carga × 1.25 + 30 ms. El «p95 < 300 ms» que pedía el
Issue #543 no es alcanzable como cifra absoluta: la lista de Cotizaciones tarda ~400 ms
**sin ninguna carga** (es el costo de armar la página, no de la concurrencia; queda como
mejora aparte).

**Actualización 18/12/2026**: la lista hacía 2 consultas por fila (portal y plan de pagos de la
columna de acciones): 215 consultas con 100 filas. Ahora van en el mismo JOIN y son 15; la página
bajó de ~340 ms a ~120 ms sin carga (misma base de 300 cotizaciones). Lo vigila
`comercial/test_admin_lista_cotizaciones.py`.

## Preparar (una vez)

Postgres 16 local (no SQLite: SQLite bloquea la base entera en cada escritura y no
representa producción).

```bash
sudo pg_ctlcluster 16 main start
sudo -u postgres psql -c "CREATE USER qkt WITH PASSWORD 'qkt' CREATEDB;" -c "CREATE DATABASE qkt_carga OWNER qkt;"
```

```bash
export DATABASE_URL=postgres://qkt:qkt@127.0.0.1:5432/qkt_carga
python manage.py migrate --noinput
python manage.py seed_documentos_legales --publicar
python manage.py shell < docs/rendimiento/sembrar_datos_carga.py
python manage.py collectstatic --noinput
```

`sembrar_datos_carga.py` se niega a correr contra una base que no sea local.

## Correr

Arranca gunicorn con los mismos parámetros del `Dockerfile` (sin `DEBUG`, como en
producción; `ERP_RATELIMIT_PROXIES=1` hace que el rate limit lea la IP de
`X-Forwarded-For`, que el script cambia en cada visita; el script manda además
`X-Forwarded-Proto: https`, como el proxy de Railway, para no caer en la redirección a HTTPS):

```bash
DATABASE_URL=postgres://qkt:qkt@127.0.0.1:5432/qkt_carga DJANGO_DEBUG=False DJANGO_ALLOWED_HOSTS=127.0.0.1 \
  gunicorn core_erp.wsgi:application --bind 127.0.0.1:8080 \
  --worker-class gthread --workers 4 --threads 2 --preload
```

En otra terminal:

```bash
python docs/rendimiento/prueba_carga.py --usuario carga --contrasena carga-local-123 --publico 60 --rps 300 --segundos 45
```

`--rps` limita el total de peticiones públicas por segundo (`0` = lo más rápido posible,
útil para ver dónde se satura). Termina con código 0 si cumple el criterio. Para comparar con la configuración anterior,
repite con `--workers 2` y sin `--worker-class`/`--threads`.

## Resultados (17/12/2026)

Máquina de 4 núcleos con gunicorn, Postgres 16 y el generador de carga juntos (producción
tiene 24 vCPU). Base de prueba: 300 cotizaciones. p95 en ms; «público» = landing,
cotizador, sus APIs y el Aviso de Privacidad, cada visita con otra IP.

| Configuración | Público | p95 público | Admin `/admin/` | Lista Cotizaciones | Lista Clientes |
|---|---|---|---|---|---|
| Antes: sync, 2 procesos | sin carga | — | 45 | 416 | 118 |
| Antes: sync, 2 procesos | 300/s | 104 | 63 | 421 | 120 |
| gthread 4 × 4 | 300/s | 17 | 82 | 598 | 137 |
| **gthread 4 × 2 (elegida)** | sin carga | — | 50 | 384 | 102 |
| **gthread 4 × 2 (elegida)** | 300/s | 12 | 55 | 438 | 104 |
| gthread 4 × 2 | saturado (~1,000/s) | 126 | 136 | 837 | 225 |

- Con 300 peticiones públicas por segundo (muy por encima de un pico real, que además
  Cloudflare sirve desde su caché) el admin queda prácticamente igual y el público
  responde 8 veces más rápido que antes.
- 4 hilos por proceso fue peor para el admin que 2: los hilos de un proceso se turnan un
  núcleo (GIL) y una página pesada como la lista de Cotizaciones se estira.
- Saturando la máquina el admin se duplica: es el límite del equipo de prueba, no de
  producción.
- Lo que no mide esta prueba y sí arregla el PR: la solicitud del cotizador ya no espera
  a Brevo ni a Meta (los avisos salen en un pool aparte), y el agente de WhatsApp usa un
  pool fijo en vez de un hilo nuevo por mensaje.
