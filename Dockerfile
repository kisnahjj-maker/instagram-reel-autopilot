FROM python:3.12-slim

# ffmpeg for the render pipeline
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY assets ./assets
COPY docs ./docs
COPY pytest.ini Makefile ./
COPY tests ./tests
COPY docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh

RUN mkdir -p /app/storage
ENV PYTHONUNBUFFERED=1
EXPOSE 8000

CMD ["/app/docker-entrypoint.sh"]
