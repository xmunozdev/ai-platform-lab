# contoso-hr MCP server. Build from the repo root (the fake data lives in tenants/contoso/systems/fake-contoso/hr):
#   docker build -f tenants/contoso/systems/contoso-hr/app/Dockerfile -t ghcr.io/xmunozdev/contoso-hr:<tag> .
FROM python:3.13.18-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90
LABEL org.opencontainers.image.source=https://github.com/xmunozdev/ai-platform-lab \
      org.opencontainers.image.description="contoso-hr MCP server (fake HR data)"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HR_DATA=/app/data PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY tenants/contoso/systems/contoso-hr/app/requirements.txt .
RUN pip install --no-cache-dir --no-deps --root-user-action=ignore -r requirements.txt
COPY tenants/contoso/systems/fake-contoso/hr/*.json data/
COPY tenants/contoso/systems/contoso-hr/app/*.py ./
# The unit tests gate the build, then leave the image.
RUN python -m unittest -q test_server && rm test_server.py
USER 10001:10001
EXPOSE 8080
CMD ["python", "server.py"]
