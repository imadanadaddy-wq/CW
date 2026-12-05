FROM python:3.13-slim
WORKDIR /app
COPY proxycheck.py farm.py server.py index.html shell.html logo.png setup.cmd ./
ENV PYTHONUNBUFFERED=1
USER nobody
CMD ["python", "server.py"]
