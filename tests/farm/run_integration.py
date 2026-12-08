"""Offline end-to-end test: real server.py + real lua/farm_controller.lua + fake Violet runtime (mock_core.lua).
Needs `pip install lupa`. Run: python tests/farm/run_integration.py"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request
from lupa.lua51 import LuaRuntime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PORT, TOKEN = 8797, "test-token-123"
BASE = f"http://127.0.0.1:{PORT}"
tmp = tempfile.mkdtemp()
env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN,
           PROXYCHECK_DATA_DIR=tmp, FARM_MIN_MS="1000")
env.pop("PORT", None)
srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "server.py")], env=env, cwd=ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def request(path, body=None, token=TOKEN):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

def api(path, body=None):
    status, text = request(path, body)
    assert status == 200, (path, status, text)
    return json.loads(text)

def py_post(url, body, authorization):
    path = url.replace(BASE, "")
    headers = {"Content-Type": "application/json", "Authorization": authorization}
    req = urllib.request.Request(BASE + path, data=body.encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

fails = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)

try:
    for _ in range(50):
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=1); break
        except Exception:
            time.sleep(0.1)
    else:
        raise SystemExit("server did not start: " + srv.stderr.read().decode())

    check(request("/api/farm/state", token=None)[0] == 401, "farm API rejects a missing token")
    check(request("/api/farm/state", token="wrong")[0] == 401, "farm API rejects a wrong token")
    api("/api/farm/settings", {"waitHours": 1, "restMinMinutes": 1, "restMaxMinutes": 1, "targetLevel": 15})

    src = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read()
    src = src.replace('"PASTE_PROXYCHECK_TOKEN"', f'"{TOKEN}"').replace("https://hcw.up.railway.app", BASE)
    src = src.replace("HEARTBEAT_MS  = 5000", "HEARTBEAT_MS  = 500")
    lua = LuaRuntime(unpack_returned_tuples=True)
    mock = lua.eval("function(path) package.path = path .. '/?.lua;' .. package.path; return require('mock_core') end")(HERE)
    mock.start(src, py_post, 1)
    W = mock.world

    proxy_set, steps, t0 = False, 0, time.time()
    while not W.terminated and time.time() - t0 < 90:
        mock.step(); steps += 1
        if not proxy_set and steps > 10 and "2" in api("/api/farm/state")["accounts"]:
            api("/api/farm/account", {"id": "2", "action": "set_proxy", "proxyId": 7}); proxy_set = True
        if steps % 20 == 0:
            time.sleep(0.004)

    state = api("/api/farm/state")
    accts = state["accounts"]
    check(W.terminated, f"run finished with core.terminate() in {time.time()-t0:.1f}s ({steps} ticks)")
    check(len(accts) == 3, "3 accounts registered from get_accounts()")
    check(all(a["state"] == "WAIT" for a in accts.values()), "all accounts end as WAIT: " + ", ".join(f"{a['name']}={a['state']}" for a in accts.values()))
    check(all(a["level"] >= 15 for a in accts.values()), "all levels >= 15")
    created = [dict(c) for c in W.created.values()]
    check(len(created) == 3, f"exactly 3 characters created (got {len(created)})")
    jobs = {a["id"]: a["class"] for a in accts.values()}
    check(all(c["class"] == "(panel)" for c in created), f"characters are created without a class: Violet's own panel setting is used ({[c['class'] for c in created]})")
    check(all(j in ("전사", "씨프", "어쌔신", "궁수") for j in jobs.values()), f"every account got one of the four Classic jobs ({sorted(jobs.values())})")
    check(all(a["restDone"] for a in accts.values()), "rest-run finished for every WAIT account")
    check(state["phase"] == "finished", f"phase = {state['phase']}")
    prox = [dict(p) for p in W.proxy_updates.values()]
    check(any(p["id"] == 2 and p["proxy"] == 7 for p in prox), f"proxy 7 applied to account 2 before switching to it ({prox})")
    profs = [(p["acct"], p["profile"]) for p in W.profile_log.values()]
    check(len(profs) >= 3 and all(p[1] == jobs[str(p[0])] for p in profs), f"the settings profile that plays the character is the job's ({profs})")
    check(not [e for e in W.errors.values()], "no script errors logged")
    srv.terminate(); srv.wait(timeout=5)
    state_file = os.path.join(tmp, "farm_state.json")
    check(os.path.isfile(state_file) and len(json.load(open(state_file, encoding="utf-8"))["accounts"]) == 3, "state persisted to PROXYCHECK_DATA_DIR/farm_state.json")
finally:
    if srv.poll() is None:
        srv.terminate()
    shutil.rmtree(tmp, ignore_errors=True)

print("\nRESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
