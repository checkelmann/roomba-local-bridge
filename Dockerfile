FROM ghcr.io/home-assistant/amd64-base-python:3.12-alpine3.21

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY run.sh /

RUN chmod +x /run.sh

CMD ["/run.sh"]
