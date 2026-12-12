"""do_launches: every profile of a computer pressed on its page; the result of each goes back to the hub and is repeated until
the hub has it; a one-LEAGUE agent presses on the page it already sits on (no browser needed)."""
import sys, types, time; import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.modules.setdefault("playwright", types.ModuleType("playwright"))
import violet_read as v
calls, sent = [], []
v.goto = lambda page, url, tries=4: calls.append(("goto", url))
v.settle = lambda page: None
v.read_computers = lambda page: [{"name": "1", "online": True, "href": "u/1"}, {"name": "2", "online": True, "href": "u/2"}, {"name": "3", "online": False},
                                 {"name": "07", "online": True, "href": "u/7"}]
def _open(page, base, comp, idx):
    calls.append(("open", comp["name"])); page.url = comp.get("href"); page.fresh = True
v.open_computer = _open
fail = []
def _push(server, token, body):
    if fail:
        raise OSError(fail.pop())
    sent.append(body)
v._send = _push
v.LAUNCH_GAP_S = 0
class P:
    url, fresh = "", False
    stale = set()                                # cards the page shows without Launch until it is opened afresh
    def evaluate(self, js, args=None):
        if js == v.JS_FORGET_INDEX:
            return None
        name = args[1]
        if name == "x" or (name in self.stale and not self.fresh):
            return "nocard"
        calls.append(("click", name))
        return "pressed"
items = [{"pc": 1, "profile": "a", "login": "A"}, {"pc": 2, "profile": "b", "login": "B"}, {"pc": 1, "profile": "c", "login": "C"},
         {"pc": 3, "profile": "d", "login": "D"}, {"pc": 2, "profile": "x", "login": "X"}, {"pc": 7, "profile": "g", "login": "G"}]
n = v.do_launches(P(), "base", items, True, "srv", "tok")
print(n, calls, sent)
assert n == 4
assert calls == [("goto", "base"), ("open", "1"), ("click", "a"), ("click", "c"), ("open", "2"), ("click", "b"), ("open", "07"), ("click", "g")]
res = {d["login"]: (d["ok"], d["why"]) for d in sent[0]["launchDone"]}
assert res == {"A": (True, ""), "C": (True, ""), "D": (False, "offline"), "B": (True, ""), "X": (False, "nocard"), "G": (True, "")}, res
assert sent[0]["re"] == 1
sent.clear()
v.do_launches(P(), "base", [{"pc": 1, "profile": "a", "login": "A"}], False, "srv", "tok")
assert sent[0]["launchDone"] == [{"login": "A", "ok": False, "why": "dry"}]

# a result the hub did not get is sent again, before the next look
sent.clear(); calls.clear(); fail.append("down")
v.do_launches(P(), "base", [{"pc": 1, "profile": "a", "login": "A"}], True, "srv", "tok")
assert sent == [] and len(v._UNSENT) == 1
v.push("srv", "tok", {"ask": True})
assert [("launchDone" in b) for b in sent] == [True, False] and not v._UNSENT, sent

# one-LEAGUE agent on its own page: pressed there at once; a card the stale page does not offer is tried on a fresh page
v.LEAGUE = 7
p = P(); p.url = "u/7"; p.stale = {"h"}
v._HOME.update(url="u/7", online=True, at=time.time())
sent.clear(); calls.clear()
n = v.do_launches(p, "base", [{"pc": 7, "profile": "g", "login": "G"}], True, "srv", "tok")
assert n == 1 and calls == [("click", "g")], calls
calls.clear()
n = v.do_launches(p, "base", [{"pc": 7, "profile": "g", "login": "G"}, {"pc": 7, "profile": "h", "login": "H"}, {"pc": 7, "profile": "x", "login": "X"}], True, "srv", "tok")
assert n == 2 and calls == [("click", "g"), ("goto", "base"), ("open", "07"), ("click", "h")], calls
assert {d["login"]: d["ok"] for d in sent[-1]["launchDone"]} == {"G": True, "H": True, "X": False}
# not on that page any more (or the read is old): the old way
p = P(); p.url = "elsewhere"; calls.clear()
v.do_launches(p, "base", [{"pc": 7, "profile": "g", "login": "G"}], True, "srv", "tok")
assert calls == [("goto", "base"), ("open", "07"), ("click", "g")], calls

# the page goes away in the middle of a batch: the ones already pressed still go back as pressed (not handed out again)
class Dies(P):
    def evaluate(self, js, args=None):
        if js != v.JS_FORGET_INDEX and args[1] == "boom":
            raise RuntimeError("Target page, context or browser has been closed")
        return P.evaluate(self, js, args)
v._HOME.clear(); sent.clear(); calls.clear()
n = v.do_launches(Dies(), "base", [{"pc": 7, "profile": "g", "login": "G"}, {"pc": 7, "profile": "boom", "login": "B"},
                                    {"pc": 7, "profile": "h", "login": "H"}], True, "srv", "tok")
assert n == 1, n
assert {d["login"]: (d["ok"], d["why"]) for d in sent[-1]["launchDone"]} == {"G": (True, ""), "B": (False, "error"), "H": (False, "error")}, sent[-1]
print("OK")
