FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY recon ./recon
RUN pip install --no-cache-dir . && useradd --create-home app && mkdir /data && chown app /data
USER app
ENV RECON_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["recon", "serve", "--host", "0.0.0.0"]
