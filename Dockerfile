FROM python:3.13-slim
LABEL org.opencontainers.image.title="Tesla Unicorn Finder" \
      org.opencontainers.image.description="Look up used Teslas by VIN with your own Tesla developer account"
RUN pip install --no-cache-dir --disable-pip-version-check cryptography==50.0.1
COPY app/ /app/
ARG BUILD=
RUN printf '%s' "$BUILD" > /app/BUILD && python -m compileall -q /app
ENV PYTHONUNBUFFERED=1 UNICORN_FINDER_UID=10001
VOLUME ["/config", "/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "/app/main.py", "health"]
CMD ["python", "/app/main.py"]
