// Token proxy of the jira-digest agent (njs). Each /mcp request gets the agent's own access token
// (client credentials of jira-digest-agent at Keycloak, realm contoso), cached in the shared dict
// `token` until 30 s before it expires, and is handed to @gateway (lab-gateway's /mcp) with it.
// No token → 502, nothing is forwarded. The client secret comes from env CLIENT_SECRET and is
// never logged.
var TOKEN_URL = 'http://keycloak.identity.svc.cluster.local:8080/realms/contoso/protocol/openid-connect/token';

async function token() {
  var cached = ngx.shared.token.get('t');
  if (cached) {
    var sp = cached.indexOf(' ');
    if (Number(cached.slice(0, sp)) > Date.now()) return cached.slice(sp + 1);
  }
  var basic = Buffer.from('jira-digest-agent:' + (process.env.CLIENT_SECRET || '')).toString('base64');
  var res = await ngx.fetch(TOKEN_URL, {method: 'POST', body: 'grant_type=client_credentials',
    headers: {'Content-Type': 'application/x-www-form-urlencoded', 'Authorization': 'Basic ' + basic}});
  if (res.status !== 200) throw new Error('token endpoint answered ' + res.status);
  var j = await res.json();
  if (!j.access_token) throw new Error('no access_token in the answer');
  ngx.shared.token.set('t', (Date.now() + (Number(j.expires_in || 60) - 30) * 1000) + ' ' + j.access_token);
  return j.access_token;
}

async function mcp(r) {
  try {
    r.variables.agent_token = await token();
  } catch (e) {
    r.error('jira-digest token: ' + e.message);
    r.headersOut['Content-Type'] = 'application/json';
    return r.return(502, '{"error":"token proxy: no agent token"}');
  }
  r.internalRedirect('@gateway');
}

export default {mcp};
