# Pinned by digest; Dependabot (docker) moves it to new 3.13-slim builds.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY entrypoint.sh bot.py ./
ENV DB_PATH=/data/shinobi.db
VOLUME /data
ENTRYPOINT ["sh", "/app/entrypoint.sh"]
CMD ["python", "bot.py"]
