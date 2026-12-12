FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir 'cryptography>=42'
COPY proxycheck.py farm.py fleet.py typist.py typists.json profmgr.py holdings.py market.py secrets_store.py notify.py mirror.py naming.json v1sync.py server.py hub.html shell.html logo.png favicon.png favicon.ico hyeong.png meso.png scroll.png setup.cmd ./
COPY agent/dash_agent.pyw agent/violet_read.py agent/logo.png agent/herv.ico ./agent/
ENV PYTHONUNBUFFERED=1
USER nobody
CMD ["python", "server.py"]
