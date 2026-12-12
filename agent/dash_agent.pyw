# HERV DASH agent window: double-click "HERV DASH.exe" (or this file) on Windows. No console window.
# It starts violet_read.py for you: Firefox opens once for the login, then the agent continues without a window.
# 현황 tab: the hub's view of every ENTRY (who runs now, V1's blocks of the next 24 h), GET /api/fleet/agentview.
# LEAGUE마다 에이전트 하나 (형, 2026-12-12): at start it asks for this PC's LEAGUE number, shows only that LEAGUE and launches only its RACERs.
# The agent talks to the hub only; the hub carries commands out and decides nothing itself.
import json, math, os, queue, re, subprocess, sys, threading, time, urllib.error, urllib.request
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "agent_settings.json")
TOKEN = ""                    # hub token (PROXYCHECK_TOKEN). Empty in the repository: the copy handed to the owner has it filled in.
SERVER = "https://hcw.up.railway.app"

BG, SURF, CARD, LINE = "#0d0b14", "#14111d", "#1b1727", "#2a2538"
TEXT, SUB, MUTE = "#e9e5f2", "#a49db8", "#6d6682"
VIOLET, MAGENTA, GOOD, WARN, BAD, CYAN = "#5b4a99", "#b48ac9", "#7cc8a4", "#dcc27e", "#d98c98", "#86bfca"
LETTER = {0: "#9b8fd0", 1: "#cf9bb8", 2: "#86bfca", "S": "#8d92a5"}
GRAD = ("#241a3d", "#3f2f6b", "#5c3a72")
ALPHA = 0.94                  # window transparency (1 = solid)

F, FS, D = "Malgun Gothic", "Malgun Gothic", "Segoe UI"     # replaced by the bundled fonts when they load (load_fonts)


def load_fonts(root):
    """Pretendard (Korean text) and Rajdhani (numbers, title) from fonts/, private to this process (Windows)."""
    global F, FS, D
    folder = os.path.join(HERE, "fonts")
    if os.name == "nt" and os.path.isdir(folder):
        try:
            import ctypes
            for name in os.listdir(folder):
                if name.lower().endswith((".otf", ".ttf")):
                    ctypes.windll.gdi32.AddFontResourceExW(os.path.join(folder, name), 0x10, 0)    # FR_PRIVATE
        except Exception:
            pass
    have = set(tkfont.families(root))
    if "Pretendard" in have:
        F = "Pretendard"
        FS = "Pretendard SemiBold" if "Pretendard SemiBold" in have else "Pretendard"
    if "Rajdhani" in have:
        D = "Rajdhani"


def dark_titlebar(root):
    """Windows 10/11: dark title bar in the window's own colours instead of the white one."""
    if os.name != "nt":
        return
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi
        for attr in (20, 19):                                   # DWMWA_USE_IMMERSIVE_DARK_MODE (new id, old id)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_int(1)), 4)
        bgr = lambda h: int(h[5:7] + h[3:5] + h[1:3], 16)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(bgr(BG))), 4)      # caption colour (Windows 11)
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_int(bgr("#4c1d95"))), 4)   # border colour (Windows 11)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(ctypes.c_int(bgr(TEXT))), 4)    # caption text colour
    except Exception:
        pass


def mix(a, b, t):
    a, b = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def grad3(t):
    return mix(GRAD[0], GRAD[1], t * 2) if t < 0.5 else mix(GRAD[1], GRAD[2], t * 2 - 1)


# the agent's own output speaks of the site's words: shown here in V1 words
WORDS = (("컴퓨터", "LEAGUE"), ("프로필", "RACER"), ("밴 안내", "고장 안내"), ("밴", "고장"), ("프록시", "COMPONENTS"),
         ("Launch", "출발"), ("대시보드", "허브"), ("계정", "CAR"))


def v1_words(line):
    for a, b in WORDS:
        line = line.replace(a, b)
    return line


def parse_line(line, stats):
    """Pick the numbers for the stats out of the agent's own output. Returns a tag; "skip" = not worth a log line."""
    m = re.match(r"컴퓨터 (\S+): 온라인\s+프로필 (\d+)개(?:/(\d+))?\s+밴 (\d+)개", line)
    if m:
        if not m.group(3) or m.group(2) == m.group(3) or int(m.group(2)) > stats.get("profiles", 0):
            stats["profiles"], stats["of"], stats["bans"] = int(m.group(2)), m.group(3) or m.group(2), int(m.group(4))
        stats["pcs"] = stats.get("pcs", set()) | {m.group(1)}
        return "skip"
    if "읽기 완료" in line:
        stats["last"] = time.strftime("%H:%M:%S")
        return "skip"
    if "Launch 눌렀음" in line:
        stats["launches"] = stats.get("launches", 0) + 1
        return "acc"
    if "Launch 못 누름" in line or "Launch 눌렀는데" in line:
        return "bad"
    if "[드라이런] Launch" in line:
        return "warn"
    if "프록시 바꿈:" in line:
        stats["proxies"] = stats.get("proxies", 0) + 1
        return "acc"
    if any(w in line for w in ("실패", "오류", "Traceback", "Error")):
        return "bad"
    if "로그인" in line:
        return "warn"
    return "skip"


def hub_call(server, token, path, body=None, timeout=15):
    """GET (body None) or POST JSON to the hub with the hub token. Returns the parsed answer or raises with a short reason."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(server.rstrip("/") + path, data=data, method="GET" if body is None else "POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError("토큰이 맞지 않아요" if e.code == 401 else "허브를 업데이트해야 해요" if e.code == 404 else f"허브 응답 {e.code}")
    except urllib.error.URLError:
        raise RuntimeError("허브에 닿지 않아요")




# ---------- self-update (형 2026-12-13): the hub hands out the agent files of its own deployment; the window fetches what differs,
# checks it (hash, and that the Python files compile), keeps the old files in backup/, and starts itself again.
UPDATE_FILES = ("dash_agent.pyw", "violet_read.py", "logo.png", "herv.ico")
TOKEN_LINE = re.compile(rb'(?m)^TOKEN = "[^"\r\n]*"')


def plain(name, data):
    """The file as the hub has it: this PC's copy of dash_agent.pyw may carry the token in its TOKEN line."""
    return TOKEN_LINE.sub(b'TOKEN = ""', data, count=1) if name == "dash_agent.pyw" else data


def sha_of(name, data):
    import hashlib
    return hashlib.sha256(plain(name, data)).hexdigest()


def fetch_update(server, token):
    """{name: bytes} of the files that differ from the hub's, each one checked. Empty = up to date. Raises when anything is off
    (then nothing is changed)."""
    info = hub_call(server, token, "/api/fleet/agentfiles", timeout=10)
    new = {}
    for f in info.get("files") or []:
        name = f.get("name")
        if name not in UPDATE_FILES:
            continue
        try:
            with open(os.path.join(HERE, name), "rb") as fh:
                have = sha_of(name, fh.read())
        except OSError:
            have = ""
        if have == f.get("sha"):
            continue
        req = urllib.request.Request(server.rstrip("/") + "/api/fleet/agentfile?name=" + name, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
        if sha_of(name, data) != f.get("sha"):
            raise RuntimeError("받은 파일이 달라요")
        if name.endswith((".py", ".pyw")):
            compile(data, name, "exec")
        new[name] = data
    return new


def install_update(new, token):
    """Old files go to backup/prev_<name>; the new ones are written whole (temp file, then swapped in)."""
    os.makedirs(os.path.join(HERE, "backup"), exist_ok=True)
    for name, data in new.items():
        path = os.path.join(HERE, name)
        if name == "dash_agent.pyw" and token and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
            data = TOKEN_LINE.sub(lambda m: b'TOKEN = "' + token.encode() + b'"', data, count=1)
        try:
            with open(path, "rb") as fh, open(os.path.join(HERE, "backup", "prev_" + name), "wb") as bk:
                bk.write(fh.read())
        except OSError:
            pass
        with open(path + ".new", "wb") as fh:
            fh.write(data)
        os.replace(path + ".new", path)


def tried_of(argv):
    """The files (name -> sha) the window that started this one had just put in (--tried=name:sha,...), else nothing."""
    for a in argv:
        if a.startswith("--tried="):
            return dict(x.split(":", 1) for x in a[len("--tried="):].split(",") if ":" in x)
    return {}


def stuck(want, tried):
    """True when every file that still differs is one that was just put in, as it is now: putting it in again would only start the
    window again and again. Anything new from the hub (another deployment) is taken at once, on any check (the old rule skipped
    every update after the first one: a window started by an update never took the next)."""
    return bool(want) and all(tried.get(n) == sha for n, sha in want.items())


# exit 0 = the browser tool and its Firefox are there, 2 = no browser tool, 3 = the tool without its Firefox
HAVE_FIREFOX = """import os, sys
try:
    from playwright.sync_api import sync_playwright
except Exception:
    sys.exit(2)
try:
    with sync_playwright() as p:
        sys.exit(0 if os.path.exists(p.firefox.executable_path) else 3)
except Exception:
    sys.exit(3)
"""


def hm(ms):
    return time.strftime("%H:%M", time.localtime(ms / 1000))


def level_text(m):
    """'레벨 12'. V1 shows no 기량 names any more, only the level (형 2026-12-12)."""
    if not m or m.get("level") is None:
        return "레벨 -"
    return f"레벨 {m['level']}"


def letter(i):
    return "S" if i == "S" or i is None else "ABC"[i]


def rrect(c, x1, y1, x2, y2, r, **kw):
    r = max(1, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


class Btn(tk.Canvas):
    """Rounded button. grad=True: the HERV gradient; otherwise a flat colour."""

    def __init__(self, parent, text, command, w=None, h=34, grad=False, color=CARD, fg=TEXT, size=10, base=BG):
        self.font = (FS, size)
        self.w = w or tkfont.Font(family=FS, size=size).measure(text) + 30
        super().__init__(parent, width=self.w, height=h, bg=base, highlightthickness=0, bd=0, cursor="hand2")
        self.h, self.text, self.command, self.grad, self.color, self.fg = h, text, command, grad, color, fg
        self.enabled, self.hover = True, False
        self.bind("<Enter>", lambda e: self._hov(True))
        self.bind("<Leave>", lambda e: self._hov(False))
        self.bind("<Button-1>", lambda e: self.enabled and self.command())
        self.draw()

    def _hov(self, on):
        self.hover = on
        self.draw()

    def set(self, text=None, grad=None, color=None, enabled=None):
        if text is not None:
            self.text = text
        if grad is not None:
            self.grad = grad
        if color is not None:
            self.color = color
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        self.draw()

    def draw(self):
        self.delete("all")
        w, h, r = self.w, self.h, self.h / 2
        lift = 0.18 if self.hover and self.enabled else 0
        if self.enabled and self.grad:
            for x in range(w):                                  # vertical lines inside the rounded shape
                dx = r - x if x < r else x - (w - r) if x > w - r else 0
                dy = math.sqrt(max(0.0, r * r - dx * dx)) if dx > 0 else r
                self.create_line(x, r - dy + 1, x, r + dy, fill=mix(grad3(x / w), "#ffffff", lift))
        else:
            rrect(self, 1, 1, w - 1, h - 1, r, fill=mix(self.color, "#ffffff", lift * 0.5) if self.enabled else SURF, outline=LINE if not self.enabled else "")
        self.create_text(w / 2, h / 2, text=self.text, fill=self.fg if self.enabled else MUTE, font=self.font)


class Chips(tk.Frame):
    """A row of small toggle chips (LEAGUE / minutes / tabs)."""

    def __init__(self, parent, items, on_pick, base=BG, size=9, pad=(10, 4), active=VIOLET):
        super().__init__(parent, bg=base)
        self.on_pick, self.lbl, self.base, self.active = on_pick, {}, base, active
        self.size, self.pad = size, pad
        self.set_items(items)

    def set_items(self, items, sel=None):
        for w in self.winfo_children():
            w.destroy()
        self.lbl = {}
        for key, text in items:
            lb = tk.Label(self, text=text, bg=CARD, fg=SUB, font=(FS, self.size), padx=self.pad[0], pady=self.pad[1], cursor="hand2")
            lb.pack(side="left", padx=(0, 4))
            lb.bind("<Button-1>", lambda e, k=key: self.on_pick(k))
            self.lbl[key] = lb
        if sel is not None:
            self.mark(sel)

    def mark(self, key):
        for k, lb in self.lbl.items():
            lb.configure(bg=self.active if k == key else CARD, fg=TEXT if k == key else SUB)


class App:
    def __init__(self, root):
        self.root, self.proc, self.q, self.stats = root, None, queue.Queue(), {}
        self.view, self.page, self.updated = None, "now", None
        self.row_keys, self.log_lines = [], 0
        load_fonts(root)
        root.withdraw()
        root.title("HERV DASH")
        root.configure(bg=BG)
        root.geometry("640x640")
        root.minsize(600, 560)
        try:
            root.attributes("-alpha", ALPHA)
        except Exception:
            pass
        try:
            root.iconbitmap(default=os.path.join(HERE, "herv.ico"))
        except Exception:
            pass
        cfg = {"server": SERVER, "token": TOKEN, "launch": True, "proxy": True, "hide": False, "loop": 20, "minutes": 30}
        try:
            with open(SETTINGS, encoding="utf-8") as fh:
                cfg.update({k: v for k, v in json.load(fh).items() if v not in ("", None)})
        except Exception:
            pass
        self.cfg = cfg

        self.build_header()
        self.build_controls()
        self.build_settings()
        self.build_tabs()
        root.protocol("WM_DELETE_WINDOW", self.close)
        dark_titlebar(root)
        root.deiconify()
        root.after(150, self.pump)
        root.after(400, self.refresh)
        self.resume = "--resume" in sys.argv          # started again by its own update: no LEAGUE question, straight on
        self.last_press = 0
        self.tried, self.told = tried_of(sys.argv), None   # what the update that started this window put in
        root.after(250, lambda: self.update_check(first=True))
        root.after(600_000, self.update_check)

    # ---------- header: gradient band, logo, title, status
    def build_header(self):
        self.head = tk.Canvas(self.root, height=64, bg=BG, highlightthickness=0, bd=0)
        self.head.pack(fill="x")
        try:
            self.logo = tk.PhotoImage(file=os.path.join(HERE, "logo.png"))
        except Exception:
            self.logo = None
        self.status = ("멈춤", MUTE)
        self.head.bind("<Configure>", lambda e: self.draw_header())
        self.head.tag_bind("gear", "<Button-1>", lambda e: self.toggle_settings())
        self.head.tag_bind("logo", "<Button-1>", lambda e: self.copy_token())

    def draw_header(self):
        c, w, h = self.head, max(self.head.winfo_width(), 300), 64
        c.delete("all")
        step = 3
        for x in range(0, w, step):
            c.create_rectangle(x, 0, x + step, h, fill=grad3(x / w), outline="")
        for x in range(-h, w, 18):                                   # racing stripes
            c.create_line(x, h, x + h, 0, fill=mix(grad3(max(0, min(1, (x + h / 2) / w))), "#ffffff", 0.035), width=6)
        c.create_rectangle(0, h - 1, w, h, fill=LINE, outline="")
        x = 16
        if self.logo:
            c.create_image(x, h / 2, image=self.logo, anchor="w", tags="logo")
            x += self.logo.width() + 10
        c.create_text(x, h / 2 - 7, text="HERV DASH", anchor="w", fill=TEXT, font=(D, 20, "bold"))
        c.create_text(x + 1, h / 2 + 14, text="A G E N T", anchor="w", fill=SUB, font=(D, 9, "bold"))
        lg = self.lg_no()
        c.create_text(x + 150, h / 2, text=f"LEAGUE {lg}" if lg else "LEAGUE ?", anchor="w", fill=TEXT if lg else WARN,
                      font=(D, 16, "bold"), tags="league")
        c.tag_bind("league", "<Button-1>", lambda e: self.ask_league())
        c.tag_bind("league", "<Enter>", lambda e: c.configure(cursor="hand2"))
        c.tag_bind("league", "<Leave>", lambda e: c.configure(cursor=""))
        text, color = self.status
        tw = tkfont.Font(family=FS, size=9).measure(text)
        x2 = w - 46
        rrect(c, x2 - tw - 40, h / 2 - 13, x2, h / 2 + 13, 13, fill=BG, outline="")
        c.create_oval(x2 - tw - 28, h / 2 - 4, x2 - tw - 20, h / 2 + 4, fill=color, outline="")
        c.create_text(x2 - 12, h / 2, text=text, anchor="e", fill=TEXT, font=(FS, 9))
        c.create_text(w - 22, h / 2, text="⚙", fill=SUB, font=(F, 15), tags="gear")
        c.tag_bind("gear", "<Enter>", lambda e: c.configure(cursor="hand2"))
        c.tag_bind("gear", "<Leave>", lambda e: c.configure(cursor=""))

    def set_status(self, text, color):
        self.status = (text, color)
        self.draw_header()

    # ---------- start button + stats
    def build_controls(self):
        bar = tk.Frame(self.root, bg=BG); bar.pack(fill="x", padx=16, pady=(14, 6))
        self.btn = Btn(bar, "▶  시작", self.toggle, w=112, h=40, grad=True, fg=TEXT, size=11)
        self.btn.pack(side="left")
        stats = tk.Frame(bar, bg=BG); stats.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.tile = {}
        for i, (key, label, color) in enumerate((("last", "읽기", SUB), ("profiles", "RACER", LETTER[0]),
                                                  ("bans", "고장", TEXT), ("launches", "출발", GOOD), ("proxies", "교체", CYAN))):
            f = tk.Frame(stats, bg=BG); f.grid(row=0, column=i, sticky="w"); stats.columnconfigure(i, weight=1)
            self.tile[key] = tk.Label(f, text="-", bg=BG, fg=color, font=(D, 17, "bold")); self.tile[key].pack(anchor="w")
            tk.Label(f, text=label, bg=BG, fg=MUTE, font=(F, 8)).pack(anchor="w")

    # ---------- settings (hidden once a token is there)
    def build_settings(self):
        self.sets = tk.Frame(self.root, bg=SURF, highlightbackground=LINE, highlightthickness=1)
        g = tk.Frame(self.sets, bg=SURF); g.pack(fill="x", padx=14, pady=(10, 4))
        self.server = self.field(g, "허브", self.cfg["server"], 0)
        self.token = self.field(g, "토큰", self.cfg["token"], 1, show="•")
        g.columnconfigure(1, weight=1)
        opts = tk.Frame(self.sets, bg=SURF); opts.pack(fill="x", padx=14, pady=(2, 10))
        self.v_launch, self.v_hide = tk.BooleanVar(value=self.cfg["launch"]), tk.BooleanVar(value=self.cfg["hide"])
        self.v_proxy = tk.BooleanVar(value=self.cfg.get("proxy", True))
        for var, text in ((self.v_launch, "스케줄대로 출발"), (self.v_proxy, "COMPONENTS 교체"), (self.v_hide, "로그인 뒤 창 숨기기")):
            tk.Checkbutton(opts, text=text, variable=var, bg=SURF, fg=TEXT, selectcolor=BG, activebackground=SURF, activeforeground=TEXT,
                           font=(F, 9), bd=0, highlightthickness=0, cursor="hand2").pack(side="left", padx=(0, 16))
        self.sets_on = False
        if not self.cfg["token"]:
            self.toggle_settings()

    def toggle_settings(self):
        self.sets_on = not self.sets_on
        if self.sets_on:
            self.sets.pack(fill="x", padx=16, pady=(4, 6), after=self.btn.master)
        else:
            self.sets.pack_forget()

    def field(self, parent, label, value, row, show=None):
        tk.Label(parent, text=label, bg=SURF, fg=SUB, font=(F, 9), width=4, anchor="w").grid(row=row, column=0, pady=3)
        e = tk.Entry(parent, bg=BG, fg=TEXT, insertbackground=TEXT, bd=0, font=("Consolas", 10), show=show or "",
                     highlightbackground=LINE, highlightcolor=VIOLET, highlightthickness=1)
        e.insert(0, value); e.grid(row=row, column=1, sticky="ew", pady=3, ipady=5)
        return e

    # ---------- tabs
    def build_tabs(self):
        top = tk.Frame(self.root, bg=BG); top.pack(fill="x", padx=16, pady=(10, 8))
        self.tabs = Chips(top, (("now", "현황"), ("log", "기록")), self.show, size=10, pad=(14, 5))
        self.tabs.pack(side="left")
        self.upd = tk.Label(top, text="", bg=BG, fg=MUTE, font=(F, 8), cursor="hand2"); self.upd.pack(side="right")
        self.upd.bind("<Button-1>", lambda e: self.refresh(quiet=True, manual=True))
        self.body = tk.Frame(self.root, bg=BG); self.body.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self.pages = {"now": self.build_now(self.body), "log": self.build_log(self.body)}
        self.show("now")

    def show(self, key):
        self.page = key
        self.tabs.mark(key)
        for p in self.pages.values():
            p.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        if key == "now":
            self.draw_rows()

    # ---------- 현황
    def build_now(self, parent):
        page = tk.Frame(parent, bg=BG)
        self.summary = tk.Frame(page, bg=BG); self.summary.pack(fill="x", pady=(0, 8))
        box = tk.Frame(page, bg=SURF, highlightbackground=LINE, highlightthickness=1); box.pack(fill="both", expand=True)
        self.rows = tk.Canvas(box, bg=SURF, highlightthickness=0, bd=0)
        sb = tk.Scrollbar(box, command=self.rows.yview, width=8, bd=0, bg=SURF, troughcolor=SURF, activebackground=LINE)
        self.rows.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); self.rows.pack(fill="both", expand=True)
        self.rows.bind("<Configure>", lambda e: self.draw_rows())
        self.rows.bind("<MouseWheel>", lambda e: self.rows.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.rows.bind("<Button-4>", lambda e: self.rows.yview_scroll(-1, "units"))
        self.rows.bind("<Button-5>", lambda e: self.rows.yview_scroll(1, "units"))
        return page

    def chip(self, parent, text, color, dot=True):
        f = tk.Frame(parent, bg=CARD); f.pack(side="left", padx=(0, 6))
        if dot:
            tk.Label(f, text="●", bg=CARD, fg=color, font=(F, 8)).pack(side="left", padx=(9, 0))
        tk.Label(f, text=text, bg=CARD, fg=TEXT if dot else color, font=(FS, 9), pady=4).pack(side="left", padx=(4 if dot else 10, 10))

    def draw_summary(self):
        for w in self.summary.winfo_children():
            w.destroy()
        v = self.view
        if not v:
            return
        if v.get("error"):
            return self.chip(self.summary, v["error"], BAD)
        sync = v.get("sync") or {}
        fresh = sync.get("lastAt") and time.time() - sync["lastAt"] < 120
        if sync.get("on") and fresh and not sync.get("error"):
            self.chip(self.summary, "V1 스케줄 연결", GOOD)
        elif sync.get("on"):
            self.chip(self.summary, "V1 못 받는 중", BAD)
        else:
            self.chip(self.summary, "V1 연결 꺼짐", WARN)
        seats = v.get("seats") or []
        running = sum(1 for s in seats for m in s["members"] if m and m.get("online"))
        self.chip(self.summary, f"ENTRY {len(seats)}", LETTER[0], dot=False)
        self.chip(self.summary, f"달리는 RACER {running}", GOOD, dot=False)

    def lg_no(self):
        """This agent's LEAGUE number (int), or None until it was entered."""
        v = str(self.cfg.get("league") or "").strip()
        return int(v) if v.isdigit() and 1 <= int(v) <= 999 else None

    def shown_seats(self):
        seats = (self.view or {}).get("seats") or []
        return [s for s in seats if s["pc"] == self.lg_no()]

    def ask_league(self):
        """At every start (and on a click on "LEAGUE n" in the header): this PC's LEAGUE number. OK starts the agent."""
        if self.proc and self.proc.poll() is None:
            return self.set_status("멈춘 뒤에 LEAGUE를 바꿀 수 있어요", WARN)
        if getattr(self, "lg_win", None) and self.lg_win.winfo_exists():
            return self.lg_win.lift()
        w = self.lg_win = tk.Toplevel(self.root, bg=SURF)
        w.title("LEAGUE"); w.resizable(False, False); w.transient(self.root)
        tk.Label(w, text="이 PC의 LEAGUE 번호", bg=SURF, fg=TEXT, font=(FS, 12)).pack(padx=28, pady=(20, 8))
        e = tk.Entry(w, bg=BG, fg=TEXT, insertbackground=TEXT, bd=0, font=(D, 20, "bold"), width=6, justify="center",
                     highlightbackground=LINE, highlightcolor=VIOLET, highlightthickness=1)
        e.insert(0, str(self.lg_no() or "")); e.pack(padx=28, ipady=6); e.focus_set(); e.select_range(0, "end")
        msg = tk.Label(w, text="그 LEAGUE의 RACER만 보이고 켜요", bg=SURF, fg=SUB, font=(F, 9)); msg.pack(pady=(8, 4))

        def ok(_=None):
            v = e.get().strip()
            if not (v.isdigit() and 1 <= int(v) <= 999):
                return msg.configure(text="1~999 숫자로 넣어 주세요", fg=BAD)
            self.cfg["league"] = str(int(v)); self.save_cfg()
            w.destroy()
            self.draw_header(); self.draw_summary(); self.draw_rows()
            if not (self.proc and self.proc.poll() is None) and self.cfg.get("token"):
                self.toggle()
        Btn(w, "시작", ok, w=120, h=36, grad=True, fg=TEXT, size=11, base=SURF).pack(pady=(6, 20))
        e.bind("<Return>", ok)
        w.update_idletasks()
        w.geometry(f"+{self.root.winfo_rootx() + 200}+{self.root.winfo_rooty() + 160}")
        w.grab_set()

    def draw_rows(self):
        c = self.rows
        c.delete("all")
        w = max(c.winfo_width(), 400)
        seats = self.shown_seats()
        self.row_keys = []
        if not self.view or not seats:
            msg = ("LEAGUE 번호를 넣어 주세요 (위 LEAGUE ? 누르기)" if not self.lg_no() else "불러오는 중..." if not self.view
                   else (self.view.get("error") or f"LEAGUE {self.lg_no()}에 ENTRY가 없어요"))
            c.create_text(w / 2, 60, text=msg, fill=MUTE, font=(F, 10))
            c.configure(scrollregion=(0, 0, w, 120))
            return
        now = self.view["now"]
        lo, span = now - 3_600_000, 25 * 3_600_000
        H, tx1, tx2 = 54, 196, w - 74
        tl = lambda t: tx1 + (tx2 - tx1) * (min(max(t, lo), lo + span) - lo) / span
        c.create_text(14, 14, text="ENTRY", anchor="w", fill=MUTE, font=(FS, 8))          # time ruler
        for k in range(0, 25, 6):
            t = now + k * 3_600_000
            c.create_text(tl(t), 14, text="지금" if k == 0 else hm(t), fill=SUB if k == 0 else MUTE, font=(F, 8))
        c.create_text(w - 14, 14, text="다음", anchor="e", fill=MUTE, font=(FS, 8))
        y = 28
        f10 = tkfont.Font(family=FS, size=10)
        for s in seats:
            self.row_keys.append((y, y + H, s["key"]))
            turn = "S" if s.get("spare") else s.get("turn")
            col = LETTER.get(turn, MUTE) if turn is not None else MUTE
            c.create_rectangle(10, y + 12, 13, y + H - 12, fill=col, outline="")
            name = s.get("entry") or f"ENTRY {s['n']}"
            name = name if len(name) <= 14 else name[:13] + "…"
            c.create_text(22, y + 18, text=name, anchor="w", fill=TEXT, font=(FS, 10))
            xl = 22 + f10.measure(name) + 7
            c.create_text(xl, y + 19, text=f"L{s['pc']}", anchor="w", fill=MUTE, font=(D, 9, "bold"))
            if s.get("spareCar"):                                     # the ENTRY has its own SPARE CAR
                c.create_text(xl + 20, y + 19, text="+S", anchor="w", fill=LETTER["S"], font=(D, 9, "bold"))
            if turn is None:
                sub, scol = (s["why"], WARN) if s.get("why") else ("쉬는 중", MUTE)     # e.g. the hub has no V1 schedule
            else:
                m = s.get("spareCar") if turn == "S" else s["members"][turn] if isinstance(turn, int) and turn < len(s["members"]) else None
                on = bool(m and m.get("online"))
                lv = f" · {level_text(m)}" if m and m.get("level") is not None else ""
                sub, scol = ((f"{letter(turn)} {m['where']}", WARN) if on and m.get("where") else (f"{letter(turn)} 달리는 중{lv}", col) if on
                             else (f"{letter(turn)} {s.get('why') or '출발 대기'}", WARN))
            c.create_text(22, y + 37, text=sub, anchor="w", fill=scol, font=(F, 9))
            rrect(c, tx1, y + 21, tx2, y + 33, 6, fill=BG, outline="")             # V1 blocks of the next 24 h
            for b in s.get("plan") or []:
                if b["end"] <= lo or b["start"] >= lo + span:
                    continue
                bc = LETTER["S"] if b.get("spare") else LETTER.get(b.get("idx"), MUTE)
                x1, x2 = tl(b["start"]) + 1, tl(b["end"]) - 1
                if x2 - x1 >= 2:
                    rrect(c, x1, y + 22, x2, y + 32, 5, fill=bc if b["end"] > now else mix(bc, SURF, 0.6), outline="")
                    if x2 - x1 > 16:
                        c.create_text((x1 + x2) / 2, y + 27, text="S" if b.get("spare") else letter(b.get("idx")), fill=BG, font=(D, 8, "bold"))
            xn = tl(now)
            c.create_line(xn, y + 17, xn, y + 37, fill=TEXT, width=2)
            nx = s.get("next")
            if nx:
                nl = letter(nx["idx"]) if nx.get("idx") is not None else "S"
                c.create_text(w - 14, y + 19, text=nl, anchor="e", fill=LETTER.get(nx.get("idx"), LETTER["S"]), font=(D, 13, "bold"))
                c.create_text(w - 14, y + 37, text=hm(nx["start"]), anchor="e", fill=SUB, font=(D, 11, "bold"))
            c.create_line(14, y + H, w - 14, y + H, fill=LINE)
            y += H
        c.configure(scrollregion=(0, 0, w, y + 8))

    # ---------- 기록
    def build_log(self, parent):
        page = tk.Frame(parent, bg=SURF, highlightbackground=LINE, highlightthickness=1)
        self.log = tk.Text(page, bg=SURF, fg=SUB, bd=0, font=(F, 9), wrap="word", state="disabled", padx=12, pady=10,
                           highlightthickness=0, spacing1=3)
        sb = tk.Scrollbar(page, command=self.log.yview, width=8, bd=0, bg=SURF, troughcolor=SURF); self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); self.log.pack(fill="both", expand=True)
        for tag, color in (("good", GOOD), ("acc", LETTER[0]), ("warn", WARN), ("bad", BAD), ("txt", TEXT), ("time", MUTE)):
            self.log.tag_configure(tag, foreground=color)
        return page

    def say(self, text, tag="txt"):
        text = re.sub(r"^\d\d:\d\d:\d\d\s*", "", text.strip())
        if not text:
            return
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M  "), "time")
        self.log.insert("end", text + "\n", tag)
        self.log_lines += 1
        if self.log_lines > 400:
            self.log.delete("1.0", "2.0"); self.log_lines -= 1
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------- hub data
    def refresh(self, quiet=False, manual=False):
        c = self.creds(ask=manual)
        if c:
            if manual:
                self.upd.configure(text="작업중...")
            self.background("view", lambda: hub_call(*c, "/api/fleet/agentview", timeout=20))
        if not quiet:
            self.root.after(20_000, self.refresh)

    def got_view(self, res):
        if res.get("error") and self.view and not self.view.get("error"):
            self.upd.configure(text="⟳  " + res["error"], fg=BAD)
            return
        self.view = res
        self.updated = time.time()
        self.upd.configure(text=time.strftime("⟳  %H:%M:%S"), fg=MUTE)
        self.draw_summary()
        self.draw_rows()

    # ---------- self-update
    def update_check(self, first=False):
        c = self.creds(ask=False)
        if first and not c:
            return self.begin()
        if c:
            self.background("upd1" if first else "upd", lambda: {"new": fetch_update(*c)})
        if not first:
            self.root.after(600_000, self.update_check)

    def begin(self):
        """After the start's update check: the LEAGUE question, or straight on after an update."""
        if self.resume and self.lg_no() and self.cfg.get("token"):
            return self.toggle()
        self.ask_league()

    def got_update(self, res, first):
        new = res.get("new") or {}
        want = {n: sha_of(n, d) for n, d in new.items()}
        if stuck(want, self.tried):                  # just put in and still different: never a restart loop
            if want != self.told:
                self.say("업데이트가 맞지 않아요. 지금 파일로 계속해요.", "warn")
                self.told = want
            new = {}
        if not new:                                   # up to date, or the hub could not be asked: carry on as we are
            return self.begin() if first else None
        if not first and time.time() - self.last_press < 60:
            return self.root.after(30_000, lambda: self.got_update(res, False))    # RACERs are being started: a little later
        running = bool(self.proc and self.proc.poll() is None)
        try:
            install_update(new, self.token.get().strip())
        except Exception as exc:
            self.say("업데이트 실패: " + str(exc), "bad")
            return self.begin() if first else None
        self.set_status("업데이트 중", WARN)
        self.stop()
        args = ([sys.executable, os.path.join(HERE, "dash_agent.pyw"), "--updated", "--tried=" + ",".join(f"{n}:{h}" for n, h in sorted(want.items()))]
                + (["--resume"] if running or self.resume else []))
        try:
            subprocess.Popen(args, cwd=HERE)
        except Exception as exc:
            self.say("다시 시작 실패: " + str(exc), "bad")
            return self.begin() if first else None
        self.dead = True
        self.root.destroy()

    # ---------- small helpers
    def copy_token(self):
        tok = self.token.get().strip()
        if tok:
            self.root.clipboard_clear(); self.root.clipboard_append(tok)
            self.upd.configure(text="토큰 복사됨", fg=GOOD)

    def creds(self, ask=True):
        server, token = self.server.get().strip(), self.token.get().strip()
        if not server or not token:
            if ask:
                if not self.sets_on:
                    self.toggle_settings()
                messagebox.showwarning("HERV DASH", "허브 주소와 토큰을 넣어 주세요.")
            return None
        return server, token

    def save_cfg(self):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as fh:        # holds the token: agent_settings.json is in .gitignore, keep it on this PC
                json.dump(self.cfg, fh, ensure_ascii=False)
        except Exception:
            pass

    def background(self, kind, fn):
        def go():
            try:
                self.q.put((kind, fn()))
            except Exception as exc:
                self.q.put((kind, {"error": str(exc)}))
        threading.Thread(target=go, daemon=True).start()

    # ---------- the agent process
    def python(self):
        exe = sys.executable
        if exe.lower().endswith("pythonw.exe"):
            exe = exe[:-len("pythonw.exe")] + "python.exe"
        return exe

    def toggle(self):
        if self.proc and self.proc.poll() is None:
            return self.stop()
        c = self.creds()
        if not c:
            return
        server, token = c
        if not self.lg_no():
            return self.ask_league()
        self.cfg.update(server=server, token=token, launch=self.v_launch.get(), proxy=self.v_proxy.get(), hide=self.v_hide.get())
        self.save_cfg()
        if self.sets_on:
            self.toggle_settings()
        self.stats = {}
        self.btn.set(text="■  중지", grad=False, color="#3b2a63")
        self.set_status("시작하는 중", WARN)
        threading.Thread(target=self.run, args=(server, token), daemon=True).start()

    def run(self, server, token):
        py, flags = self.python(), getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # the token goes to the agent in its environment, not on its command line (any program on the PC can read command lines)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", DASH_TOKEN=token)
        try:
            # the browser tool and its Firefox: a PC where setup.cmd stopped after the tool (Firefox download failed) gets Firefox here
            try:
                have = subprocess.run([py, "-c", HAVE_FIREFOX], cwd=HERE, creationflags=flags, capture_output=True, timeout=120).returncode
            except subprocess.TimeoutExpired:
                have = 0                                   # could not tell: start as before
            if have != 0:
                self.q.put(("warn", "처음 한 번: Firefox 조종 도구를 설치해요. 몇 분 걸려요..."))
                steps = ([py, "-m", "pip", "install", "playwright"],) if have == 2 else ()
                for cmd in steps + ([py, "-m", "playwright", "install", "firefox"],):
                    r = subprocess.run(cmd, cwd=HERE, creationflags=flags, capture_output=True, text=True, encoding="utf-8", errors="replace")
                    if r.returncode != 0:
                        self.q.put(("bad", "설치 실패: " + (r.stderr or r.stdout)[-400:])); self.q.put(("end", "")); return
            cmd = [py, "-u", "violet_read.py", "--server", server, "--all", "--loop", str(int(self.cfg.get("loop", 20)))]
            if self.cfg["launch"]:
                cmd.append("--launch")
            if self.cfg.get("proxy"):
                cmd.append("--proxy")
            if self.cfg["hide"]:
                cmd.append("--auto-headless")
            if self.cfg.get("league"):
                cmd += ["--league", str(self.cfg["league"])]
            self.proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags,
                                         text=True, encoding="utf-8", errors="replace")
            self.q.put(("run", ""))
            for line in self.proc.stdout:
                self.q.put(("line", line))
            self.proc.wait()
        except Exception as exc:
            self.q.put(("bad", "시작하지 못했어요: " + str(exc)))
        self.q.put(("end", ""))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            # On Windows terminate() ends only python.exe: the browser it started would stay behind, keep the firefox-profile folder
            # locked and make the next start fail. taskkill /T ends the whole process tree.
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15)
                except Exception:
                    pass
            if self.proc.poll() is None:
                self.proc.terminate()

    def pump(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "line":
                    if data.strip():
                        tag = parse_line(data.strip(), self.stats)
                        if "Launch" in data:
                            self.last_press = time.time()
                        if tag != "skip":
                            self.say(v1_words(data), tag)
                elif kind == "run":
                    self.set_status("달리는 중", GOOD)
                elif kind == "end":
                    self.btn.set(text="▶  시작", grad=True)
                    self.set_status("멈춤", MUTE)
                elif kind == "view":
                    self.got_view(data)
                elif kind in ("upd", "upd1"):
                    self.got_update(data, kind == "upd1")
                else:
                    self.say(v1_words(data), kind)
        except queue.Empty:
            pass
        if getattr(self, "dead", False):
            return
        s = self.stats
        self.tile["last"].configure(text=s.get("last", "-")[:5])
        self.tile["profiles"].configure(text=("%s/%s" % (s["profiles"], s["of"])) if "profiles" in s else "-")
        self.tile["bans"].configure(text=str(s["bans"]) if "bans" in s else "-", fg=BAD if s.get("bans") else TEXT)
        self.tile["launches"].configure(text=str(s.get("launches", 0)))
        self.tile["proxies"].configure(text=str(s.get("proxies", 0)))
        self.root.after(300, self.pump)

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    if os.name == "nt":
        try:    # own taskbar button with the HERV DASH icon (not Python's)
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HERV.DASH.Agent")
        except Exception:
            pass
    r = tk.Tk()
    App(r)
    r.mainloop()
