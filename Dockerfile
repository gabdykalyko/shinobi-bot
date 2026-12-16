# Pinned by digest; Dependabot (docker) moves it to new 3.13-slim builds.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY entrypoint.sh bot.py ./
ENV DB_PATH=/data/shinobi.db
VOLUME /data
ENTRYPOINT ["sh", "/app/entrypoint.sh"]
CMD ["python", "bot.py"]
