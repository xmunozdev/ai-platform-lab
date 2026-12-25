# Hub portal (ADR 0029). Build from the repo root:
#   docker build -f platform/experience/hub-portal/app/Dockerfile -t ghcr.io/xmunozdev/hub-portal:<tag> .
FROM python:3.13.18-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90
LABEL org.opencontainers.image.source=https://github.com/xmunozdev/ai-platform-lab \
      org.opencontainers.image.description="Hub portal: owner-only admin pages over agents and MCP"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY platform/experience/hub-portal/app/requirements.txt .
RUN pip install --no-cache-dir --no-deps --root-user-action=ignore -r requirements.txt
# Pico.css 2.1.1 (MIT), classless build, pinned by checksum; served from the image, no CDN.
ADD --checksum=sha256:61207a40ffc02a42d1e50143651c121beab70ed413c934c1ff84fa263ba436b0 \
    https://cdn.jsdelivr.net/npm/@picocss/pico@2.1.1/css/pico.classless.min.css static/pico.css
# highlight.js 11.11.1 (BSD-3-Clause), common languages (YAML, JSON, diff, Markdown), pinned likewise.
ADD --checksum=sha256:c4a399dd6f488bc97a3546e3476747b3e714c99c57b9473154c6fb8d259b9381 \
    https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/highlight.min.js static/highlight.min.js
COPY platform/experience/hub-portal/app/static/ static/
RUN chmod 644 static/*
COPY platform/experience/hub-portal/app/*.py platform/experience/hub-portal/app/field-docs.json ./
# The catalog generators the tool-role and agent forms run (with the validation CI runs).
COPY platform/catalog/mcp.py platform/catalog/hosted.py platform/catalog/workflows.py platform/catalog/chat_prompt.py ./
# The landing page's generator, and the HR system's rules it shows: a role form's PR carries the page.
COPY platform/experience/landing/gen.py platform/experience/landing/walkthrough.py tenants/contoso/systems/contoso-hr/app/hr.py ./
COPY platform/experience/hub-portal/app/templates/ templates/
# The unit tests gate the build, then leave the image.
RUN python -m unittest -q test_server && rm test_server.py
USER 10001:10001
CMD ["python", "server.py"]
