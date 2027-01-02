FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN groupadd --gid 10001 psstack && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin psstack
COPY __init__.py bridge.py spec.py demo_api.py example.yaml /app/api_connect/
COPY remote/__init__.py remote/app.py remote/__main__.py remote/client.py /app/api_connect/remote/
USER 10001:10001
EXPOSE 8790
HEALTHCHECK --interval=20s --timeout=3s --start-period=10s --retries=3 CMD ["python","-c","import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8790')+'/healthz',timeout=2).close()"]
ENTRYPOINT ["python","-m","api_connect.remote"]
CMD ["--demo","--host","0.0.0.0","--behind-tls-proxy","--allowed-host","127.0.0.1:*","--allowed-host","localhost:*"]
