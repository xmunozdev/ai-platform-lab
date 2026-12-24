// Rovo MCP stand-in for e2e (njs). A minimal StreamableHTTP MCP server:
//  - every request: 401 unless Authorization equals env ATLASSIAN_AUTH (the Secret's value), so a
//    200 proves the gateway injected the Secret and dropped what the client sent;
//  - initialize (echoes protocolVersion, sets Mcp-Session-Id), notifications → 202,
//    tools/list (the six read tools of the allowlist and two write tools, Rovo's names),
//    tools/call → text "mock <tool> auth-ok";
//  - every tools/call is counted per tool (shared dict `calls`); GET /calls returns the counts,
//    so smoke can prove a denied call never reached upstream;
//  - tools/list is padded past 128 KiB, like Rovo's real list (tens of KB): smoke must parse a
//    big reply whole (a 4000-char cut once broke a VM deploy);
//  - every tools/call records the cloudId it arrived with (shared dict `cloudids`, keyed by
//    arguments.issueIdOrKey, else the tool name; "(none)" if absent); GET /cloudids returns them,
//    so smoke can prove the gateway set the site;
//  - tools/call whose arguments contain "FAIL": a JSON-RPC error that echoes the arguments, like
//    an upstream error can; smoke checks that the trace doesn't carry it (ADR 0014);
//  - searchJiraIssuesUsingJql whose jql says "project = <KEY>" and "status != Done": those issues of
//    the fake Contoso data (tenants/contoso/systems/fake-contoso/jira.json, mounted by install.sh) as JSON text;
//  - tools/call whose arguments contain "UNAVAILABLE": HTTP 503 (still counted), so smoke can
//    prove the gateway doesn't retry a tool call;
//  - every request that carries a GitHub token (header x-github-token, or "ghu-" in Authorization)
//    is counted (shared dict `leaks`, key "rovo"); GET /leaks returns the counts.
// github: the GitHub MCP stand-in on /mcp/ (the github target, flux/e2e). 401 unless
// Authorization is "Bearer ghu-e2e-fake-<login>", the token platform/identity/keycloak's GitHub stand-in
// issues; tools/call answers "mock github <tool> as <login>: …", so a smoke sees whose token
// arrived (create_pull_request: "opened PR 8 from <head> into <base>"; get_me: {"login"} as JSON). Like the real server it
// also offers merge_pull_request and delete_file, which the allowlist must hide. Every tools/call
// is counted as calls "github:<tool>" (GET /calls). A request still carrying header
// x-github-token counts as leaks "github".
import fs from 'fs';

var TOOLS = [
  {name: 'searchJiraIssuesUsingJql', description: 'Search Jira issues with JQL (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, jql: {type: 'string'}}, required: ['cloudId', 'jql']}},
  {name: 'getJiraIssue', description: 'Get one Jira issue (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, issueIdOrKey: {type: 'string'}}, required: ['cloudId', 'issueIdOrKey']}},
  {name: 'atlassianUserInfo', description: 'Get the current user (read).',
    inputSchema: {type: 'object', properties: {}}},
  {name: 'searchConfluence', description: 'Search Confluence with CQL (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, cql: {type: 'string'}}, required: ['cloudId', 'cql']}},
  {name: 'getConfluenceContent', description: 'Get one Confluence page (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, pageId: {type: 'string'}}, required: ['cloudId', 'pageId']}},
  {name: 'createJiraIssue', description: 'Create a Jira issue (write).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, projectKey: {type: 'string'}, summary: {type: 'string'}}, required: ['cloudId', 'projectKey', 'summary']}},
  {name: 'editJiraIssue', description: 'Edit a Jira issue (write).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, issueIdOrKey: {type: 'string'}, fields: {type: 'object'}}, required: ['cloudId', 'issueIdOrKey', 'fields']}}
];
// Long JQL help text, as Rovo's descriptions carry; repeated past the 128 KiB argv limit.
var PAD = new Array(2400).join(' JQL: project = ITS AND status != Done ORDER BY updated DESC.');
TOOLS[0].description += PAD;
function send(r, code, obj) {
  r.headersOut['Content-Type'] = 'application/json';
  r.return(code, JSON.stringify(obj));
}
function result(r, id, res) { send(r, 200, {jsonrpc: '2.0', id: id, result: res}); }
function error(r, id, code, msg) { send(r, 200, {jsonrpc: '2.0', id: id, error: {code: code, message: msg}}); }
function leaked(r, key) {
  if (r.headersIn['x-github-token'] !== undefined || /ghu-/.test(r.headersIn.Authorization || '')) {
    ngx.shared.leaks.incr(key, 1, 0);
  }
}
function mcp(r) {
  leaked(r, 'rovo');
  var want = process.env.ATLASSIAN_AUTH;
  if (!want || r.headersIn.Authorization !== want) {
    return send(r, 401, {error: 'mock: Authorization is not the atlassian-mcp Secret value'});
  }
  if (r.method === 'DELETE') return r.return(200);
  if (r.method !== 'POST') return r.return(405);
  var req;
  try { req = JSON.parse(r.requestText || ''); } catch (e) { return send(r, 400, {error: 'mock: body is not JSON'}); }
  var p = req.params || {};
  if (req.id === undefined) return r.return(202); // a notification
  switch (req.method) {
    case 'initialize':
      r.headersOut['Mcp-Session-Id'] = 'mock-session-' + Date.now();
      return result(r, req.id, {protocolVersion: p.protocolVersion || '2025-06-18',
        capabilities: {tools: {listChanged: false}}, serverInfo: {name: 'mcp-mock', version: '0.0.1'}});
    case 'ping':
      return result(r, req.id, {});
    case 'tools/list':
      return result(r, req.id, {tools: TOOLS});
    case 'tools/call':
      ngx.shared.calls.incr(String(p.name), 1, 0); // before any check: every call that arrives
      var a = p.arguments || {};
      ngx.shared.cloudids.set(String(a.issueIdOrKey || p.name), a.cloudId === undefined ? '(none)' : String(a.cloudId));
      var args = JSON.stringify(p.arguments || {});
      if (!TOOLS.some(function (t) { return t.name === p.name; })) return error(r, req.id, -32602, 'mock: unknown tool ' + p.name);
      if (args.indexOf('UNAVAILABLE') >= 0) return send(r, 503, {error: 'mock: unavailable'});
      if (args.indexOf('FAIL') >= 0) return error(r, req.id, -32000, 'mock: JQL error in ' + args);
      var open = p.name === 'searchJiraIssuesUsingJql' && openIssues(String(a.jql || ''));
      return result(r, req.id, {content: [{type: 'text', text: open || 'mock ' + p.name + ' auth-ok'}], isError: false});
    default:
      return error(r, req.id, -32601, 'mock: method not found ' + req.method);
  }
}
var GITHUB = ['get_me', 'search_pull_requests', 'pull_request_read', 'list_issues',
  'search_repositories', 'get_file_contents'].map(function (n) {
  return {name: n, description: 'GitHub ' + n + ' (read).',
    inputSchema: {type: 'object', properties: {query: {type: 'string'}}, required: n === 'get_me' ? [] : ['query']}};
}).concat([['create_branch', ['owner', 'repo', 'branch']], ['create_or_update_file', ['owner', 'repo', 'path', 'content', 'message', 'branch']],
  ['push_files', ['owner', 'repo', 'branch', 'message']], ['create_pull_request', ['owner', 'repo', 'title', 'head', 'base']],
  ['merge_pull_request', ['owner', 'repo', 'pullNumber']], ['delete_file', ['owner', 'repo', 'path', 'message', 'branch']]
].map(function (t) {
  var props = {};
  t[1].forEach(function (k) { props[k] = {type: 'string'}; });
  return {name: t[0], description: 'GitHub ' + t[0] + ' (write).', inputSchema: {type: 'object', properties: props, required: t[1]}};
}));
function github(r) {
  if (r.headersIn['x-github-token'] !== undefined) ngx.shared.leaks.incr('github', 1, 0);
  var m = (r.headersIn.Authorization || '').match(/^Bearer ghu-e2e-fake-([a-z0-9-]+)$/);
  if (!m) return send(r, 401, {message: 'Bad credentials'});
  if (r.method === 'DELETE') return r.return(200);
  if (r.method !== 'POST') return r.return(405);
  var req;
  try { req = JSON.parse(r.requestText || ''); } catch (e) { return send(r, 400, {error: 'mock: body is not JSON'}); }
  var p = req.params || {};
  if (req.id === undefined) return r.return(202);
  switch (req.method) {
    case 'initialize':
      r.headersOut['Mcp-Session-Id'] = 'github-mock-' + Date.now();
      return result(r, req.id, {protocolVersion: p.protocolVersion || '2025-06-18',
        capabilities: {tools: {listChanged: false}}, serverInfo: {name: 'github-mcp-mock', version: '0.0.1'}});
    case 'ping':
      return result(r, req.id, {});
    case 'tools/list':
      return result(r, req.id, {tools: GITHUB});
    case 'tools/call':
      ngx.shared.calls.incr('github:' + p.name, 1, 0);
      var a = p.arguments || {};
      if (p.name === 'create_pull_request') {
        return result(r, req.id, {content: [{type: 'text', text: 'mock github create_pull_request as ' + m[1] +
          ': opened PR 8 from ' + a.head + ' into ' + a.base}], isError: false});
      }
      if (p.name === 'get_me') {  // like the real server's: the account as JSON
        return result(r, req.id, {content: [{type: 'text', text: JSON.stringify({login: m[1]})}], isError: false});
      }
      var prs = [{number: 7, title: 'Fix flaky test', state: 'open', user: {login: m[1]}}];
      return result(r, req.id, {content: [{type: 'text', text: 'mock github ' + p.name + ' as ' + m[1] + ': ' +
        JSON.stringify(prs)}], isError: false});
    default:
      return error(r, req.id, -32601, 'mock: method not found ' + req.method);
  }
}
// GET /leaks: {"rovo"|"github": <requests that carried a GitHub token where none belongs>}.
function leaks(r) {
  var out = {};
  ngx.shared.leaks.keys().forEach(function (k) { out[k] = ngx.shared.leaks.get(k); });
  send(r, 200, out);
}
// "project = X AND status != Done" over the fake data: [{key, summary, status}] as JSON, else null.
function openIssues(jql) {
  var project = jql.match(/project\s*=\s*(\w+)/), notDone = /status\s*!=\s*Done/i.test(jql);
  if (!project || !notDone) return null;
  var all = JSON.parse(fs.readFileSync('/etc/nginx/jira/jira.json', 'utf8'));
  return JSON.stringify(all.filter(function (i) {
    return i.key.indexOf(project[1] + '-') === 0 && i.status !== 'Done';
  }).map(function (i) { return {key: i.key, summary: i.summary, status: i.status}; }));
}
// GET /calls: {"<tool>": <tools/call count>} since the stand-in started.
function calls(r) {
  var out = {};
  ngx.shared.calls.keys().forEach(function (k) { out[k] = ngx.shared.calls.get(k); });
  send(r, 200, out);
}
// GET /cloudids: {"<issueIdOrKey or tool>": "<cloudId it arrived with>"}.
function cloudids(r) {
  var out = {};
  ngx.shared.cloudids.keys().forEach(function (k) { out[k] = ngx.shared.cloudids.get(k); });
  send(r, 200, out);
}
export default {mcp, calls, cloudids, github, leaks};
