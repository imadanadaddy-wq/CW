"""The window's self-update: a window started by an update takes the next one too (only the very files it just put in, if they still
differ, are not put in again: no restart loop). Runs without Tk or a browser: python agent/test_update.py"""
import importlib.machinery, importlib.util, os, subprocess, sys, tempfile, types

for name in ("tkinter", "tkinter.font", "tkinter.messagebox"):      # no Tk needed: every name is a dummy class
    m = types.ModuleType(name)
    m.__getattr__ = lambda attr: type(attr, (), {})
    sys.modules[name] = m
sys.modules["tkinter"].font = sys.modules["tkinter.font"]
sys.modules["tkinter"].messagebox = sys.modules["tkinter.messagebox"]
here = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("dash_agent", os.path.join(here, "dash_agent.pyw"))
spec = importlib.util.spec_from_loader("dash_agent", loader)
d = importlib.util.module_from_spec(spec)
loader.exec_module(d)

# tried_of / stuck
assert d.tried_of(["x.pyw", "--updated"]) == {}                    # a window started by the old rule: nothing known
assert d.tried_of(["x.pyw", "--updated", "--tried=dash_agent.pyw:aa,logo.png:bb"]) == {"dash_agent.pyw": "aa", "logo.png": "bb"}
assert not d.stuck({}, {"a": "1"})
assert not d.stuck({"a": "1"}, {})
assert d.stuck({"a": "1"}, {"a": "1", "b": "2"})                  # the file just put in still differs: not again
assert not d.stuck({"a": "1", "c": "3"}, {"a": "1"})               # anything else new from the hub: taken
assert not d.stuck({"a": "9"}, {"a": "1"})                         # the hub has another one since

# the token line: the PC's copy keeps its token, and the hash still matches the hub's (so it is not fetched again)
hub = b'x = 1\nTOKEN = ""                    # hub token\ny = 2\n'
with tempfile.TemporaryDirectory() as tmp:
    d.HERE = tmp
    with open(os.path.join(tmp, "dash_agent.pyw"), "wb") as fh:
        fh.write(b'TOKEN = "old"\n')
    d.install_update({"dash_agent.pyw": hub}, "tok_123")
    got = open(os.path.join(tmp, "dash_agent.pyw"), "rb").read()
    assert b'TOKEN = "tok_123"' in got and got.replace(b'"tok_123"', b'""') == hub, got
    assert open(os.path.join(tmp, "backup", "prev_dash_agent.pyw"), "rb").read() == b'TOKEN = "old"\n'
    assert d.sha_of("dash_agent.pyw", got) == d.sha_of("dash_agent.pyw", hub)


# App.got_update without a window
class Var:
    def __init__(self, v): self.v = v
    def get(self): return self.v
class Root:
    def __init__(self): self.later, self.gone = [], False
    def after(self, ms, fn=None): self.later.append(ms)
    def destroy(self): self.gone = True
class Fake:
    def __init__(self, argv):
        self.tried, self.told = d.tried_of(argv), None
        self.said, self.began, self.status = [], 0, None
        self.last_press, self.proc, self.resume = 0, None, False
        self.token, self.root = Var("tok"), Root()
    def say(self, text, tag=""): self.said.append((tag, text))
    def begin(self): self.began += 1
    def set_status(self, text, col): self.status = text
    def stop(self): pass

put, started = [], []
d.install_update = lambda new, token: put.append(sorted(new))
real_popen, subprocess.Popen = subprocess.Popen, lambda args, cwd=None: started.append(args)
try:
    A = d.App
    sha = lambda name, data: d.sha_of(name, data)

    # 1. started by an update under the old rule (--updated only): the next deployment is still taken (the old window never did)
    f = Fake(["dash_agent.pyw", "--updated"])
    A.got_update(f, {"new": {"violet_read.py": b"v2"}}, False)
    assert put == [["violet_read.py"]] and f.root.gone and started, (put, started)
    args = started[-1]
    assert "--updated" in args and d.tried_of(args) == {"violet_read.py": sha("violet_read.py", b"v2")}, args

    # 2. the new window: the same file still differs (it did not take) -> not again, said once; the next check says nothing
    put.clear(); started.clear()
    f = Fake(args)
    A.got_update(f, {"new": {"violet_read.py": b"v2"}}, True)
    assert put == [] and f.began == 1 and not f.root.gone and len(f.said) == 1 and f.said[0][0] == "warn", f.said
    A.got_update(f, {"new": {"violet_read.py": b"v2"}}, False)
    assert put == [] and len(f.said) == 1

    # 3. ... and once the hub has another one, it is taken (any check, the first one after an update too)
    A.got_update(f, {"new": {"violet_read.py": b"v3"}}, False)
    assert put == [["violet_read.py"]] and f.root.gone and d.tried_of(started[-1]) == {"violet_read.py": sha("violet_read.py", b"v3")}
    put.clear(); started.clear()
    f = Fake(args)
    A.got_update(f, {"new": {"violet_read.py": b"v4", "logo.png": b"L"}}, True)
    assert put == [["logo.png", "violet_read.py"]] and f.began == 0 and f.root.gone

    # 4. up to date at start: straight on (LEAGUE question / resume)
    put.clear(); started.clear()
    f = Fake(["dash_agent.pyw"])
    A.got_update(f, {"new": {}}, True)
    A.got_update(f, {"error": "down"}, True)
    assert f.began == 2 and put == [] and not f.root.gone

    # 5. RACERs being started right now: a little later, not in the middle
    f = Fake(["dash_agent.pyw"]); f.last_press = __import__("time").time()
    A.got_update(f, {"new": {"violet_read.py": b"v5"}}, False)
    assert put == [] and f.root.later == [30_000]
finally:
    subprocess.Popen = real_popen
print("OK")
