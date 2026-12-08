FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir 'cryptography>=42'
COPY secrets_store.py notify.py server.py index.html shell.html logo.png favicon.png favicon.ico hyeong.png ./
ENV PYTHONUNBUFFERED=1
USER nobody
CMD ["python", "server.py"]
