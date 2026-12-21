# miniAnki bridge. Build from the repository root:
#   docker build -f bridge/Dockerfile -t minianki-bridge .
# Works on x86-64 and ARM (Oracle Cloud's free Ampere servers).

# The scheduler (ankicore) as a Linux library, for the add-on's merge and export.
FROM rust:1-slim-trixie AS hostlib
WORKDIR /src
COPY ankicore ankicore
COPY tools/hostlib tools/hostlib
RUN cd tools/hostlib && cargo build --release --locked

FROM python:3.13-slim-trixie
# Qt draws the card fonts and images without a screen (offscreen); the fonts cover
# Latin (with Vietnamese), CJK and symbols for cards whose note type names no font here.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libegl1 libxkbcommon0 libfontconfig1 libglib2.0-0 libdbus-1-3 \
        fonts-noto-core fonts-noto-cjk fonts-dejavu-core fonts-liberation2 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "anki==26.9.5" "PyQt6==6.12.1" "PyQt6-Qt6==6.12.1"

WORKDIR /app
COPY addon/x4proanki /app/addon/x4proanki
COPY --from=hostlib /src/tools/hostlib/target/release/libankicore_host.so /app/addon/x4proanki/
COPY bridge/minianki_bridge /app/bridge/minianki_bridge
RUN useradd --uid 10010 --create-home bridge && mkdir /data && chown bridge /data
USER bridge
ENV PYTHONPATH=/app/bridge MINIANKI_ADDON_DIR=/app/addon MINIANKI_BRIDGE_DATA=/data \
    QT_QPA_PLATFORM=offscreen PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"
ENTRYPOINT ["python", "-m", "minianki_bridge"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]
