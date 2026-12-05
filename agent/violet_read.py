"""violet_read.py - STAGE 1: read-only look at the Violet web panel (computers, profiles, ban notices).

What it does:  opens Firefox (its own saved browser profile in ./firefox-profile), waits until YOU have logged in,
then reads what the pages show: the computer list (online / offline) and, for each online computer, its profile cards
(name, masked e-mail, badges, ban text). It writes violet_dump.json and prints a summary.
What it does NOT do:  it never types anything, never clicks Launch, never touches passwords. The only clicks are
the "열기" (open) links to look at a computer page. Nothing is sent anywhere.

Needs:  pip install playwright   and   python -m playwright install firefox
Run:    python violet_read.py            (add --url, --all for offline computers too)
"""
import argparse
import json
import re
import sys
import time

EMAIL = re.compile(r"[A-Za-z0-9._-]+\*{2,}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PROXY = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}(?!\d)")
SLOTS = re.compile(r"세션 슬롯\s*(\d+)개\s*중\s*(\d+)개")

# Find the "card" of every button whose text is `label`: climb to the biggest ancestor that still contains
# exactly one such button. Text-based on purpose: layouts may differ per computer, the words do not.
JS_CARDS = """(label) => {
  const isBtn = (x) => (x.innerText || '').trim() === label;
  const all = [...document.querySelectorAll('button, a, [role=button]')].filter(isBtn);
  return all.map((b) => {
    let el = b;
    while (el.parentElement && [...el.parentElement.querySelectorAll('button, a, [role=button]')].filter(isBtn).length === 1) el = el.parentElement;
    return el.innerText;
  });
}"""


def lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def parse_computer(text):
    ls = lines(text)
    name = ls[0] if ls else ""
    online = any(l == "온라인" for l in ls) and not any(l == "오프라인" for l in ls)
    last = next((l for l in ls if l.startswith("마지막 접속")), "")
    return {"name": name, "online": online, "lastSeen": last}


def parse_profile(text):
    ls = lines(text)
    name = ls[0] if ls else ""
    em = EMAIL.search(" ".join(ls[1:]))
    email = em.group(0) if em else ""
    if email:                                              # the e-mail may be glued to the chips next to it
        ls = [ls[0]] + [l.replace(email, " ") for l in ls[1:]]
    ban, in_ban = [], False
    for l in ls:
        if l.startswith("보고된 정지") or ("blocked" in l.lower() and not ban):
            in_ban = True
        if in_ban:
            ban.append(l)
            if l.startswith("보고 시각"):
                in_ban = False
    skip = {name, "실행", "수정", "삭제", "수정삭제실행"} | set(ban)
    rest = " ".join(l for l in ls if l not in skip)        # chips may arrive as separate lines or on one line
    m = PROXY.search(rest)
    badges = [t for t in re.split(r"\s+", PROXY.sub(" ", rest)) if t]
    return {"name": name, "email": email, "banned": bool(ban), "ban": " ".join(ban),
            "auto": "Auto" in rest, "pcBadge": (re.search(r"\d+에서", rest) or [""])[0],
            "proxy": m.group(0) if m else "", "badges": badges}


def read_computers(page):
    return [parse_computer(t) for t in page.evaluate(JS_CARDS, "열기")]


def read_profiles(page):
    body = page.inner_text("body")
    m = SLOTS.search(body)
    notes = [l for l in lines(body) if "설정되지 않았" in l or "오프라인" in l and "컴퓨터" in l]
    return {"slots": {"total": int(m.group(1)), "used": int(m.group(2))} if m else None, "notes": notes,
            "profiles": [parse_profile(t) for t in page.evaluate(JS_CARDS, "실행")]}


def wait_login(page, minutes=10):
    print("Firefox가 열렸습니다. Violet에 로그인해 주세요 (비밀번호는 이 프로그램이 다루지 않습니다)...")
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            if "내 컴퓨터" in page.inner_text("body"):
                return True
        except Exception:
            pass
        time.sleep(1.5)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://game.violet.cx")
    ap.add_argument("--all", action="store_true", help="also open offline computers")
    ap.add_argument("--out", default="violet_dump.json")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context("firefox-profile", headless=False, viewport={"width": 1500, "height": 950})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(a.url)
        if not wait_login(page):
            print("로그인이 확인되지 않아 종료합니다."); ctx.close(); return 1
        time.sleep(2)
        comps = read_computers(page)
        dump = {"readAt": int(time.time()), "computers": []}
        for i, c in enumerate(comps):
            item = dict(c)
            if c["online"] or a.all:
                page.goto(a.url); page.wait_for_selector("text=내 컴퓨터"); time.sleep(1)
                page.locator("button:text-is('열기'), a:text-is('열기')").nth(i).click()
                page.wait_for_selector("text=프로필", timeout=20000); time.sleep(2)
                item.update(read_profiles(page))
            dump["computers"].append(item)
        ctx.close()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(dump, f, ensure_ascii=False, indent=1)
    for c in dump["computers"]:
        ps = c.get("profiles", [])
        print(f"컴퓨터 {c['name']}: {'온라인' if c['online'] else '오프라인'}  프로필 {len(ps)}개  밴 {sum(1 for x in ps if x['banned'])}개")
    print("저장:", a.out, "(마스킹된 이메일과 프로필 이름만 들어 있습니다)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
