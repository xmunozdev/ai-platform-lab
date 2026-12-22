// Model provider stand-ins for e2e (njs). Each concrete model's baseURL ends in
// /<model resource name>, so replies name the model that served an alias.
//
// gemini(r): the native generateContent API, strict where the real one is:
//  - 400 "Unknown name exclusiveMinimum ... Cannot find field" if a tool schema carries
//    exclusiveMinimum/exclusiveMaximum (the real Gemini API rejects both);
//  - 400 like the real API if a declaration's parameters is an object without properties;
//  - with tools: a functionCall carrying thoughtSignature "mock-sig-<model>" and args {n: 2, params:
//    "<names of the declarations that have parameters, comma-separated>", query: "<the last text part>"}
//    (web_search needs a query; the other tools ignore it), of the first declared
//    function named like a word of the last text part, or ending in _<word>, else the first, unless
//    that text says "use <name>" naming no declared function (a tool switched off or not offered):
//    then the text reply below, no call;
//  - with a functionResponse: 400 unless that signature came back on the functionCall; then text
//    "mock <model> tool result ok: <the last functionResponse's response as JSON>",
//    or the same functionCall again if the last text part says "again and again" (a model
//    that never stops calling tools), signed "mock-sig-<model>-<round>" like Gemini signs each call;
//  - 400 if `contents` ends with a model turn (the real API rejects it);
//  - no tools: "mock <model>", plus " saw literal" if the messages contain "exclusiveMinimum",
//    plus " (last user turn: <first 32 chars of the last text part>)" if there are several;
//  - a text reply ends with " (preferences: <first 60 chars>)" if the request carries a user_preferences
//    block, and " (source: <first 60 chars>)" for the first <source> in the last text part, as openai();
//  - streamGenerateContent: the same reply as one SSE event.
// openai(r): OpenAI chat completions (Groq, OpenRouter): "mock <model>", plus " (system: <first 40
//  chars of a leading system message>)" if there is one, plus
//  " saw exclusiveMinimum" if the tools contain it (proves those providers get tools unchanged);
//  plus " (preferences: <first 60 chars of the user_preferences block>)" if a later system message has one,
//  plus " (source: <first 60 chars of the first <source> in the last user text>)" (a chat's file context),
//  with an assistant message in the history, " (assistant said: <content>, tool_calls: <n>)".
//  Groq paths: 400 like Groq if any message carries reasoning_content.
//  With tools and a last user text saying "use <tool>" (an offered tool): a tool call "mock-call-1"
//  of it, each required string parameter set to that text (a kagent agent's first turn); with a
//  last tool message answering "mock-call-<n>": "mock <model> digest: <the tool's result>", or, if
//  the last user text also says "again and again", the same tool call again as "mock-call-<n+1>"
//  (an agent that never stops calling tools). If that text says "in parallel" too, each such turn
//  carries two calls ("…-<n>a"/"…-<n>b"), unless the request sets parallel_tool_calls: false.
//  A last user text "spend <n> tokens" reports usage of n tokens (a budget test), else 5; gemini: on
//  its text reply, so a hosted agent's run spends it once, on its last round.
//  A last user text saying "what you heard" appends " (heard: <first 80 chars of that text>)" (what the
//  gateway let through); "stream: true" gets the text as SSE chunks; "leak a card" makes the reply carry a card number (a guardrail test).
// Both: a last user text with 'call in order [["<tool>", {<args>}], …]' (JSON) makes one of those calls per turn, offered or
//  not (a model that ignores its tool list), then the text reply about the last tool result.
// Both: with $hang = 1 (/tmp/hang-<model>), the reply is sent only after 120 s; a request whose
//  text says "pause <n> seconds" (n ≤ 25) gets each reply after n s (a slow step, under the 30 s timeout).
function err(r, code, msg) {
  r.return(code, JSON.stringify({error: {code: code, status: 'INVALID_ARGUMENT', message: msg}}));
}
function body(r) {
  try { return JSON.parse(r.requestText || '{}'); } catch (e) { return null; }
}
// A provider that hangs. The gateway's 30 s backend timeout gives up long before this.
function hang(r, f) {
  var pause = String(r.requestText || '').match(/\bpause (\d+) seconds\b/);
  var ms = r.variables.hang === '1' ? 120000 : pause ? Math.min(parseInt(pause[1], 10), 25) * 1000 : 0;
  if (!ms) return false;
  setTimeout(function () { f(r); }, ms);
  return true;
}
// The next call of a "call in order […]" text after `done` calls, or undefined.
function scripted(said, done) {
  var m = String(said || '').match(/\bcall in order (\[\[[\s\S]*\]\])/);
  if (!m) return undefined;
  try { return JSON.parse(m[1])[done]; } catch (e) { return undefined; }
}
function gemini(r) {
  if (hang(r, reply_gemini)) return;
  reply_gemini(r);
}
function openai(r) {
  if (hang(r, reply_openai)) return;
  reply_openai(r);
}
function reply_gemini(r) {
  var m = r.variables.m, req = body(r), reply;
  if (!req) return err(r, 400, 'mock: body is not JSON');
  var bad = JSON.stringify(req.tools || []).match(/"(exclusiveM(?:in|ax)imum)"/);
  if (bad) {
    return err(r, 400, 'Invalid JSON payload received. Unknown name "' + bad[1] +
      '" at \'tools[0].function_declarations[0].parameters.properties[0].value\': Cannot find field.');
  }
  var decls = [].concat.apply([], (req.tools || []).map(function (t) { return t.functionDeclarations || []; }));
  for (var i = 0; i < decls.length; i++) {
    var ps = decls[i].parameters;
    if (ps && String(ps.type).toLowerCase() === 'object' && Object.keys(ps.properties || {}).length === 0) {
      return err(r, 400, '* GenerateContentRequest.tools[0].function_declarations[' + i +
        '].parameters.properties: should be non-empty for OBJECT type');
    }
  }
  var contents = req.contents || [], last = contents[contents.length - 1] || {};
  if (last.role === 'model') {
    return err(r, 400, 'Please ensure that multiturn requests end with a user role or a function response. (mock: last turn is model)');
  }
  var parts = [].concat.apply([], contents.map(function (c) { return c.parts || []; }));
  var call = parts.filter(function (p) { return p.functionCall; }).pop();
  if (parts.some(function (p) { return p.functionResponse; })) {
    if (!call || !new RegExp('^mock-sig-' + m + '(-[0-9]+)?$').test(String(call.thoughtSignature))) {
      return err(r, 400, 'Function call is missing a thought_signature in functionCall parts. (mock: got ' +
        JSON.stringify(call && call.thoughtSignature) + ')');
    }
    var last_said = parts.filter(function (p) { return p.text; }).pop();
    var made = parts.filter(function (p) { return p.functionCall; }).length;
    var next = scripted(last_said && last_said.text, made);
    if (next) {
      reply = [{functionCall: {name: next[0], args: next[1]}, thoughtSignature: 'mock-sig-' + m + '-' + (made + 1)}];
    } else if (req.tools && last_said && last_said.text.indexOf('again and again') >= 0) {
      var rounds = parts.filter(function (p) { return p.functionCall; }).length;
      reply = [{functionCall: call.functionCall, thoughtSignature: 'mock-sig-' + m + '-' + (rounds + 1)}];
    } else {
      var resp = parts.filter(function (p) { return p.functionResponse; }).pop().functionResponse.response;
      reply = [{text: 'mock ' + m + ' tool result ok: ' + JSON.stringify(resp)}];
    }
  } else if (req.tools && !unoffered(req.tools[0].functionDeclarations || [], parts)) {
    var fds = req.tools[0].functionDeclarations || [];
    var said = parts.filter(function (p) { return p.text; }).pop();
    var words = ((said && said.text) || '').match(/\w+/g) || [];
    var first = scripted(said && said.text, 0);
    var fd = fds.filter(function (f) {
      return words.some(function (w) { return f.name === w || f.name.slice(-w.length - 1) === '_' + w; });
    })[0] || fds[0] || {name: 'none'};
    var params = fds.filter(function (f) { return f.parameters; }).map(function (f) { return f.name; }).join(',');
    reply = [{functionCall: first ? {name: first[0], args: first[1]} : {name: fd.name, args: {n: 2, params: params, query: (said && said.text) || ''}},
      thoughtSignature: 'mock-sig-' + m}];
  } else {
    var text = 'mock ' + m + (JSON.stringify(contents).indexOf('exclusiveMinimum') >= 0 ? ' saw literal' : '');
    var texts = parts.filter(function (p) { return p.text; });
    if (texts.length > 1) text += ' (last user turn: ' + texts[texts.length - 1].text.slice(0, 32) + ')';
    reply = [{text: text}];
  }
  if (reply[0].text !== undefined) reply[0].text += echoes(req, parts);
  // A text reply (an agent's last round) whose last user text says "spend <n> tokens" reports n tokens.
  var said_last = contents.filter(function (c) { return (c.parts || []).some(function (p) { return p.text; }) && c.role === 'user'; }).pop();
  var spend = reply[0].text !== undefined && said_last && said_last.parts.map(function (p) { return p.text || ''; }).join(' ')
    .match(/\bspend (\d+) tokens\b/);
  var n = spend ? parseInt(spend[1], 10) : 5;
  var out = JSON.stringify({candidates: [{content: {role: 'model', parts: reply}, finishReason: 'STOP', index: 0}],
    usageMetadata: {promptTokenCount: n - 2, candidatesTokenCount: 2, totalTokenCount: n}, modelVersion: m});
  if (r.uri.indexOf(':streamGenerateContent') >= 0) {
    r.headersOut['Content-Type'] = 'text/event-stream';
    return r.return(200, 'data: ' + out + '\r\n\r\n');
  }
  r.return(200, out);
}
// True if the last text part says "use <name>" and no declaration has that name.
function unoffered(fds, parts) {
  var said = parts.filter(function (p) { return p.text; }).pop();
  var use = said && said.text.match(/\buse (\w+)/i);
  return !!use && !fds.some(function (f) { return f.name === use[1]; });
}
// The first <source> of the context: Open WebUI's RAG template itself names `<source>` and shows `<source id="1">`
// before the <context> that holds the real ones. A masked digit run in the tag's id leaves a `<PHONE_NUMBER>` in it.
function firstSource(s) {
  var at = s.lastIndexOf('<context>');
  return (at < 0 ? s : s.slice(at)).match(/<source(?:<[A-Z_]+>|[^>])*>([\s\S]*?)<\/source>/);
}
// What a text reply repeats of the request: the user preferences (anywhere: the provider may put a
// later system message in systemInstruction or in contents) and the last text part's first <source>.
function echoes(req, parts) {
  var out = '', pref = JSON.stringify(req).match(/<user_preferences>\\n([\s\S]*?)\\n<\/user_preferences>/);
  if (pref) out += ' (preferences: ' + JSON.parse('"' + pref[1] + '"').slice(0, 60) + ')';
  var said = parts.filter(function (p) { return p.text; }).pop();
  var src = said && firstSource(said.text);
  if (src) out += ' (source: ' + src[1].slice(0, 60) + ')';
  return out;
}
function reply_openai(r) {
  var m = r.variables.m, req = body(r);
  if (!req) return err(r, 400, 'mock: body is not JSON');
  streamed = !!req.stream;
  var msgs = req.messages || [], i;
  if (m.indexOf('groq-') === 0) {
    for (i = 0; i < msgs.length; i++) {
      if (msgs[i] && msgs[i].reasoning_content !== undefined) {
        return err(r, 400, "'messages." + i + "' : for 'role:" + msgs[i].role + "' the following must be satisfied[('messages." +
          i + "' : property 'reasoning_content' is unsupported)]");
      }
    }
  }
  var last = msgs[msgs.length - 1] || {};
  var prev = msgs.filter(function (x) { return x && x.role === 'assistant'; }).pop();
  var asked = msgs.filter(function (x) { return x && x.role === 'user'; }).pop() || {};
  if (last.role === 'tool' && String(last.tool_call_id).indexOf('mock-call-') === 0) {
    var prevCall = ((prev || {}).tool_calls || [])[0];
    var made = parseInt(String(last.tool_call_id).slice(10), 10), next = scripted(text(asked.content), made);
    if (next) return answer(r, m, scriptedCall(next, made + 1), 'tool_calls');
    if (req.tools && prevCall && text(asked.content).indexOf('again and again') >= 0) {
      var n = parseInt(String(last.tool_call_id).slice(10), 10) + 1;
      var calls = [{id: 'mock-call-' + n, type: 'function', function: prevCall.function}];
      if (text(asked.content).indexOf('in parallel') >= 0 && req.parallel_tool_calls !== false) {
        calls = ['a', 'b'].map(function (x) { return {id: 'mock-call-' + n + x, type: 'function', function: prevCall.function}; });
      }
      return answer(r, m, {role: 'assistant', content: null, tool_calls: calls}, 'tool_calls');
    }
    return answer(r, m, {role: 'assistant', content: 'mock ' + m + ' digest: ' + text(last.content)}, 'stop');
  }
  var first = last.role === 'user' && scripted(text(last.content), 0);
  if (first) return answer(r, m, scriptedCall(first, 1), 'tool_calls');
  var use = last.role === 'user' && text(last.content).match(/\buse (\w+)/);
  var fn = use && (req.tools || []).map(function (t) { return t.function || {}; })
    .filter(function (f) { return f.name === use[1]; })[0];
  if (fn) {
    var args = {}, ps = (fn.parameters || {}).properties || {};
    ((fn.parameters || {}).required || []).forEach(function (k) {
      if ((ps[k] || {}).type === 'string') args[k] = text(last.content);
    });
    return answer(r, m, {role: 'assistant', content: null, tool_calls: [{id: 'mock-call-1', type: 'function',
      function: {name: fn.name, arguments: JSON.stringify(args)}}]}, 'tool_calls');
  }
  var saw = JSON.stringify(req.tools || []).indexOf('exclusiveMinimum') >= 0 ? ' saw exclusiveMinimum' : '';
  if (prev) saw += ' (assistant said: ' + (prev.content || '') + ', tool_calls: ' + (prev.tool_calls || []).length + ')';
  if (msgs[0] && msgs[0].role === 'system') saw += ' (system: ' + String(msgs[0].content).slice(0, 40) + ')';
  var pref = msgs.slice(1).map(function (x) { return x && x.role === 'system' && String(x.content).match(/<user_preferences>\n([\s\S]*?)\n<\/user_preferences>/); })
    .filter(Boolean)[0];
  if (pref) saw += ' (preferences: ' + pref[1].slice(0, 60) + ')';
  var src = last.role === 'user' && firstSource(text(last.content));
  if (src) saw += ' (source: ' + src[1].slice(0, 60) + ')';
  if (last.role === 'user' && text(last.content).indexOf('what you heard') >= 0) saw += ' (heard: ' + text(last.content).slice(0, 80) + ')';
  if (last.role === 'user' && text(last.content).indexOf('leak a card') >= 0) saw += ' card 4111 1111 1111 1111';
  var spend = last.role === 'user' && text(last.content).match(/\bspend (\d+) tokens\b/);
  answer(r, m, {role: 'assistant', content: 'mock ' + m + saw}, 'stop', spend ? parseInt(spend[1], 10) : 5);
}
function scriptedCall(call, n) {
  return {role: 'assistant', content: null, tool_calls: [{id: 'mock-call-' + n, type: 'function',
    function: {name: call[0], arguments: JSON.stringify(call[1])}}]};
}
// A message's text: a string, or the text parts of a content array.
function text(c) {
  return typeof c === 'string' ? c : (c || []).map(function (p) { return p.text || ''; }).join('');
}
var streamed = false;
function answer(r, m, message, finish, total) {
  total = total || 5;
  if (streamed && message.content) {  // stream: true: the text in two SSE chunks, then [DONE]
    var c = message.content, h = Math.floor(c.length / 2), ev = function (d, f) {
      return 'data: ' + JSON.stringify({id: 'mock-1', object: 'chat.completion.chunk', created: 1, model: m,
        choices: [{index: 0, delta: d, finish_reason: f}]}) + '\n\n';
    };
    r.headersOut['Content-Type'] = 'text/event-stream';
    return r.return(200, ev({role: 'assistant', content: c.slice(0, h)}, null) + ev({content: c.slice(h)}, null) +
      ev({}, finish) + 'data: [DONE]\n\n');
  }
  r.return(200, JSON.stringify({id: 'mock-1', object: 'chat.completion', created: 1, model: m,
    choices: [{index: 0, message: message, finish_reason: finish}],
    usage: {prompt_tokens: total - 2, completion_tokens: 2, total_tokens: total}}));
}
export default {gemini, openai};
