FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ .

COPY db/mappings /app/db/mappings

RUN grep -oP '(?<=__version__ = ")[^"]+' /app/version.py > /app/BUILD_VERSION

RUN adduser --disabled-password --no-create-home appuser
USER appuser

EXPOSE 5000

CMD ["gunicorn", "-w", "4", "--timeout", "180", "-b", "0.0.0.0:5000", "app:create_app()"]
