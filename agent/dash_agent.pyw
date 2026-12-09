# HERV DASH agent launcher: double-click this file (Python 3 on Windows). No console window.
# It starts violet_read.py for you: Firefox opens once for the login, then the agent continues without a window.
# The "RACER 전환" tab is a test button: it asks the hub (POST /api/fleet/swap) to run one RACER of an ENTRY for some minutes.
# The hub only carries the command out; after those minutes V1's schedule runs that ENTRY again by itself.
import json, os, queue, re, subprocess, sys, threading, time, urllib.error, urllib.request
import tkinter as tk
from tkinter import messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "agent_settings.json")
TOKEN = ""                    # hub token (PROXYCHECK_TOKEN). Empty in the repository: the copy handed to the owner has it filled in.
SERVER = "https://hcw.up.railway.app"

BG, PANEL, CARD, EDGE = "#0b0814", "#130e22", "#1a1430", "#2c2349"
TEXT, DIM, FAINT = "#f1ecff", "#9a8fbd", "#5f5680"
ACC, ACC_HI, ACC_SOFT = "#7c3aed", "#8b5cf6", "#c4b5fd"
GOOD, WARN, BAD = "#34d399", "#fbbf24", "#f87171"
FONT, MONO = "Malgun Gothic", "Consolas"

# the agent's own output speaks of the site's words: shown here in V1 words
WORDS = (("컴퓨터", "LEAGUE"), ("프로필", "RACER"), ("밴 안내", "고장 안내"), ("밴", "고장"), ("프록시", "COMPONENTS"),
         ("Launch", "출발"), ("대시보드", "허브"), ("계정", "CAR"))


def v1_words(line):
    for a, b in WORDS:
        line = line.replace(a, b)
    return line


def parse_line(line, stats):
    """Pick the numbers for the tiles out of the agent's own output. Returns a colour tag for the log line."""
    m = re.match(r"컴퓨터 (\S+): 온라인\s+프로필 (\d+)개(?:/(\d+))?\s+밴 (\d+)개", line)
    if m:
        if not m.group(3) or m.group(2) == m.group(3) or int(m.group(2)) > stats.get("profiles", 0):
            stats["profiles"], stats["of"], stats["bans"] = int(m.group(2)), m.group(3) or m.group(2), int(m.group(4))
        stats["pcs"] = stats.get("pcs", set()) | {m.group(1)}
        return "dim"
    if "읽기 완료" in line:
        stats["last"] = time.strftime("%H:%M:%S")
        return "good"
    if "Launch 눌렀음" in line:
        stats["launches"] = stats.get("launches", 0) + 1
        return "acc"
    if "프록시 바꿈:" in line:
        stats["proxies"] = stats.get("proxies", 0) + 1
        return "acc"
    if any(w in line for w in ("실패", "없음", "오류", "Traceback", "Error", "건너뜀")):
        return "bad"
    if "로그인" in line:
        return "warn"
    return "dim"


def hub_call(server, token, path, body=None, timeout=15):
    """GET (body None) or POST JSON to the hub with the hub token. Returns the parsed answer or raises with a short reason."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(server.rstrip("/") + path, data=data, method="GET" if body is None else "POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError("토큰이 맞지 않아요" if e.code == 401 else f"허브 응답 {e.code}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"허브에 닿지 않아요 ({e.reason})")


SWAP_ERR = {"no such entry": "그 ENTRY가 허브에 없어요", "not a racer of this entry": "그 ENTRY의 RACER가 아니에요",
            "bad minutes": "시간은 5~120분이에요"}


def rounded(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class Pill(tk.Canvas):
    """A rounded button drawn on a canvas (plain tk buttons cannot be rounded or flat-coloured on Windows)."""

    def __init__(self, parent, text, command, bg=ACC, fg="white", hover=ACC_HI, w=None, h=36, font=(FONT, 10, "bold"), base=BG):
        tw = tk.Label(parent, text=text, font=font).winfo_reqwidth()
        self.w = w or tw + 34
        super().__init__(parent, width=self.w, height=h, bg=base, highlightthickness=0, bd=0, cursor="hand2")
        self.h, self.fg, self.font, self.command = h, fg, font, command
        self.colors = [bg, hover]
        self.enabled = True
        self.shape = rounded(self, 1, 1, self.w - 1, h - 1, h // 2 - 1, fill=bg, outline="")
        self.label = self.create_text(self.w // 2, h // 2, text=text, fill=fg, font=font)
        self.bind("<Enter>", lambda e: self.enabled and self.itemconfigure(self.shape, fill=self.colors[1]))
        self.bind("<Leave>", lambda e: self.itemconfigure(self.shape, fill=self.colors[0] if self.enabled else EDGE))
        self.bind("<Button-1>", lambda e: self.enabled and self.command())

    def set(self, text=None, bg=None, hover=None, enabled=None):
        if text is not None:
            self.itemconfigure(self.label, text=text)
        if bg is not None:
            self.colors = [bg, hover or bg]
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        self.itemconfigure(self.shape, fill=self.colors[0] if self.enabled else EDGE)
        self.itemconfigure(self.label, fill=self.fg if self.enabled else FAINT)


class App:
    def __init__(self, root):
        self.root, self.proc, self.q, self.stats = root, None, queue.Queue(), {}
        self.slots, self.sel_league, self.sel_seat = [], None, None
        root.title("HERV DASH 에이전트")
        root.configure(bg=BG)
        root.geometry("920x860")
        root.minsize(820, 780)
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

        # header
        head = tk.Frame(root, bg=BG); head.pack(fill="x", padx=24, pady=(18, 10))
        try:
            self.logo = tk.PhotoImage(file=os.path.join(HERE, "logo.png"))
            lg = tk.Label(head, image=self.logo, bg=BG, cursor="hand2"); lg.pack(side="left", padx=(0, 12))
            lg.bind("<Button-1>", lambda e: self.copy_token())
        except Exception:
            pass
        titles = tk.Frame(head, bg=BG); titles.pack(side="left")
        row = tk.Frame(titles, bg=BG); row.pack(anchor="w")
        tk.Label(row, text="HERV DASH", bg=BG, fg=TEXT, font=("Segoe UI", 18, "bold")).pack(side="left")
        tk.Label(row, text="  에이전트", bg=BG, fg=ACC_SOFT, font=(FONT, 14)).pack(side="left", pady=(4, 0))
        tk.Label(titles, text="RACER 출발 · COMPONENTS 교체 · 고장 알림을 허브와 주고받아요", bg=BG, fg=DIM, font=(FONT, 9)).pack(anchor="w")
        self.badge = tk.Canvas(head, width=130, height=30, bg=BG, highlightthickness=0); self.badge.pack(side="right")
        self.badge_bg = rounded(self.badge, 1, 1, 129, 29, 14, fill=CARD, outline=EDGE)
        self.badge_dot = self.badge.create_oval(14, 11, 22, 19, fill=FAINT, outline="")
        self.badge_txt = self.badge.create_text(74, 15, text="멈춤", fill=DIM, font=(FONT, 10, "bold"))

        # connection card
        form = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1); form.pack(fill="x", padx=24, pady=(0, 10))
        self.server = self.field(form, "허브", cfg["server"], 0)
        self.token = self.field(form, "토큰", cfg["token"], 1, show="•")
        eye = tk.Label(form, text="보기", bg=PANEL, fg=DIM, font=(FONT, 9), cursor="hand2"); eye.grid(row=1, column=2, padx=(0, 14))
        eye.bind("<Button-1>", lambda e: (self.token.configure(show="" if self.token.cget("show") else "•"),
                                          eye.configure(text="숨기기" if not self.token.cget("show") else "보기")))
        opts = tk.Frame(form, bg=PANEL); opts.grid(row=2, column=0, columnspan=3, sticky="w", padx=14, pady=(4, 12))
        self.v_launch, self.v_hide = tk.BooleanVar(value=cfg["launch"]), tk.BooleanVar(value=cfg["hide"])
        self.v_proxy = tk.BooleanVar(value=cfg.get("proxy", True))
        for var, text in ((self.v_launch, "스케줄대로 RACER 출발"), (self.v_proxy, "COMPONENTS 교체도 맡기"), (self.v_hide, "로그인 뒤 창 숨기기")):
            tk.Checkbutton(opts, text=text, variable=var, bg=PANEL, fg=TEXT, selectcolor=BG, activebackground=PANEL, activeforeground=TEXT,
                           font=(FONT, 10), bd=0, highlightthickness=0, cursor="hand2").pack(side="left", padx=(0, 20))
        form.columnconfigure(1, weight=1)

        # tiles
        tiles = tk.Frame(root, bg=BG); tiles.pack(fill="x", padx=24, pady=(0, 10))
        self.tile = {}
        for i, (key, label) in enumerate((("last", "마지막 읽기"), ("pcs", "켜진 LEAGUE"), ("profiles", "RACER"), ("bans", "고장"),
                                          ("launches", "출발"), ("proxies", "COMPONENTS 교체"))):
            f = tk.Frame(tiles, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
            f.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0)); tiles.columnconfigure(i, weight=1, uniform="t")
            tk.Label(f, text=label, bg=CARD, fg=DIM, font=(FONT, 8 if len(label) > 8 else 9)).pack(anchor="w", padx=12, pady=(9, 0))
            self.tile[key] = tk.Label(f, text="-", bg=CARD, fg=TEXT, font=("Segoe UI", 16, "bold")); self.tile[key].pack(anchor="w", padx=12, pady=(0, 9))

        # start bar
        bar = tk.Frame(root, bg=BG); bar.pack(fill="x", padx=24, pady=(0, 10))
        self.btn = Pill(bar, "시작", self.toggle, w=120, h=38, font=(FONT, 11, "bold")); self.btn.pack(side="left")
        self.hint = tk.Label(bar, text="처음 한 번은 Firefox 창이 떠요. 로그인하면 알아서 이어가요.", bg=BG, fg=DIM, font=(FONT, 9))
        self.hint.pack(side="left", padx=14)

        # tabs
        tabs = tk.Frame(root, bg=BG); tabs.pack(fill="x", padx=24)
        self.tab_btn, self.pages = {}, {}
        for key, text in (("log", "기록"), ("swap", "RACER 전환 (시험)")):
            b = tk.Label(tabs, text=text, bg=BG, fg=DIM, font=(FONT, 10, "bold"), padx=14, pady=7, cursor="hand2")
            b.pack(side="left"); b.bind("<Button-1>", lambda e, k=key: self.show(k))
            self.tab_btn[key] = b
        body = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1); body.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        self.pages["log"] = self.build_log(body)
        self.pages["swap"] = self.build_swap(body)
        self.show("log")

        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(150, self.pump)

    # ---------- building blocks
    def field(self, parent, label, value, row, show=None):
        tk.Label(parent, text=label, bg=PANEL, fg=DIM, font=(FONT, 10), width=5, anchor="w").grid(row=row, column=0, padx=(14, 6), pady=(12 if row == 0 else 4, 4))
        e = tk.Entry(parent, bg=BG, fg=TEXT, insertbackground=TEXT, bd=0, font=(MONO, 11), show=show or "",
                     highlightbackground=EDGE, highlightcolor=ACC, highlightthickness=1)
        e.insert(0, value); e.grid(row=row, column=1, sticky="ew", padx=(0, 10), pady=(12 if row == 0 else 4, 4), ipady=7)
        return e

    def show(self, key):
        for k, page in self.pages.items():
            page.pack_forget()
            self.tab_btn[k].configure(fg=TEXT if k == key else DIM, bg=PANEL if k == key else BG)
        self.pages[key].pack(fill="both", expand=True)
        if key == "swap" and not self.slots:
            self.load_entries()

    def build_log(self, parent):
        page = tk.Frame(parent, bg=PANEL)
        self.log = tk.Text(page, bg=PANEL, fg=DIM, bd=0, font=(MONO, 10), wrap="word", state="disabled", padx=14, pady=10,
                           highlightthickness=0, spacing1=2)
        sb = tk.Scrollbar(page, command=self.log.yview, bg=PANEL, troughcolor=PANEL, bd=0, width=10); self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); self.log.pack(fill="both", expand=True)
        for tag, color in (("good", GOOD), ("acc", ACC_SOFT), ("warn", WARN), ("bad", BAD), ("dim", DIM), ("txt", TEXT)):
            self.log.tag_configure(tag, foreground=color)
        return page

    def build_swap(self, parent):
        page = tk.Frame(parent, bg=PANEL)
        top = tk.Frame(page, bg=PANEL); top.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(top, text="ENTRY 안에서 달릴 RACER를 직접 바꿔요. 정한 시간이 지나면 V1 스케줄로 돌아가요.",
                 bg=PANEL, fg=DIM, font=(FONT, 9)).pack(side="left")
        Pill(top, "새로고침", self.load_entries, bg=CARD, hover=EDGE, fg=TEXT, h=30, font=(FONT, 9, "bold"), base=PANEL).pack(side="right")

        self.league_bar = tk.Frame(page, bg=PANEL); self.league_bar.pack(fill="x", padx=16, pady=(4, 8))
        mid = tk.Frame(page, bg=PANEL); mid.pack(fill="both", expand=True, padx=16)
        left = tk.Frame(mid, bg=CARD, highlightbackground=EDGE, highlightthickness=1); left.pack(side="left", fill="y")
        tk.Label(left, text="ENTRY", bg=CARD, fg=DIM, font=(FONT, 9, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        self.entry_list = tk.Listbox(left, bg=CARD, fg=TEXT, bd=0, highlightthickness=0, font=(FONT, 10), width=24, activestyle="none",
                                     selectbackground=ACC, selectforeground="white", exportselection=False)
        self.entry_list.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        self.entry_list.bind("<<ListboxSelect>>", lambda e: self.pick_entry())

        right = tk.Frame(mid, bg=PANEL); right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.entry_title = tk.Label(right, text="ENTRY를 고르세요", bg=PANEL, fg=TEXT, font=(FONT, 13, "bold")); self.entry_title.pack(anchor="w")
        self.entry_sub = tk.Label(right, text="", bg=PANEL, fg=DIM, font=(FONT, 9)); self.entry_sub.pack(anchor="w", pady=(2, 10))
        cards = tk.Frame(right, bg=PANEL); cards.pack(fill="x")
        self.racer = []
        for i, letter in enumerate("ABC"):
            c = tk.Frame(cards, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0)); cards.columnconfigure(i, weight=1, uniform="r")
            hd = tk.Frame(c, bg=CARD); hd.pack(fill="x", padx=12, pady=(10, 2))
            tk.Label(hd, text="RACER " + letter, bg=CARD, fg=ACC_SOFT, font=(FONT, 10, "bold")).pack(side="left")
            state = tk.Label(hd, text="", bg=CARD, fg=DIM, font=(FONT, 9)); state.pack(side="right")
            car = tk.Label(c, text="-", bg=CARD, fg=TEXT, font=(MONO, 10), anchor="w"); car.pack(fill="x", padx=12)
            lvl = tk.Label(c, text="", bg=CARD, fg=DIM, font=(FONT, 9), anchor="w"); lvl.pack(fill="x", padx=12, pady=(2, 8))
            b = Pill(c, "이 RACER로 전환", lambda i=i: self.swap(i), h=32, font=(FONT, 9, "bold"), base=CARD)
            b.pack(fill="x", padx=12, pady=(0, 12)); b.set(enabled=False)
            self.racer.append({"frame": c, "state": state, "car": car, "lvl": lvl, "btn": b})

        ctl = tk.Frame(right, bg=PANEL); ctl.pack(fill="x", pady=(14, 0))
        tk.Label(ctl, text="달리는 시간", bg=PANEL, fg=DIM, font=(FONT, 10)).pack(side="left")
        self.v_min = tk.IntVar(value=int(self.cfg.get("minutes") or 30))
        self.min_btn = {}
        for m in (10, 30, 60, 120):
            lb = tk.Label(ctl, text=f"{m}분", bg=CARD, fg=TEXT, font=(FONT, 9, "bold"), padx=10, pady=4, cursor="hand2")
            lb.pack(side="left", padx=(8 if m == 10 else 4, 0)); lb.bind("<Button-1>", lambda e, m=m: self.set_min(m))
            self.min_btn[m] = lb
        self.set_min(self.v_min.get())
        self.back_btn = Pill(ctl, "V1 스케줄로 되돌리기", self.swap_off, bg=CARD, hover=EDGE, fg=TEXT, h=30, font=(FONT, 9, "bold"), base=PANEL)
        self.back_btn.pack(side="right"); self.back_btn.set(enabled=False)
        self.swap_msg = tk.Label(right, text="", bg=PANEL, fg=DIM, font=(FONT, 9), anchor="w", justify="left", wraplength=560)
        self.swap_msg.pack(fill="x", pady=(12, 0))
        tk.Label(right, text="바꾸면 지금 달리는 RACER는 들어오고, 고른 RACER가 1~2분 안에 출발해요 (에이전트가 켜져 있어야 해요).",
                 bg=PANEL, fg=FAINT, font=(FONT, 8), anchor="w", justify="left", wraplength=560).pack(fill="x", side="bottom", pady=(0, 10))
        return page

    def set_min(self, m):
        self.v_min.set(m)
        for k, lb in self.min_btn.items():
            lb.configure(bg=ACC if k == m else CARD, fg="white" if k == m else TEXT)

    # ---------- small helpers
    def say(self, text, tag="txt"):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def set_badge(self, text, color):
        self.badge.itemconfigure(self.badge_txt, text=text, fill=color)
        self.badge.itemconfigure(self.badge_dot, fill=color)

    def copy_token(self):
        tok = self.token.get().strip()
        if tok:
            self.root.clipboard_clear(); self.root.clipboard_append(tok)
            self.hint.configure(text="토큰을 복사했어요.", fg=GOOD)
            self.root.after(2500, lambda: self.hint.configure(text="처음 한 번은 Firefox 창이 떠요. 로그인하면 알아서 이어가요.", fg=DIM))

    def creds(self):
        server, token = self.server.get().strip(), self.token.get().strip()
        if not server or not token:
            messagebox.showwarning("HERV DASH 에이전트", "허브 주소와 토큰을 넣어 주세요.")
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

    # ---------- RACER 전환
    def load_entries(self, quiet=False):
        c = self.creds()
        if not c:
            return
        if not quiet:
            self.swap_msg.configure(text="작업중... ENTRY를 불러오는 중이에요", fg=WARN)
        self.background("slots", lambda: dict(hub_call(*c, "/api/fleet/state?v=all", timeout=30), quiet=quiet))

    def got_slots(self, res):
        if res.get("error"):
            return self.swap_msg.configure(text="불러오지 못했어요: " + str(res["error"]), fg=BAD)
        self.slots = [s for s in res.get("slots") or [] if any(s.get("members") or [])]
        leagues = sorted({s["pc"] for s in self.slots})
        for w in self.league_bar.winfo_children():
            w.destroy()
        if not leagues:
            self.entry_list.delete(0, "end")
            return self.swap_msg.configure(text="허브에 ENTRY가 아직 없어요.", fg=DIM)
        if self.sel_league not in leagues:
            self.sel_league = leagues[0]
        tk.Label(self.league_bar, text="LEAGUE", bg=PANEL, fg=DIM, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 6))
        self.league_lbl = {}
        for no in leagues:
            lb = tk.Label(self.league_bar, text=str(no), bg=CARD, fg=TEXT, font=(FONT, 9, "bold"), padx=10, pady=3, cursor="hand2")
            lb.pack(side="left", padx=2); lb.bind("<Button-1>", lambda e, no=no: self.pick_league(no))
            self.league_lbl[no] = lb
        if not res.get("quiet"):
            self.swap_msg.configure(text=f"ENTRY {len(self.slots)}개를 불러왔어요 ({time.strftime('%H:%M:%S')})", fg=GOOD)
        self.pick_league(self.sel_league)

    def pick_league(self, no):
        self.sel_league = no
        for k, lb in self.league_lbl.items():
            lb.configure(bg=ACC if k == no else CARD, fg="white" if k == no else TEXT)
        self.shown = sorted((s for s in self.slots if s["pc"] == no), key=lambda s: s["n"])
        self.entry_list.delete(0, "end")
        keep = None
        for i, s in enumerate(self.shown):
            mark = "  ⇄" if s.get("swap") else ""
            self.entry_list.insert("end", f"  {s.get('entry') or 'ENTRY ' + str(s['n'])}  · {s['key']}{mark}")
            if s["key"] == self.sel_seat:
                keep = i
        if keep is None and self.shown:
            keep = 0
        if keep is not None:
            self.entry_list.selection_set(keep)
            self.pick_entry()

    def pick_entry(self):
        sel = self.entry_list.curselection()
        if not sel:
            return
        s = self.shown[sel[0]]
        self.sel_seat = s["key"]
        sw = s.get("swap")
        self.entry_title.configure(text=s.get("entry") or f"ENTRY {s['n']}")
        if sw:
            sub = f"LEAGUE {s['pc']} · 자리 {s['n']} · 시험 전환 중: RACER {'ABC'[sw['idx']] if sw.get('idx') is not None else '?'}, {max(1, sw['left'] // 60000)}분 남음"
        else:
            sub = f"LEAGUE {s['pc']} · 자리 {s['n']} · V1 스케줄대로 달리는 중"
        self.entry_sub.configure(text=sub, fg=ACC_SOFT if sw else DIM)
        self.back_btn.set(enabled=bool(sw))
        for i, r in enumerate(self.racer):
            m = (s.get("members") or [None, None, None])[i] if i < len(s.get("members") or []) else None
            turn = s.get("turn") == i
            r["frame"].configure(highlightbackground=ACC if turn else EDGE)
            if not m:
                r["car"].configure(text="(빈 자리)"); r["lvl"].configure(text=""); r["state"].configure(text="")
                r["btn"].set(enabled=False); continue
            r["car"].configure(text=m["login"] if len(m["login"]) <= 26 else m["login"][:24] + "…")
            lvl = m.get("level")
            r["lvl"].configure(text=(f"기량 {lvl}" if lvl is not None else "기량 -"))
            if m.get("online"):
                r["state"].configure(text="● 달리는 중", fg=GOOD)
            elif turn:
                r["state"].configure(text="● 출발 대기", fg=WARN)
            else:
                r["state"].configure(text="쉬는 중", fg=DIM)
            r["btn"].set(text="지금 차례" if turn else "이 RACER로 전환", enabled=not turn)

    def swap(self, i):
        s = next((x for x in self.slots if x["key"] == self.sel_seat), None)
        c = self.creds()
        if not s or not c:
            return
        m = s["members"][i]
        mins = int(self.v_min.get())
        self.cfg["minutes"] = mins; self.save_cfg()
        self.swap_msg.configure(text=f"작업중... RACER {'ABC'[i]}로 바꾸는 중이에요", fg=WARN)
        self.background("swap", lambda: hub_call(*c, "/api/fleet/swap", {"seat": s["key"], "car": m["login"], "minutes": mins}))

    def swap_off(self):
        c = self.creds()
        if not c or not self.sel_seat:
            return
        self.swap_msg.configure(text="작업중... V1 스케줄로 되돌리는 중이에요", fg=WARN)
        self.background("swap", lambda: hub_call(*c, "/api/fleet/swap", {"seat": self.sel_seat, "off": True}))

    def got_swap(self, res):
        if res.get("error"):
            err = str(res["error"])
            if "404" in err:
                err = "허브가 아직 이 기능을 모르는 버전이에요 (허브 배포 후 다시 해 주세요)"
            self.swap_msg.configure(text="바꾸지 못했어요: " + SWAP_ERR.get(err, err), fg=BAD)
        else:
            sw = res.get("swap")
            if sw:
                text = f"완료. RACER {'ABC'[sw['idx']]}가 {sw['left'] // 60000}분 동안 달려요. 1~2분 안에 출발해요."
            else:
                text = "완료. 이 ENTRY는 다시 V1 스케줄대로 달려요."
            self.swap_msg.configure(text=text, fg=GOOD)
            self.say(v1_words("RACER 전환: " + text), "acc")
        self.root.after(800, lambda: self.load_entries(quiet=True))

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
        self.cfg.update(server=server, token=token, launch=self.v_launch.get(), proxy=self.v_proxy.get(), hide=self.v_hide.get())
        self.save_cfg()
        self.stats = {}
        self.btn.set(text="중지", bg="#3b3358", hover="#4a4170")
        self.set_badge("시작하는 중", WARN)
        threading.Thread(target=self.run, args=(server, token), daemon=True).start()

    def run(self, server, token):
        py, flags = self.python(), getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # the token goes to the agent in its environment, not on its command line (any program on the PC can read command lines)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", DASH_TOKEN=token)
        try:
            if subprocess.run([py, "-c", "import playwright"], cwd=HERE, creationflags=flags, capture_output=True).returncode != 0:
                self.q.put(("warn", "처음 한 번: Firefox 조종 도구를 설치해요. 몇 분 걸려요..."))
                for cmd in ([py, "-m", "pip", "install", "playwright"], [py, "-m", "playwright", "install", "firefox"]):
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
                        self.say(v1_words(data), tag)
                elif kind == "run":
                    self.set_badge("달리는 중", GOOD)
                elif kind == "end":
                    self.btn.set(text="시작", bg=ACC, hover=ACC_HI)
                    self.set_badge("멈춤", DIM)
                elif kind == "slots":
                    self.got_slots(data)
                elif kind == "swap":
                    self.got_swap(data)
                else:
                    self.say(v1_words(data), kind)
        except queue.Empty:
            pass
        s = self.stats
        self.tile["last"].configure(text=s.get("last", "-"))
        self.tile["pcs"].configure(text=str(len(s["pcs"])) if s.get("pcs") else "-")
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
