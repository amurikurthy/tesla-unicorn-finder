FROM python:3.13-slim
LABEL org.opencontainers.image.title="Tesla Unicorn Finder" \
      org.opencontainers.image.description="A private database of used Teslas found in ads, ranked by what you want"
COPY app/ /app/
ARG BUILD=
RUN printf '%s' "$BUILD" > /app/BUILD && python -m compileall -q /app
ENV PYTHONUNBUFFERED=1 UNICORN_FINDER_UID=10001
VOLUME ["/config", "/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "/app/main.py", "health"]
CMD ["python", "/app/main.py"]
