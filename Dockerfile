# Build the CSS with the standalone Tailwind CLI (no Node needed).
FROM debian:bookworm-slim AS css
ARG TAILWIND_VERSION=v4.3.5
ADD https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-linux-x64 /usr/local/bin/tailwindcss
RUN chmod +x /usr/local/bin/tailwindcss
WORKDIR /src
COPY assets ./assets
COPY templates ./templates
COPY core ./core
COPY capacity ./capacity
COPY backlog ./backlog
RUN tailwindcss -i assets/input.css -o app.css --minify

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DEBUG=0 DB_PATH=/data/db.sqlite3
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=css /src/app.css static/css/app.css
# OpenShift runs the container with a random user in group 0.
RUN SECRET_KEY=build python manage.py collectstatic --noinput \
    && mkdir -p /data \
    && chgrp -R 0 /app /data && chmod -R g=u /app /data
USER 1001
EXPOSE 8000
CMD ["sh", "scripts/start.sh"]
