// Token proxy of the jira-digest agent (njs). Each /mcp or /v1/chat/completions request gets the
// agent's own access token (client credentials of jira-digest-agent at Keycloak, realm contoso),
// cached in the shared dict `token` until 30 s before it expires, and is handed to @gateway (the
// same path on lab-gateway's listener http) with it. No token → 502, nothing is forwarded. The
// client secret comes from env CLIENT_SECRET and is never logged.
//
// Run cap: kagent 0.10.7's Go runtime has no step limit, so a model request whose messages already
// hold MAX_TOOL_CALLS tool results since the last user message is answered here, without the model:
// the run ends saying it stopped at the cap. Every forwarded model request with tools gets
// parallel_tool_calls: false, so a turn adds at most one call and the cap is exact.
var TOKEN_URL = 'http://keycloak.identity.svc.cluster.local:8080/realms/contoso/protocol/openid-connect/token';
var MAX_TOOL_CALLS = 8;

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

async function forward(r, path, location) {
  try {
    r.variables.agent_token = await token();
  } catch (e) {
    r.error('jira-digest token: ' + e.message);
    r.headersOut['Content-Type'] = 'application/json';
    return r.return(502, '{"error":"token proxy: no agent token"}');
  }
  r.variables.agent_path = path;
  r.internalRedirect(location || '@gateway');
}

async function mcp(r) {
  return forward(r, '/mcp');
}

// Tool results since the last user message: the current run's tool calls so far.
function toolCalls(messages) {
  var n = 0;
  for (var i = messages.length - 1; i >= 0 && messages[i].role !== 'user'; i--) {
    if (messages[i].role === 'tool') n++;
  }
  return n;
}

async function chat(r) {
  var req;
  try { req = JSON.parse(r.requestText || ''); } catch (e) { req = null; }
  if (req && toolCalls(req.messages || []) >= MAX_TOOL_CALLS) {
    var text = 'Stopped: this run reached its limit of ' + MAX_TOOL_CALLS + ' tool calls.';
    var base = {id: 'jira-digest-cap', created: Math.floor(Date.now() / 1000), model: String(req.model || '')};
    if (req.stream) {
      r.headersOut['Content-Type'] = 'text/event-stream';
      var chunk = Object.assign({object: 'chat.completion.chunk',
        choices: [{index: 0, delta: {role: 'assistant', content: text}, finish_reason: 'stop'}]}, base);
      return r.return(200, 'data: ' + JSON.stringify(chunk) + '\n\ndata: [DONE]\n\n');
    }
    r.headersOut['Content-Type'] = 'application/json';
    return r.return(200, JSON.stringify(Object.assign({object: 'chat.completion',
      choices: [{index: 0, message: {role: 'assistant', content: text}, finish_reason: 'stop'}],
      usage: {prompt_tokens: 0, completion_tokens: 0, total_tokens: 0}}, base)));
  }
  if (!req) {
    r.headersOut['Content-Type'] = 'application/json';
    return r.return(400, '{"error":"token proxy: the body is not JSON"}');
  }
  if (req.tools) req.parallel_tool_calls = false;
  r.variables.agent_body = JSON.stringify(req);
  return forward(r, '/v1/chat/completions', '@gateway_chat');
}

export default {mcp, chat};
