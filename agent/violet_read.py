"""violet_read.py - reads the Violet web panel for the DASH dashboard and presses the Launch buttons it is asked to press.

What it does:  opens Firefox (its own saved browser profile in ./firefox-profile), waits until YOU have logged in,
then reads what the pages show: the computer list (online / offline) and the profile cards (name, masked e-mail, proxy
address, badges, ban text). It writes violet_dump.json and prints a summary. With --server it sends that summary to the
dashboard; with --launch it also presses Launch on the profile cards the dashboard names (without it: dry run).
What it does NOT do:  it never touches passwords or logins. Its clicks: the "Open" links of the computer cards, with --launch
the Launch button of a named profile card, and with --proxy the Edit button of a named profile card, where it only picks a
proxy Violet already has (the only thing it may type is that proxy's address or name, into the proxy list's search box) and saves.
It uses only what the site shows to the logged-in owner.

Needs:  pip install playwright   and   python -m playwright install firefox
Run:    python violet_read.py            (add --url, --all for offline computers too; token: env DASH_TOKEN)
"""
import argparse
import json
import os
import re
import sys
import time

EMAIL = re.compile(r"[A-Za-z0-9._-]+\*{2,}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TAB_COUNT = re.compile(r"(?:Profiles|프로필)\s*(\d+)")
PROXY = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}(?!\d)")
# The site is English by default and can be switched to Korean: every word we look for is listed in both.
SLOTS_EN = re.compile(r"(\d+)\s+of\s+(\d+)\s+session slots", re.I)
SLOTS_KO = re.compile(r"세션 슬롯\s*(\d+)개\s*중\s*(\d+)개")
OPEN = ["Open", "열기"]
LAUNCH = ["Launch", "실행"]
ONLINE, OFFLINE = ["Online", "온라인"], ["Offline", "오프라인"]
LAST_SEEN = ("Last seen", "마지막 접속")
BAN_START = ("Reported suspension", "보고된 정지")
BAN_END = ("Reported:", "보고 시각")
HOME_MARKS = ["Your computers", "Running now", "Your games", "My computers", "My Computers", "내 컴퓨터"]
ACTION_WORDS = {"Launch", "실행", "Edit", "수정", "Delete", "삭제"}

# Find the "card" of every button/link whose text is one of `labels`: climb to the biggest ancestor that still contains
# exactly one such button. Text-based on purpose: layouts may differ per computer, the words do not.
# Also returns the card's link to a computer page (…/?computer=ID) when it has one.
JS_CARDS = """(labels) => {
  const sel = 'button, a, [role=button]';
  // a profile card holds one masked e-mail: never climb into a parent that holds two (running neighbours show no Launch)
  const mails = (x) => ((x.innerText || '').match(/[^\\s]*\\*{2,}@[^\\s]*/g) || []).length;
  // a link wrapping a button counts once: only the innermost element carrying the label is a "button"
  const isBtn = (x) => labels.includes((x.innerText || '').trim()) && ![...x.querySelectorAll(sel)].some((y) => labels.includes((y.innerText || '').trim()));
  return [...document.querySelectorAll(sel)].filter(isBtn).map((b) => {
    let el = b;
    while (el.parentElement && [...el.parentElement.querySelectorAll(sel)].filter(isBtn).length === 1 && mails(el.parentElement) <= 1) el = el.parentElement;
    const a = b.closest('a[href*="computer="]') || el.querySelector('a[href*="computer="]');
    return { text: el.innerText, href: a ? a.href : '' };
  });
}"""
# Profile cards: the Launch-button cards are found first, then every sibling in the same grid that shows a masked e-mail is a card
# too. Cards without a Launch button (a profile that is running right now, or a game with no path set) are caught this way.
JS_PROFILE_CARDS = """(labels) => {
  const sel = 'button, a, [role=button]';
  // a profile card holds one masked e-mail: never climb into a parent that holds two (running neighbours show no Launch)
  const mails = (x) => ((x.innerText || '').match(/[^\\s]*\\*{2,}@[^\\s]*/g) || []).length;
  const isBtn = (x) => labels.includes((x.innerText || '').trim()) && ![...x.querySelectorAll(sel)].some((y) => labels.includes((y.innerText || '').trim()));
  const cards = [...document.querySelectorAll(sel)].filter(isBtn).map((b) => {
    let el = b;
    while (el.parentElement && [...el.parentElement.querySelectorAll(sel)].filter(isBtn).length === 1 && mails(el.parentElement) <= 1) el = el.parentElement;
    return el;
  });
  const all = new Set(cards);
  const masked = /\\*{2,}@/;
  for (const parent of new Set(cards.map((c) => c.parentElement))) {
    for (const ch of parent ? parent.children : []) if (masked.test(ch.innerText || '')) all.add(ch);
  }
  // Last resort: a card in another section (e.g. "running now") that is no sibling of the Launch cards. Climb from every masked
  // e-mail to the biggest ancestor that still holds exactly one; keep it only if it is new (same name + e-mail = same card).
  const key = (t) => { const l = (t || '').split('\\n').map((x) => x.trim()).filter(Boolean); const m = l.find((x) => masked.test(x)) || ''; return (l[0] || '') + '|' + m; };
  const seen = new Set([...all].map((el) => key(el.innerText)));
  const count = (el) => ((el.innerText || '').match(/[^\\s]*\\*{2,}@[^\\s]*/g) || []).length;
  const extra = [];
  for (const leaf of document.querySelectorAll('body *')) {
    if (leaf.children.length || !masked.test(leaf.innerText || '')) continue;
    let el = leaf;
    while (el.parentElement && el.parentElement !== document.body && count(el.parentElement) === 1) el = el.parentElement;
    if ([...all].some((c) => c.contains(el) || el.contains(c))) continue;
    const k = key(el.innerText);
    if (!seen.has(k)) { seen.add(k); extra.push(el); }
  }
  // the card's name is the line right before its e-mail: drop section headings above it
  const trim = (t) => { const l = (t || '').split('\\n'); const i = l.findIndex((x) => masked.test(x)); return l.slice(Math.max(0, i - 1)).join('\\n'); };
  return [...all].map((el) => ({ text: el.innerText, href: '' })).concat(extra.map((el) => ({ text: trim(el.innerText), href: '' })));
}"""
JS_HAS_COMPUTER_LINK = "() => document.querySelectorAll('a[href*=\"computer=\"]').length"


def goto(page, url, tries=4):
    """page.goto that survives 'NS_BINDING_ABORTED': the site redirects/loads by itself right after login and aborts our navigation."""
    for i in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            return
        except Exception as exc:
            if i == tries - 1 or not any(w in str(exc) for w in ("ABORTED", "detached", "interrupted", "Timeout")):
                raise
            time.sleep(2 + 2 * i)


def read_all_retry(page, base, include_offline, tries=4):
    """The site may still be navigating itself ('Execution context was destroyed'): wait for it to settle and read again."""
    for i in range(tries):
        try:
            return read_all(page, base, include_offline)
        except Exception as exc:
            if i == tries - 1 or not any(w in str(exc) for w in ("context was destroyed", "navigation", "ABORTED", "detached")):
                raise
            time.sleep(3 + 2 * i)


def lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def parse_computer(text):
    ls = lines(text)
    name = ls[0] if ls else ""
    online = any(l in ONLINE for l in ls) and not any(l in OFFLINE for l in ls)
    last = next((l for l in ls if l.startswith(LAST_SEEN)), "")
    return {"name": name, "online": online, "lastSeen": last}


def parse_profile(text):
    ls = lines(text)
    name = ls[0] if ls else ""
    em = EMAIL.search(" ".join(ls[1:]))
    email = em.group(0) if em else ""
    if email:                                              # the e-mail may be glued to the chips next to it
        ls = [ls[0]] + [l.replace(email, " ") for l in ls[1:]]
    ban, in_ban = [], False
    for l in ls[1:]:                                       # never the name line: a profile may be CALLED "blocked ..."
        if l.startswith(BAN_START) or ("blocked" in l.lower() and not ban):
            in_ban = True
        if in_ban:
            ban.append(l)
            if l.startswith(BAN_END):
                in_ban = False
    skip = {name} | ACTION_WORDS | set(ban)
    rest = " ".join(l for l in ls if l not in skip)
    for w in sorted(ACTION_WORDS, key=len, reverse=True):      # action buttons glued onto one line ("EditDeleteLaunch")
        rest = rest.replace(w, " ")
    rest = " ".join(rest.split())
    m = PROXY.search(rest)
    return {"name": name, "email": email, "banned": bool(ban), "ban": " ".join(ban),
            "auto": "Auto" in rest, "pcBadge": (re.search(r"\bon \d+\b|\d+에서", rest) or [""])[0],
            "proxy": m.group(0) if m else "", "rest": rest}


def read_computers(page):
    out = []
    for c in page.evaluate(JS_CARDS, OPEN):
        item = parse_computer(c["text"]); item["href"] = c["href"]
        out.append(item)
    return out


def read_profiles(page):
    body = page.inner_text("body")
    m, k = SLOTS_EN.search(body), SLOTS_KO.search(body)
    slots = {"total": int(m.group(2)), "used": int(m.group(1))} if m else {"total": int(k.group(1)), "used": int(k.group(2))} if k else None
    notes = [l for l in lines(body) if "game path" in l.lower() or "설정되지 않았" in l]
    profiles = [parse_profile(c["text"]) for c in page.evaluate(JS_PROFILE_CARDS, LAUNCH)]
    t = TAB_COUNT.search(body)
    return {"slots": slots, "notes": notes, "expected": int(t.group(1)) if t else None, "profiles": profiles}


def logged_in(page):
    try:
        if page.evaluate(JS_HAS_COMPUTER_LINK) > 0:
            return True
        body = page.inner_text("body")
        return any(mark in body for mark in HOME_MARKS)
    except Exception:
        return False


def seen(page):
    """What the page shows right now, short: its address and its first words (to tell a login page from an empty or error page)."""
    try:
        words = " ".join((page.inner_text("body") or "").split())[:80]
    except Exception as exc:
        words = "(못 읽음: " + str(exc).splitlines()[0][:60] + ")"
    try:
        url = page.url.split("?")[0][:80]
    except Exception:
        url = "?"
    return f"{url} · {words or '(빈 화면)'}"


ALWAYS_VISIBLE = """(() => {
  try {
    Object.defineProperty(document, 'hidden', { get: () => false });
    Object.defineProperty(document, 'visibilityState', { get: () => 'visible' });
    document.addEventListener('visibilitychange', (e) => e.stopImmediatePropagation(), true);
  } catch (e) {}
})()"""


def wait_login(page, minutes=10):
    print("Firefox가 열렸습니다. Violet에 로그인해 주세요 (비밀번호는 이 프로그램이 다루지 않습니다)...")
    end = time.time() + minutes * 60
    while time.time() < end:
        if logged_in(page):
            return True
        time.sleep(1.5)
        if int(time.time()) % 15 == 0:
            print("  로그인/컴퓨터 목록을 기다리는 중... (주소:", page.url, ")")
    return False


def open_computer(page, base, comp, index):
    if comp.get("href"):
        goto(page, comp["href"])
    else:
        goto(page, base); time.sleep(2)
        # a DOM click, not Playwright's mouse click: a minimized window draws nothing, so the mouse click waits forever for the page to "settle"
        page.locator(", ".join(f"button:text-is('{w}'), a:text-is('{w}')" for w in OPEN)).nth(index).evaluate("e => e.click()")
    # the profile cards are there: a Launch button, or a card's masked e-mail (when every RACER on the page runs, none shows Launch)
    page.wait_for_function("""(labels) => [...document.querySelectorAll('button, a, [role=button]')].some((x) => labels.includes((x.innerText || '').trim()))
                              || /\\*{2,}@/.test(document.body.innerText || '')""", arg=LAUNCH, timeout=25000)
    settle(page)
    time.sleep(1)


def build_payload(dump, complete=True):
    """What goes to the dashboard: computer names + online flag, and per profile the display name, its masked e-mail (ab***@x.com, as
    the site shows it), the proxy address on the card (IP:PORT only; the dashboard uses it to tell two profiles with the same
    masked e-mail apart), the "on N" badge, whether a ban notice is shown, and its text. No full e-mails, no proxy logins, no passwords."""
    best = None
    for c in dump.get("computers", []):          # the profile list is account-wide: take the computer whose read matches the tab's count, else the longest
        ps = c.get("profiles") or []
        if not ps:
            continue
        full = c.get("expected") is None or c["expected"] == len(ps)
        if best is None or (full and not best[0]) or (full == best[0] and len(ps) > len(best[1].get("profiles", []))):
            best = (full, c)
    profiles = []
    if best:
        complete = bool(complete and best[0])
        profiles = [{"name": pr["name"], "email": pr.get("email", ""), "banned": pr["banned"], "ban": pr["ban"], "pcBadge": pr.get("pcBadge", ""), "proxy": pr.get("proxy", "")} for pr in best[1]["profiles"]]
    return {"computers": [{"name": c["name"], "online": c["online"]} for c in dump.get("computers", [])],
            "profiles": profiles, "complete": bool(complete and profiles)}


LAUNCH_GAP_S = 0.3   # between two Launch presses on one computer page (형 2026-12-12: 파바박, was 1.5)
JS_CLICK_LAUNCH = """([labels, name, press]) => {
  // the Launch button on the card of profile `name` (its first line, or the line before its e-mail). press=false only looks.
  // Returns "pressed" | "disabled" | "nocard".
  // 형 (2026-12-12, 600+ cards): the page is indexed ONCE (name -> button) and kept on window; a press looks its card up there instead of
  // walking every card again. The index is built again when a looked-up button is gone, or when a name is missing and the index is
  // older than 1 s (one rebuild covers a whole batch of presses or checks).
  const sel = 'button, a, [role=button]';
  // a profile card holds one masked e-mail: never climb into a parent that holds two (running neighbours show no Launch)
  const mails = (x) => ((x.innerText || '').match(/[^\\s]*\\*{2,}@[^\\s]*/g) || []).length;
  const isBtn = (x) => labels.includes((x.innerText || '').trim()) && ![...x.querySelectorAll(sel)].some((y) => labels.includes((y.innerText || '').trim()));
  const build = () => {
    const idx = new Map();
    for (const b of [...document.querySelectorAll(sel)].filter(isBtn)) {
      let el = b;
      while (el.parentElement && [...el.parentElement.querySelectorAll(sel)].filter(isBtn).length === 1 && mails(el.parentElement) <= 1) el = el.parentElement;
      const ls = (el.innerText || '').split('\\n').map((x) => x.trim()).filter(Boolean), ix = ls.findIndex((x) => /\\*{2,}@/.test(x));
      for (const n of [ls[0], ix > 0 ? ls[ix - 1] : null]) if (n && !idx.has(n)) idx.set(n, b);
    }
    window.__hvIdx = idx; window.__hvAt = Date.now(); window.__hvUrl = location.href;
    return idx;
  };
  const live = (b) => b && b.isConnected && labels.includes((b.innerText || '').trim());
  let idx = window.__hvIdx && window.__hvUrl === location.href ? window.__hvIdx : build();
  let b = idx.get(name);
  if ((b && !live(b)) || (!b && Date.now() - (window.__hvAt || 0) > 1000)) { idx = build(); b = idx.get(name); }
  if (!live(b)) return 'nocard';
  if (b.disabled || b.getAttribute('aria-disabled') === 'true') return 'disabled';
  if (!press) return 'pressed';
  // the whole pointer sequence, not only click(): some buttons start on pointerdown/mousedown and ignore a bare click
  b.scrollIntoView({block: 'center'});
  const r = b.getBoundingClientRect(), at = {bubbles: true, cancelable: true, view: window, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2, button: 0};
  for (const t of ['pointerover', 'pointerenter', 'mouseover', 'pointerdown', 'mousedown', 'pointerup', 'mouseup'])
    b.dispatchEvent(t.startsWith('pointer') ? new PointerEvent(t, {...at, pointerId: 1, pointerType: 'mouse', isPrimary: true}) : new MouseEvent(t, at));
  b.click();
  return 'pressed';
}"""
JS_FORGET_INDEX = "() => { window.__hvIdx = null; }"   # before each batch of presses / checks: index the page as it is now


EDIT = ["Edit", "수정", "편집"]
SAVE = ["Save", "저장", "Save changes", "변경 사항 저장", "Update", "업데이트"]
CANCEL = ["Cancel", "취소", "Close", "닫기"]
PROXY_WORDS = ["Proxy", "프록시"]

JS_CLICK_IN_CARD = """([labels, name, words]) => {
  // the card of profile `name` (its first line), then the button in it whose text (or aria-label / title) is one of `words`
  const sel = 'button, a, [role=button]';
  // a profile card holds one masked e-mail: never climb into a parent that holds two (running neighbours show no Launch)
  const mails = (x) => ((x.innerText || '').match(/[^\\s]*\\*{2,}@[^\\s]*/g) || []).length;
  const says = (x) => [(x.innerText || '').trim(), (x.getAttribute('aria-label') || '').trim(), (x.getAttribute('title') || '').trim()];
  const isBtn = (x) => says(x).some((t) => labels.includes(t)) && ![...x.querySelectorAll(sel)].some((y) => says(y).some((t) => labels.includes(t)));
  const cards = [];
  for (const b of [...document.querySelectorAll(sel)].filter(isBtn)) {
    let el = b;
    while (el.parentElement && [...el.parentElement.querySelectorAll(sel)].filter(isBtn).length === 1 && mails(el.parentElement) <= 1) el = el.parentElement;
    const ls = (el.innerText || '').split('\\n').map((x) => x.trim()).filter(Boolean), ix = ls.findIndex((x) => /\\*{2,}@/.test(x));
    if (ls[0] === name || (ix > 0 && ls[ix - 1] === name)) cards.push(el);
  }
  if (cards.length !== 1) return cards.length ? 'many' : 'nocard';
  const btn = [...cards[0].querySelectorAll(sel)].find((x) => words.includes((x.innerText || '').trim()) || words.includes((x.getAttribute('aria-label') || '').trim()) || words.includes((x.getAttribute('title') || '').trim()));
  if (!btn) return 'nobutton';
  btn.click();
  return 'ok';
}"""
# The edit form: a dialog (role=dialog / a <form>) that names the proxy. Native <select>: pick the option whose text shows the address
# or the proxy's name. Anything else (a custom list): its trigger is the clickable thing next to the "Proxy" label.
JS_FORM = """() => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const forms = [...document.querySelectorAll('[role=dialog], dialog, form')].filter(vis);
  return forms.length ? forms[forms.length - 1].innerText.slice(0, 1500) : '';
}"""
JS_PICK_NATIVE = """([words, want]) => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const box = [...document.querySelectorAll('[role=dialog], dialog, form')].filter(vis).pop();
  if (!box) return 'noform';
  for (const s of box.querySelectorAll('select')) {
    const opt = [...s.options].find((o) => want.some((w) => w && (o.text.trim() === w || o.text.includes(w))));
    if (opt) { s.value = opt.value; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); return 'ok'; }
  }
  return box.querySelector('select') ? 'nooption' : 'nonative';
}"""
JS_OPEN_CUSTOM = """([words]) => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const box = [...document.querySelectorAll('[role=dialog], dialog, form')].filter(vis).pop();
  if (!box) return 'noform';
  const label = [...box.querySelectorAll('label, span, div, p')].find((e) => !e.children.length && words.includes((e.innerText || '').trim()));
  if (!label) return 'nolabel';
  let el = label;
  for (let i = 0; i < 4 && el; i++, el = el.parentElement) {
    const t = el.querySelector('[role=combobox], [aria-haspopup=listbox], [aria-haspopup=true], button[aria-haspopup]');   // never a plain button (Save is one)
    if (t && t !== label) { t.click(); return 'ok'; }
  }
  return 'notrigger';
}"""
JS_PICK_OPTION = """([want]) => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const opts = [...document.querySelectorAll('[role=option], [role=menuitem], [role=menuitemradio], li')].filter(vis);
  const o = opts.find((x) => want.some((w) => w && (x.innerText || '').trim() === w)) || opts.find((x) => want.some((w) => w && (x.innerText || '').includes(w)));
  if (!o) return opts.length ? 'nooption' : 'nolist';
  o.click(); return 'ok';
}"""
JS_CLICK_IN_FORM = """([words]) => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const box = [...document.querySelectorAll('[role=dialog], dialog, form')].filter(vis).pop();
  if (!box) return 'noform';
  const b = [...box.querySelectorAll('button, [role=button], input[type=submit]')].find((x) => words.includes((x.innerText || x.value || '').trim()));
  if (!b) return 'nobutton';
  b.click(); return 'ok';
}"""


def card_proxy(page, name):
    for c in page.evaluate(JS_PROFILE_CARDS, LAUNCH):
        pr = parse_profile(c["text"])
        if pr["name"] == name:
            return pr.get("proxy", "")
    return None


def _form_dump(page, why, item):
    """A failed edit leaves the form's visible text (labels and buttons; input values are not in it) in edit_dump.txt, so the form
    can be matched without guessing. Masked e-mails only, as the site shows them."""
    try:
        text = page.evaluate(JS_FORM)
    except Exception:
        text = ""
    try:
        with open("edit_dump.txt", "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {item.get('profile')} -> {item.get('proxy')}: {why}\n{text}\n")
    except Exception:
        pass


def _close_form(page):
    try:
        if page.evaluate(JS_CLICK_IN_FORM, [CANCEL]) != "ok":
            page.keyboard.press("Escape")
    except Exception:
        pass
    time.sleep(1)


def edit_proxy(page, item):
    """Edit on the card -> pick the proxy -> Save -> the card must then show the address. Returns (ok, error)."""
    name, want = item["profile"], [item["proxy"], item.get("proxyName") or ""]
    if card_proxy(page, name) == item["proxy"]:
        return True, ""                                   # already there
    r = page.evaluate(JS_CLICK_IN_CARD, [EDIT, name, EDIT])
    if r != "ok":
        return False, "card:" + r
    try:
        page.wait_for_function("(w) => { const t = document.body.innerText; return w.some((x) => t.includes(x)); }", arg=PROXY_WORDS, timeout=10000)
    except Exception:
        pass
    time.sleep(1)
    r = page.evaluate(JS_PICK_NATIVE, [PROXY_WORDS, want])
    if r == "nonative":
        r = page.evaluate(JS_OPEN_CUSTOM, [PROXY_WORDS])
        if r == "ok":
            time.sleep(1)
            r = page.evaluate(JS_PICK_OPTION, [want])
            if r == "nooption":                            # a long list with a search box: type the address there (never a login)
                try:
                    box = page.locator("[role=dialog] input[type=search], [role=listbox] input, [cmdk-input], [role=combobox] input").first
                    box.fill(item["proxy"]); time.sleep(1)
                    r = page.evaluate(JS_PICK_OPTION, [want])
                except Exception:
                    pass
    if r != "ok":
        _form_dump(page, "proxy:" + r, item); _close_form(page)
        return False, "proxy:" + r
    time.sleep(0.5)
    r = page.evaluate(JS_CLICK_IN_FORM, [SAVE])
    if r != "ok":
        _form_dump(page, "save:" + r, item); _close_form(page)
        return False, "save:" + r
    time.sleep(2); settle(page)
    shown = card_proxy(page, name)
    if shown != item["proxy"]:
        _form_dump(page, f"after save the card shows {shown!r}", item)
        _close_form(page)
        return False, "notshown"
    return True, ""


def do_proxies(page, base, items, real):
    """items: [{"login", "profile", "proxy", "proxyName"}] from the dashboard. Returns the results for the dashboard (empty on a dry run)."""
    if not items:
        return []
    if not real:
        for it in items:
            print("  [드라이런] 프록시 바꿀 예정:", it["profile"], "->", it["proxy"])
        return []
    out = []
    _HOME.clear()
    try:
        goto(page, base); settle(page); time.sleep(1)
        comps = read_computers(page)
        idx = next((i for i, c in enumerate(comps) if (is_mine(c) if LEAGUE else c["online"])), None)
        if idx is None:
            idx = 0 if comps else None
        if idx is None:
            print("  프록시 바꾸기 건너뜀 (컴퓨터 페이지가 없음)"); return []
        open_computer(page, base, comps[idx], idx); settle(page)
    except Exception as exc:
        print("  프록시 바꾸기 실패 (페이지 열기):", str(exc).splitlines()[0][:150]); return []
    for it in items:
        try:
            ok, err = edit_proxy(page, it)
        except Exception as exc:
            ok, err = False, "error:" + str(exc).splitlines()[0][:80]
            _close_form(page)
        print("  프록시 바꿈:" if ok else "  프록시 바꾸기 실패:", it["profile"], "->", it["proxy"], "" if ok else f"({err})")
        out.append({"login": it["login"], "proxy": it["proxy"], "ok": ok, "error": err})
        if not ok and err.startswith(("proxy:", "save:", "card:nobutton")):
            print("  (양식 내용을 edit_dump.txt에 남겼어요. 이 파일을 보내 주면 양식에 맞출 수 있어요.)")
            break                                         # the form is not what we expect: stop instead of failing every card
    return out


def same_pc(name, pc):
    """Violet computer name "07" is LEAGUE 7."""
    name, pc = str(name or "").strip(), str(pc).strip()
    return name == pc or (name.isdigit() and pc.isdigit() and int(name) == int(pc))


_HOME = {}      # one-LEAGUE agent: its own computer page as the last full read left it {"url", "online", "at"}; empty = not on it
_UNSENT = []    # launch results the hub has not received yet: sent again before anything else (push)


def at_home(page, pc):
    """True while the browser still sits on this LEAGUE's own computer page, read less than 90 s ago and online then: Launch can
    be pressed right there, without going to the home page and opening the computer again (형 2026-12-13: 출발 빨리)."""
    try:
        return bool(LEAGUE and same_pc(LEAGUE, pc) and _HOME.get("online") and time.time() - _HOME.get("at", 0) < 90
                    and page.url == _HOME.get("url"))
    except Exception:
        return False


def do_launches(page, base, items, real, server=None, token=None):
    """items: [{"pc": 1, "profile": "name", "login": ...}] from the dashboard. Dry run (real=False) only says what would be pressed.
    Returns how many were pressed. All profiles of a computer are pressed on its page, LAUNCH_GAP_S apart. A one-LEAGUE agent that
    still sits on its own computer page presses there at once; a card that page does not offer (the page may be stale) is tried
    again after opening the page afresh, the old way. What really happened to each one goes back to the hub (launchDone: pressed,
    or why not: nocard / disabled / offline / dry / error). A pressed RACER counts as pressed: 15 started together take a while to
    come up (형 2026-12-13), so a card that still shows Launch a few seconds later is not called a failure and not pressed again here."""
    hits, by_pc, done = [], {}, []
    for it in items:
        by_pc.setdefault(str(it["pc"]), []).append(it)
    note = lambda it, ok, why="": it.get("login") and done.append({"login": it["login"], "ok": ok, "why": why})
    comps = None

    def press(pc, its):
        """Press each; returns [(item, why)] not pressed. A pressed one is noted at once: an error later in the batch (the page
        went away) must not report it as not pressed, or the hub would hand it out again."""
        miss = []
        page.evaluate(JS_FORGET_INDEX)
        for it in its:
            got = page.evaluate(JS_CLICK_LAUNCH, [LAUNCH, it["profile"], True])
            if got == "pressed":
                print("  Launch 눌렀음:", f"컴퓨터 {pc} · 프로필 '{it['profile']}'"); hits.append(it); note(it, True)
            else:
                miss.append((it, got))
            time.sleep(LAUNCH_GAP_S)
        return miss

    for pc, its in by_pc.items():
        if not real:
            for it in its:
                print("  [드라이런] Launch 안 누름 ('스케줄대로 출발' 꺼짐):", f"컴퓨터 {pc} · 프로필 '{it['profile']}'")
                note(it, False, "dry")
            continue
        try:
            todo = its
            if at_home(page, pc):
                todo = [it for it, _ in press(pc, its)]    # not offered on the page as it stands: open it afresh and look again
                if not todo:
                    continue
            _HOME.clear()
            if comps is None:
                goto(page, base); settle(page)
                comps = read_computers(page)
            idx = next((i for i, c in enumerate(comps) if same_pc(c["name"], pc) and c["online"]), None)
            if idx is None:
                print("  Launch 못 누름 (컴퓨터가 온라인이 아님):", f"컴퓨터 {pc}", len(todo), "개")
                for it in todo:
                    note(it, False, "offline")
                continue
            open_computer(page, base, comps[idx], idx)
            if LEAGUE and same_pc(LEAGUE, pc):
                _HOME.update(url=page.url, online=True, at=time.time())
            if not comps[idx].get("href"):
                comps = None                          # opened by clicking on the list page: read the list again for the next computer
            for it, got in press(pc, todo):
                why = "그 이름의 카드에 Launch 버튼이 없음" if got == "nocard" else "Launch 버튼이 잠겨 있음"
                print(f"  Launch 못 누름 ({why}):", f"컴퓨터 {pc} · 프로필 '{it['profile']}'"); note(it, False, got)
        except Exception as exc:
            print("  Launch 실패:", f"컴퓨터 {pc}", str(exc).splitlines()[0][:150])
            for it in its:
                if not any(h is it for h in hits) and not any(d["login"] == it.get("login") for d in done):
                    note(it, False, "error")
            comps = None
            _HOME.clear()
    _UNSENT.extend(done)
    if server and token:
        try:
            send_done(server, token)
        except Exception as exc:
            print("  누른 결과 전송 실패 (다음에 다시 보냄):", exc)
    return len(hits)


def send_done(server, token):
    """Launch results to the hub. They stay in _UNSENT until the hub answered, so a lost connection never loses a result."""
    if not _UNSENT:
        return
    batch = list(_UNSENT)
    push(server, token, {"ask": True, "launchDone": batch})
    del _UNSENT[:len(batch)]


LEAGUE = None   # --league N: this agent works only LEAGUE N (형 2026-12-12: one agent per LEAGUE); None = every LEAGUE
VER = "2026-12-13b"
_LOG = []       # what this agent printed since its last report: it goes to the hub with the next one (V1 AGENT tab)
_print = print


def print(*args, **kw):                      # noqa: A001 - every line also goes to the hub
    _print(*args, **kw)
    line = " ".join(str(x) for x in args).strip()
    if line:
        _LOG.append(time.strftime("%H:%M:%S ") + line[:300])
        del _LOG[:-200]


def _send(server, token, payload):
    import urllib.request
    req = urllib.request.Request(server.rstrip("/") + "/api/fleet/web", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def push(server, token, payload):
    if _UNSENT and "launchDone" not in payload:
        send_done(server, token)              # results first: the hub takes a look without them as "the hand-out never arrived"
    payload = dict(payload, ver=VER, re=1)    # re: this agent answers every hand-out (and repeats the answer until it arrives)
    if LEAGUE:
        payload["league"] = LEAGUE
    sent = list(_LOG)
    if sent:
        payload["log"] = sent
    got = _send(server, token, payload)
    if sent and _LOG[:len(sent)] == sent:
        del _LOG[:len(sent)]                  # sent: not again (lines printed meanwhile stay)
    return got


def settle(page):
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1)


def is_mine(comp):
    """The Violet computer of this agent's LEAGUE: named by its number ("7" or "07")."""
    n = str(comp.get("name") or "").strip()
    return bool(LEAGUE) and n.isdigit() and int(n) == LEAGUE


def read_all(page, base, include_offline=False):
    """Online state comes from the home page. The profile list is the same account-wide on every computer, so ONE computer page is
    enough: stop as soon as a page shows all profiles the tab says exist (a computer on which a profile is running may show one less)."""
    _HOME.clear()
    goto(page, base)
    settle(page)
    time.sleep(2)
    comps = read_computers(page)
    dump = {"readAt": int(time.time()), "computers": []}
    have_full = False
    for i, c in enumerate(comps):
        item = {k: v for k, v in c.items() if k != "href"}
        if (is_mine(c) if LEAGUE else (c["online"] or include_offline)) and not have_full:   # one LEAGUE: only its own computer (형 2026-12-12)
            try:
                open_computer(page, base, c, i)
                item.update(read_profiles(page))
                if LEAGUE and is_mine(c):
                    _HOME.update(url=page.url, online=bool(c["online"]), at=time.time())   # the browser stays here until the next read
                exp = item.get("expected")
                if item.get("profiles") and (exp is None or exp == len(item["profiles"])):
                    have_full = True
            except Exception as exc:
                item["error"] = str(exc)[:200]
        dump["computers"].append(item)
    return dump


def summarize(dump):
    for c in dump["computers"]:
        ps = c.get("profiles", [])
        if "profiles" not in c and not c.get("error"):
            print(f"컴퓨터 {c['name']}: {'온라인' if c['online'] else '오프라인'}  (프로필은 다른 컴퓨터에서 읽음 - 목록은 계정 공통)")
            continue
        if c.get("error"):
            print(f"컴퓨터 {c['name']}: 읽기 실패 - {c['error']}")
            continue
        exp = c.get("expected")
        warn = f"  ⚠ 화면에는 {exp}개인데 {len(ps)}개만 읽음" if exp is not None and exp != len(ps) else ""
        print(f"컴퓨터 {c['name']}: {'온라인' if c['online'] else '오프라인'}  프로필 {len(ps)}개" + (f"/{exp}" if exp is not None else "") + f"  밴 {sum(1 for x in ps if x['banned'])}개{warn}")


def tell(server, token, note, msg=""):
    """Tell the hub why nothing is read now ("login": the Violet login is gone, "read_fail": reading the site failed). It hands
    out no work for it (noTasks). Best effort: a hub that cannot be reached is not an error here."""
    if not server:
        return
    try:
        push(server, token, {"ask": True, "noTasks": True, "note": note, "msg": msg})
    except Exception:
        pass


def nap(a, token, page):
    """Wait a.loop seconds, but look at the dashboard every 2 s: a "refresh now" press ends the wait early, and a forced
    "launch now" press is carried out at once."""
    end = time.time() + a.loop
    while time.time() < end:
        time.sleep(2)                                 # 2 s (was 5): a Launch the hub hands out starts sooner
        try:
            res = push(a.server, token, {"ask": True})
        except Exception:
            continue
        if res.get("launch"):                         # sessions first, always
            print(time.strftime("%H:%M:%S"), "대시보드에서 바로 켜기 요청")
            if do_launches(page, a.url, res["launch"], a.launch, a.server, token) > 0:
                return True
        elif res.get("proxy"):
            print(time.strftime("%H:%M:%S"), f"대시보드에서 프록시 적용 {len(res['proxy'])}개 (타워가 못 하는 것)")
            done = do_proxies(page, a.url, res["proxy"], a.proxy)
            if done:
                try:
                    push(a.server, token, {"ask": True, "pxDone": done})
                except Exception as exc:
                    print("  결과 전송 실패:", exc)
        if res.get("readNow"):
            print(time.strftime("%H:%M:%S"), "대시보드에서 새로 읽기 요청")
            return False
    return False


def main():
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://game.violet.cx")
    ap.add_argument("--all", action="store_true", help="also open offline computers")
    ap.add_argument("--out", default="violet_dump.json")
    ap.add_argument("--server", default="", help="dashboard address, e.g. https://hcw.up.railway.app (token: --token or env DASH_TOKEN)")
    ap.add_argument("--token", default="")
    ap.add_argument("--headless", action="store_true", help="no visible window (never throttled, nothing to minimize); log in once without it first")
    ap.add_argument("--auto-headless", action="store_true", help="after the visible login succeeded, restart without a window")
    ap.add_argument("--launch", action="store_true", help="really press Launch for what the dashboard asks (without it: dry run, only prints)")
    ap.add_argument("--proxy", action="store_true", help="really change the proxies the dashboard asks for (프록시 적용) on the profile cards (without it: dry run)")
    ap.add_argument("--league", type=int, default=0, help="this agent's LEAGUE number: it gets only that LEAGUE's Launches (0 = every LEAGUE)")
    ap.add_argument("--loop", type=int, default=0, help="repeat every N seconds (needs --server); Ctrl+C to stop")
    a = ap.parse_args()
    global LEAGUE
    LEAGUE = a.league if 1 <= a.league <= 999 else None
    token = a.token or os.environ.get("DASH_TOKEN", "")
    if a.server and not token:
        print("--server에는 토큰이 필요합니다 (--token 값 또는 환경변수 DASH_TOKEN)."); return 2
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        def open_ctx(headless):
            # background throttling off (best effort); a minimized window is "hidden" to the site, so the page also always reports itself visible
            prefs = {"dom.min_background_timeout_value": 0, "dom.timeout.enable_budget_timer_throttling": False,
                     "dom.timeout.background_throttling_max_budget": -1, "widget.windows.window_occlusion_tracking.enabled": False}
            c = p.firefox.launch_persistent_context("firefox-profile", headless=headless, viewport={"width": 1500, "height": 950},
                                                    firefox_user_prefs=prefs)
            c.add_init_script(ALWAYS_VISIBLE)
            pg = c.pages[0] if c.pages else c.new_page()
            goto(pg, a.url)
            return c, pg
        ctx, page = open_ctx(a.headless)
        hidden = a.headless
        print("현재 주소:", page.url)
        if a.headless and not logged_in(page):
            print("헤드리스는 로그인 창이 없어요. --headless 없이 한 번 켜서 로그인한 뒤 다시 시도하세요."); ctx.close(); return 1
        if not a.headless:
            if not wait_login(page):
                print("로그인이 확인되지 않아 종료합니다."); ctx.close(); return 1
            if a.auto_headless:                         # logged in: the login is saved in the profile folder, so continue without a window
                print("로그인 확인 - 창을 닫고 백그라운드(창 없음)로 이어서 실행합니다...")
                ctx.close()
                ctx, page = open_ctx(True)
                hidden = True
                if not logged_in(page):
                    print("창 없이는 로그인이 유지되지 않았어요. 창을 다시 열어 계속합니다.")
                    ctx.close()
                    ctx, page = open_ctx(False)
                    hidden = False
                    if not wait_login(page):
                        print("로그인이 확인되지 않아 종료합니다."); ctx.close(); return 1
        fast, out_n = False, 0
        try:
            while True:
                try:
                    dump = read_all_retry(page, a.url, a.all)
                except Exception as exc:                     # one bad cycle must not end a --loop run
                    print(time.strftime("%H:%M:%S"), "읽기 실패:", str(exc).splitlines()[0][:200])
                    if not (a.server and a.loop):
                        raise
                    tell(a.server, token, "read_fail", str(exc).splitlines()[0][:120])   # the hub shows why nothing starts
                    time.sleep(a.loop)
                    continue
                if not dump["computers"] and not logged_in(page):
                    # 형 2026-12-13: this showed up for a moment on one PC while the other LEAGUEs read fine. One empty look is not
                    # a lost login (the home page can come up late or empty once): look again a few times before saying so, and
                    # say what the page showed, so the next time it is clear which of the two it was.
                    out_n += 1
                    if out_n < 3:
                        print(time.strftime("%H:%M:%S"), f"컴퓨터 목록이 안 보여요 ({out_n}번째). 다시 볼게요. 화면: {seen(page)}")
                        time.sleep(5 * out_n)
                        continue
                else:
                    out_n = 0
                if not dump["computers"] and not logged_in(page) and hidden and not a.headless:
                    # the site lost the login without a window (seen 2026-12-08): back to a visible window, it stays there from now on
                    print(time.strftime("%H:%M:%S"), "창 없이 로그인이 풀렸어요. 창을 다시 열어 그대로 계속합니다 (숨기지 않음).")
                    ctx.close()
                    ctx, page = open_ctx(False)
                    hidden = False
                    tell(a.server, token, "login")
                    while not logged_in(page) and not wait_login(page):      # never give up: the agent stays, the login is all it needs
                        print(time.strftime("%H:%M:%S"), "아직 로그인이 안 됐어요. Firefox 창에서 Violet에 로그인해 주세요.")
                        tell(a.server, token, "login")
                    continue
                if not dump["computers"] and not logged_in(page):
                    print(time.strftime("%H:%M:%S"), f"Violet 로그인이 풀렸어요. Firefox 창에서 다시 로그인하면 바로 이어서 해요. 화면: {seen(page)}")
                    if not (a.server and a.loop):
                        break
                    tell(a.server, token, "login")             # 현황: "Violet 로그인 풀림" instead of only "not read"
                    time.sleep(max(a.loop, 30))
                    continue
                with open(a.out, "w", encoding="utf-8") as f:
                    json.dump(dump, f, ensure_ascii=False, indent=1)
                print(time.strftime("%H:%M:%S"), "읽기 완료"); summarize(dump)
                if a.server:
                    try:
                        res = push(a.server, token, build_payload(dump))
                        print("  서버 반영:", {k: v for k, v in res.items() if k != "launch"})
                        if res.get("launch"):
                            fast = do_launches(page, a.url, res["launch"], a.launch, a.server, token) > 0
                        if res.get("proxy") and not res.get("launch"):
                            done = do_proxies(page, a.url, res["proxy"], a.proxy)
                            if done:
                                push(a.server, token, {"ask": True, "pxDone": done})
                    except Exception as exc:
                        print("  서버 전송 실패:", exc)
                if not (a.server and a.loop):
                    break
                if fast:                                     # just pressed Launch: look again soon so the dashboard sees "Active on" quickly
                    fast = False
                    time.sleep(3)
                else:
                    fast = nap(a, token, page)
        except KeyboardInterrupt:
            print("중지합니다.")
        ctx.close()
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except BaseException:                       # a crash must stay on screen: print it and wait, never just close the window
        import traceback
        traceback.print_exc()
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\n끝났습니다. 위 내용을 확인하고 Enter를 누르면 창이 닫힙니다...")
        except (EOFError, KeyboardInterrupt):
            pass
    sys.exit(code)
