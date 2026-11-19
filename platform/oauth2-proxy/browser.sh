# shellcheck shell=bash
# shellcheck disable=SC2034,SC2153 # BR_* are read by the sourcing smoke; it sets NODE
# Sourced by smokes that act as a browser on the public entry (#82, #202): a hostNetwork curl pod
# $NODE in $SMOKE_NODE_NS (the caller starts it) calls the LoadBalancer IP with --resolve, so
# requests take the internet's path: ServiceLB, listener, route, oauth2-proxy; its cookie jars stay
# in the pod. HTML forms and TOTP are handled here in python3; cookie values are never printed. In
# e2e it trusts Pebble's intermediate (from the public tls.crt), on the VM the image's trust store.
# Needs the caller's k(), e2e() and scripts/lib/smoke.sh.
#
#   br_init                          after $NODE is Ready: LB, RES, CA
#   br_user create <user> <email> <password> | delete <user>   throwaway user in realm lab-admin
#   br_login <jar> <user> <password> lab-admin password + TOTP enrolment until Open WebUI's page;
#                                    sets BR_STEP (last step reached, "home" = done), BR_SECRET
#                                    (the TOTP seed), BR_CB (oauth2-proxy's callback answer), BR_R
AUTH=auth.lab.xmunoz.dev
CODE=code.lab.xmunoz.dev
LB="" RES=() CA=()
br_init() {
  LB="$(k -n platform get svc public-gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null)"
  RES=(--resolve "$AUTH:443:$LB" --resolve "$CODE:443:$LB")
  if e2e; then
    # Pebble's intermediate, the second certificate of the public chain (never tls.key).
    k -n platform get secret public-gateway-tls -o jsonpath='{.data.tls\.crt}' 2>/dev/null | base64 -d 2>/dev/null |
      awk '/BEGIN CERT/{n++} n==2' | k -n "$SMOKE_NODE_NS" exec -i "$NODE" -- sh -c 'cat > /tmp/ca.pem' 2>/dev/null
    CA=(--cacert /tmp/ca.pem)
  fi
}
# Via kcadm as the bootstrap admin inside the Keycloak pod (as platform/keycloak/install.sh;
# KC_CLI_PASSWORD keeps it off command lines). Prints "created" on success.
br_user() {
  # shellcheck disable=SC2016 # expanded by the pod's bash
  k -n identity exec deploy/keycloak -c keycloak -- bash -c '
    set -eu
    kc=/opt/keycloak/bin/kcadm.sh cfg=/tmp/kcadm-$2.config
    trap '\''rm -f "$cfg"'\'' EXIT
    KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" $kc config credentials --config "$cfg" \
      --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" >/dev/null 2>&1
    id="$($kc get users --config "$cfg" -r lab-admin -q username="$2" -q exact=true --fields id --format csv --noquotes)"
    if [ "$1" = delete ]; then [ -z "$id" ] || $kc delete "users/$id" --config "$cfg" -r lab-admin; exit 0; fi
    [ -z "$id" ] || $kc delete "users/$id" --config "$cfg" -r lab-admin
    $kc create users --config "$cfg" -r lab-admin -s username="$2" -s email="$3" -s emailVerified=true \
      -s firstName=Smoke -s lastName="$2" -s enabled=true -s "requiredActions=[\"CONFIGURE_TOTP\"]" >/dev/null 2>&1
    $kc set-password --config "$cfg" -r lab-admin --username "$2" --new-password "$4" >/dev/null
    echo created' br_user "$1" "$2" "${3:-}" "${4:-}" 2>&1 | tail -1
}

# bc <jar> <curl args>: the browser, with its own cookie jar; prints the response head and body
# (-i), then the HTTP status on the last line. No -L: each hop is checked.
bc() {
  local jar="$1"; shift
  k -n "$SMOKE_NODE_NS" exec "$NODE" -- curl -sS -i -m 30 "${RES[@]}" "${CA[@]}" -b "/tmp/$jar" -c "/tmp/$jar" \
    -w '\n%{http_code}' "$@" 2>&1
}
newjar() { k -n "$SMOKE_NODE_NS" exec "$NODE" -- sh -c ": > /tmp/$1" >/dev/null 2>&1; }
code() { tail -1 <<<"$1"; }
# Parses a bc answer. `hp <python expr>` sees st (status), H (headers), SC (Set-Cookie values),
# B (body), J() (body as JSON), loc, q (loc's query), form(field), cookie_check(regex, max_lifetime_s). `hp fields
# <input>` prints the action of the form holding that input, then its hidden fields as name=value.
PYH='import hashlib, hmac, json, re, struct, sys, time
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
if sys.argv[1] == "totp":
    t = int(time.time()) // 30 + int(sys.argv[3])
    h = hmac.new(sys.argv[2].encode(), struct.pack(">Q", t), hashlib.sha1).digest()
    o = h[-1] & 15
    print("%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)); sys.exit()
lines = sys.stdin.read().rstrip("\n").split("\n")
st = int(lines[-1]) if lines and lines[-1].strip().isdigit() else 0
head, _, B = "\n".join(lines[:-1]).partition("\r\n\r\n")
H, SC = {}, []
for l in head.split("\r\n")[1:]:
    key, _, v = l.partition(":"); key = key.strip().lower(); v = v.strip(); H[key] = v
    if key == "set-cookie": SC.append(v)
loc = H.get("location", "")
q = {key: v[0] for key, v in parse_qs(urlsplit(loc).query).items()}
class Forms(HTMLParser):
    def __init__(s): super().__init__(); s.forms = []; s.cur = None
    def handle_starttag(s, t, a):
        a = dict(a)
        if t == "form": s.cur = {"action": a.get("action") or "", "names": [], "hidden": {}}; s.forms.append(s.cur)
        elif t == "input" and s.cur is not None and a.get("name"):
            s.cur["names"].append(a["name"])
            if a.get("type") == "hidden": s.cur["hidden"][a["name"]] = a.get("value") or ""
    def handle_endtag(s, t):
        if t == "form": s.cur = None
fp = Forms(); fp.feed(B)
def J(): return json.loads(B)
def form(field): return next((f for f in fp.forms if field in f["names"]), None)
def cookie_check(rx, life_max=0):
    cs = [c for c in SC if re.match(rx, c)]
    if not cs: return "no cookie " + rx
    errs = set()
    for c in cs:
        a = {}
        for x in c.split(";")[1:]:
            key, _, v = x.strip().partition("="); a[key.lower()] = v
        if a.get("domain", "").lstrip(".") != "code.lab.xmunoz.dev": errs.add("Domain=" + a.get("domain", "-"))
        for f in ("secure", "httponly"):
            if f not in a: errs.add("no " + f)
        if a.get("samesite", "").lower() != "lax": errs.add("SameSite=" + a.get("samesite", "-"))
        if life_max:
            life = None
            if "max-age" in a: life = int(a["max-age"])
            elif "expires" in a and "date" in H:
                life = int((parsedate_to_datetime(a["expires"]) - parsedate_to_datetime(H["date"])).total_seconds())
            if life is None or not 0 < life <= life_max: errs.add("lifetime=%s" % life)
    return "ok" if not errs else " ".join(sorted(errs))
if sys.argv[1] == "fields":
    f = form(sys.argv[2])
    if f is None: print("<no form with " + sys.argv[2] + ">"); sys.exit()
    print(f["action"])
    for key, v in f["hidden"].items(): print(key + "=" + v)
    sys.exit()
try: r = eval(sys.argv[2])
except Exception as e: r = "<" + type(e).__name__ + ">"
print(r)'
hp() { python3 -c "$PYH" eval "$1"; }
totp() { python3 -c "$PYH" totp "$1" "${2:-0}"; }
# follow <jar> <answer>: follows redirects while they stay on the auth host; prints the last answer.
follow() {
  local out="$2" l
  for _ in 1 2 3 4 5; do
    l="$(hp loc <<<"$out")"
    [[ "$(hp st <<<"$out")" =~ ^30[1237]$ && "$l" == "https://$AUTH/"* ]] || break
    out="$(bc "$1" "$l")"
  done
  printf '%s\n' "$out"
}
# submit <jar> <input name> <page> [name=value ...]: posts the form holding that input, with its
# hidden fields and the given values (url-encoded). Prints the answer, or "<no form ...>".
submit() {
  local jar="$1" field="$2" page="$3" f a=() x; shift 3
  mapfile -t f < <(python3 -c "$PYH" fields "$field" <<<"$page")
  if [[ "${f[0]:-}" != "https://$AUTH/"* ]]; then printf '%s\n0\n' "${f[0]:-<no form with $field>}"; return; fi
  for x in "${f[@]:1}" "$@"; do a+=(--data-urlencode "$x"); done
  bc "$jar" "${a[@]}" "${f[0]}"
}
# What a failed step may print: status, Location without its query, and the page title.
brief() { hp '"%s %s %s" % (st, loc.split("?")[0], (re.findall(r"<title>([^<]*)", B) or ["-"])[0].strip())' <<<"$1"; }

BR_STEP="" BR_SECRET="" BR_CB="" BR_R=""
br_login() {
  local jar="$1" r
  newjar "$jar"
  BR_STEP="start"; r="$(follow "$jar" "$(bc "$jar" "https://$CODE/")")"
  [[ "$(hp 'form("password") is not None' <<<"$r")" == True ]] && {
    BR_STEP="password"; r="$(follow "$jar" "$(submit "$jar" password "$r" "username=$2" "password=$3")")"; }
  [[ "$BR_STEP" == password && "$(hp 'form("totp") is not None and "totpSecret" in form("totp")["hidden"]' <<<"$r")" == True ]] && {
    BR_STEP="totp"
    BR_SECRET="$(python3 -c "$PYH" fields totp <<<"$r" | sed -n 's/^totpSecret=//p')"
    while (($(date +%s) % 30 > 26)); do sleep 1; done # not at the end of a 30 s window
    r="$(submit "$jar" totp "$r" "totp=$(totp "$BR_SECRET")" "userLabel=smoke")"; }
  [[ "$BR_STEP" == totp && "$(hp 'st == 302 and loc.startswith("https://'"$CODE"'/oauth2/callback?")' <<<"$r")" == True ]] && {
    BR_STEP="callback"; r="$(bc "$jar" "$(hp loc <<<"$r")")"; BR_CB="$r"; }
  [[ "$BR_STEP" == callback && "$(hp 'st == 302 and loc in ("/", "https://'"$CODE"'/")' <<<"$r")" == True ]] && {
    BR_STEP="landed"; r="$(bc "$jar" "https://$CODE/")"; }
  [[ "$BR_STEP" == landed && "$(hp 'st == 200 and "<title>Open WebUI" in B' <<<"$r")" == True ]] && BR_STEP="home"
  BR_R="$r"
}
