"""contoso-hr: MCP server (Streamable HTTP, stateless) over fake HR data.

Resource server for audience `contoso-hr`: every request needs a realm-contoso access token
minted for it (the gateway's RFC 8693 exchange, ADR 0025). Signature (realm JWKS), issuer,
audience and expiry are checked here; anything else gets 401. Rows are filtered by the token's
subject (hr.py), so this is the last line of defence behind the gateway.
"""

import logging
import os

import anyio
import jwt
import uvicorn
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.auth.middleware.auth_context import get_access_token
from starlette.requests import Request
from starlette.responses import PlainTextResponse

import hr

ISSUER = os.environ.get("ISSUER", "https://auth.lab.xmunoz.dev/realms/contoso")
JWKS_URL = os.environ.get(
    "JWKS_URL", "http://keycloak.identity.svc.cluster.local:8080/realms/contoso/protocol/openid-connect/certs")
AUDIENCE = "contoso-hr"


class JwtVerifier:
    """Offline validation: keys cached 5 min (a revoked user keeps access ≤ token lifetime)."""

    def __init__(self, jwks: jwt.PyJWKClient, issuer: str = ISSUER, audience: str = AUDIENCE):
        self.jwks, self.issuer, self.audience = jwks, issuer, audience

    def decode(self, token: str) -> dict:
        key = self.jwks.get_signing_key_from_jwt(token).key
        c = jwt.decode(token, key, algorithms=["RS256"], audience=self.audience, issuer=self.issuer,
                          options={"require": ["exp", "iat", "iss", "aud", "sub", "preferred_username"]})
        if c.get("typ") != "Bearer":  # an access token, never an ID token for this audience
            raise jwt.InvalidTokenError("not an access token")
        return c

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            c = await anyio.to_thread.run_sync(self.decode, token)
        except (jwt.PyJWTError, OSError, ValueError):
            return None
        return AccessToken(token=token, client_id=c.get("azp", ""), scopes=c.get("scope", "").split(),
                           expires_at=c["exp"], resource=self.audience, subject=c["sub"], claims=c)


def caller() -> tuple[str, set[str]]:
    c = get_access_token().claims
    return c["preferred_username"], set(c.get("realm_access", {}).get("roles", []))


log = logging.getLogger("contoso-hr")


def audit(row, requester, approver, by):
    """The audit record of a booking: who asked, who approved, under which identity (fake names; no tokens)."""
    log.warning("audit book_absence %s employee=%s requester=%s approver=%s by=%s",
                row["id"], row["employee"], requester, approver, by)


def run(fn, *args):
    """A refusal reaches the client as a tool error with its reason (no traceback logged)."""
    try:
        return fn(*args)
    except (hr.Forbidden, ValueError) as e:
        raise ToolError(str(e)) from None


mcp = MCPServer(
    "contoso-hr",
    instructions="Contoso Iberia HR data (fake). Results are limited to what the signed-in user may see.",
    token_verifier=JwtVerifier(jwt.PyJWKClient(JWKS_URL, cache_jwk_set=True, lifespan=300, timeout=5)),
    auth=AuthSettings(issuer_url=ISSUER, resource_server_url=None),
)


@mcp.tool()
def get_my_absences() -> list[dict]:
    """Your own absences (vacation, sick leave, training, parental leave)."""
    return hr.my_absences(caller()[0])


@mcp.tool()
def get_team_absences() -> list[dict]:
    """Absences of your direct reports (managers) or of every team (HR)."""
    return run(hr.team_absences, *caller())


@mcp.tool()
def get_salary_bands() -> list[dict]:
    """Salary bands by job title (HR and Finance only)."""
    return run(hr.salary_bands, caller()[1])


@mcp.tool()
def book_absence(employee: str, start: str, end: str, requester: str, approver: str) -> dict:
    """Books an approved vacation (start, end: YYYY-MM-DD) for employee, as its approver: hr, or the employee's manager."""
    row = run(hr.book_absence, *caller(), employee, start, end, requester, approver)
    audit(row, requester, approver, caller()[0])
    return row


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def tracing() -> None:
    """Export the SDK's MCP spans (method and tool names, no arguments) when OTLP is configured."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)


if __name__ == "__main__":
    tracing()
    app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="info", access_log=False)
