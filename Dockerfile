# Pinned by digest; Dependabot (docker) moves it to new 3.13-slim builds.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY entrypoint.sh bot.py ./
ENV DB_PATH=/data/shinobi.db
VOLUME /data
ENTRYPOINT ["sh", "/app/entrypoint.sh"]
CMD ["python", "bot.py"]
