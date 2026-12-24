FROM python:3.12-alpine

WORKDIR /app
COPY ledger-server.py register.html retirement.html /app/

VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/ping', timeout=2)" || exit 1

CMD ["python3", "/app/ledger-server.py", "--dir", "/data", "--app-dir", "/app", "--host", "0.0.0.0", "--port", "8787"]
