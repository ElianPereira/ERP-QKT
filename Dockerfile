# Misma versión de Python con la que CI prueba y se compiló requirements.lock (3.12),
# sobre Debian trixie (mismos paquetes de WeasyPrint). Dependabot propone el digest.
FROM python:3.12-slim-trixie
ENV PYTHONDONTWRITEBYTECODE 1
ENV PYTHONUNBUFFERED 1
WORKDIR /app

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    shared-mime-info \
    libcairo2 \
    fonts-liberation \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY . .
# collectstatic solo compila assets, no necesita secretos reales — pero
# settings.py exige DJANGO_SECRET_KEY
# sin default (a propósito) y ninguna variable
# de Railway llega a este paso del build. El "2>/dev/null || true" que había
# aquí escondía ese fallo en cada build: /app/staticfiles/ nunca se generaba
# y la app servía en producción sin CSS ni imágenes (confirmado en Railway:
# "UserWarning: No directory at: /app/staticfiles/" y 404 en cada archivo
# de /static/). El valor de abajo es exclusivo de este RUN (no queda en el
# historial de capas ni en el contenedor final) — Railway sigue inyectando
# el DJANGO_SECRET_KEY real como variable de entorno en tiempo de ejecución, que
# es la que usa la app cuando corre de verdad.
RUN DJANGO_SECRET_KEY=build-only-placeholder-nunca-usado-en-runtime python manage.py collectstatic --noinput

# El proceso de la app corre sin privilegios: una RCE (WeasyPrint, un
# parser de XML/Excel, lo que sea) no debería salir con root dentro del
# contenedor. chown de /app completo porque collectstatic y el checkout ya
# escribieron como root.
#
# El home SÍ se crea (antes era --no-create-home). `useradd` deja
# HOME=/home/appuser en /etc/passwd aunque no cree el directorio, así que sin
# él todo lo que escribe en $HOME fallaba en producción: fontconfig no podía
# cachear ("No writable cache directories" en cada arranque, re-escaneando las
# fuentes en cada render de PDF) y el control server de gunicorn arrancaba con
# "[Errno 13] Permission denied: '/home/appuser'". No es un home interactivo:
# no hay shell de login, solo un directorio escribible para caches.
RUN groupadd --system appuser \
    && useradd --system --gid appuser --create-home --home-dir /home/appuser appuser \
    && chown -R appuser:appuser /app
USER appuser

# gunicorn gthread, 4 procesos × 2 hilos (Issue #543, PR 4): 8 peticiones a la vez en vez
# de 2, así un pico público o una petición lenta no deja al admin esperando turno. Más
# hilos por proceso empeoraron al admin en la prueba de carga (el GIL los turna en un
# núcleo); más procesos cuestan ~200 MB cada uno. Medición en docs/rendimiento/prueba_carga.md.
#
# El seed y crear_grupos_permisos son idempotentes (el seed no degrada una versión
# publicada desde el admin), así que es seguro correrlos en cada arranque. Nunca deben
# tumbar el deploy.
CMD python manage.py migrate --noinput && \
    (python manage.py seed_documentos_legales --publicar || true) && \
    (python manage.py crear_grupos_permisos || true) && \
    (python manage.py diagnosticar_retiro_hospedaje || true) && \
    gunicorn core_erp.wsgi:application \
        --bind 0.0.0.0:${PORT:-8080} \
        --worker-class gthread \
        --workers 4 \
        --threads 2 \
        --timeout 120 \
        --max-requests 5000 \
        --max-requests-jitter 500 \
        --preload \
        --access-logfile -
