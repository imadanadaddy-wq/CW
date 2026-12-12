"""do_launches: one visit per computer page, every profile of it pressed there, then checked that it took; the result of each
goes back to the hub (no browser needed)."""
import sys, types; import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.modules.setdefault("playwright", types.ModuleType("playwright"))
import violet_read as v
calls, sent = [], []
v.goto = lambda page, url, tries=4: calls.append(("goto", url))
v.settle = lambda page: None
v.read_computers = lambda page: [{"name": "1", "online": True, "href": "u/1"}, {"name": "2", "online": True, "href": "u/2"}, {"name": "3", "online": False}]
v.open_computer = lambda page, base, comp, idx: calls.append(("open", comp["name"]))
v.push = lambda server, token, body: sent.append(body)
v.LAUNCH_GAP_S = v.LAUNCH_CHECK_S = 0
started = set()
class P:
    def evaluate(self, js, args=None):
        if js == v.JS_FORGET_INDEX:
            return None
        name, press = args[1], args[2]
        if name == "x":
            return "nocard"
        if press:
            calls.append(("click", name))
            if name != "c":                      # c: pressed, but the card still offers Launch (did not take)
                started.add(name)
            return "pressed"
        return "nocard" if name in started else "pressed"
    def screenshot(self, path, full_page): calls.append(("shot",))
items = [{"pc": 1, "profile": "a", "login": "A"}, {"pc": 2, "profile": "b", "login": "B"}, {"pc": 1, "profile": "c", "login": "C"},
         {"pc": 3, "profile": "d", "login": "D"}, {"pc": 2, "profile": "x", "login": "X"}]
n = v.do_launches(P(), "base", items, True, "srv", "tok")
print(n, calls, sent)
assert n == 2
assert calls == [("goto", "base"), ("open", "1"), ("click", "a"), ("click", "c"), ("shot",), ("open", "2"), ("click", "b")]
res = {d["login"]: (d["ok"], d["why"]) for d in sent[0]["launchDone"]}
assert res == {"A": (True, ""), "C": (False, "noeffect"), "D": (False, "offline"), "B": (True, ""), "X": (False, "nocard")}, res
sent.clear()
v.do_launches(P(), "base", [{"pc": 1, "profile": "a", "login": "A"}], False, "srv", "tok")
assert sent[0]["launchDone"] == [{"login": "A", "ok": False, "why": "dry"}]
print("OK")
