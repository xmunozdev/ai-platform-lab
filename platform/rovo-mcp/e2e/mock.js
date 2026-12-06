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
//    the fake Contoso data (data/fake-contoso/jira.json, mounted by install.sh) as JSON text;
//  - tools/call whose arguments contain "UNAVAILABLE": HTTP 503 (still counted), so smoke can
//    prove the gateway doesn't retry a tool call.
import fs from 'fs';

var TOOLS = [
  {name: 'searchJiraIssuesUsingJql', description: 'Search Jira issues with JQL (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, jql: {type: 'string'}}, required: ['cloudId', 'jql']}},
  {name: 'getJiraIssue', description: 'Get one Jira issue (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, issueIdOrKey: {type: 'string'}}, required: ['cloudId', 'issueIdOrKey']}},
  {name: 'getJiraCurrentUser', description: 'Get the current Jira user (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}}, required: ['cloudId']}},
  {name: 'searchConfluence', description: 'Search Confluence with CQL (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, cql: {type: 'string'}}, required: ['cloudId', 'cql']}},
  {name: 'getConfluenceContent', description: 'Get one Confluence page (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}, pageId: {type: 'string'}}, required: ['cloudId', 'pageId']}},
  {name: 'listConfluenceSpaces', description: 'List Confluence spaces (read).',
    inputSchema: {type: 'object', properties: {cloudId: {type: 'string'}}, required: ['cloudId']}},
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
function mcp(r) {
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
        capabilities: {tools: {listChanged: false}}, serverInfo: {name: 'rovo-mcp-mock', version: '0.0.1'}});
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
export default {mcp, calls, cloudids};
