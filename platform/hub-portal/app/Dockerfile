# Hub portal (ADR 0029). Build from the repo root:
#   docker build -f platform/hub-portal/app/Dockerfile -t ghcr.io/xmunozdev/hub-portal:<tag> .
FROM python:3.13.18-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90
LABEL org.opencontainers.image.source=https://github.com/xmunozdev/ai-platform-lab \
      org.opencontainers.image.description="Hub portal: owner-only admin pages over agents and MCP"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY platform/hub-portal/app/requirements.txt .
RUN pip install --no-cache-dir --no-deps --root-user-action=ignore -r requirements.txt
# Pico.css 2.1.1 (MIT), classless build, pinned by checksum; served from the image, no CDN.
ADD --checksum=sha256:61207a40ffc02a42d1e50143651c121beab70ed413c934c1ff84fa263ba436b0 \
    https://cdn.jsdelivr.net/npm/@picocss/pico@2.1.1/css/pico.classless.min.css static/pico.css
RUN chmod 644 static/pico.css
COPY platform/hub-portal/app/*.py ./
# The catalog generator the tool-role form runs (with the validation CI runs).
COPY catalog/mcp.py ./
COPY platform/hub-portal/app/templates/ templates/
# The unit tests gate the build, then leave the image.
RUN python -m unittest -q test_server && rm test_server.py
USER 10001:10001
CMD ["python", "server.py"]
