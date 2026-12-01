FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && install -d -o 10001 -g 10001 -m 0750 /data
COPY agenda_myges ./agenda_myges
USER 10001:10001
CMD ["gunicorn", "--no-control-socket", "--bind", "0.0.0.0:8000", "--threads", "4", "agenda_myges.web:create_app()"]
