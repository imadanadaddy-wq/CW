"""do_launches: one visit per computer page, every profile of it pressed there (no browser needed)."""
import sys, types; import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.modules.setdefault("playwright", types.ModuleType("playwright"))
import violet_read as v
calls = []
v.goto = lambda page, url, tries=4: calls.append(("goto", url))
v.settle = lambda page: None
v.read_computers = lambda page: [{"name": "1", "online": True, "href": "u/1"}, {"name": "2", "online": True, "href": "u/2"}, {"name": "3", "online": False}]
v.open_computer = lambda page, base, comp, idx: calls.append(("open", comp["name"]))
v.LAUNCH_GAP_S = 0
class P:
    def evaluate(self, js, args): calls.append(("click", args[1])); return True
items = [{"pc": 1, "profile": "a"}, {"pc": 2, "profile": "b"}, {"pc": 1, "profile": "c"}, {"pc": 3, "profile": "d"}]
n = v.do_launches(P(), "base", items, True)
print(n, calls)
assert n == 3 and calls == [("goto", "base"), ("open", "1"), ("click", "a"), ("click", "c"), ("open", "2"), ("click", "b")]
