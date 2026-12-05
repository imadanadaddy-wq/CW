"""Parser test against a mock that copies the real pages' wording. Run: python3 agent/test_parse.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import violet_read as v
from playwright.sync_api import sync_playwright

HOME = """<body><h1>컴퓨터</h1><div><div><b>내 게임</b><button>요금제 관리</button></div>
<h3>내 컴퓨터</h3><div class=grid>
<div class=card><div>2</div><span>온라인</span><div>CPU 1%</div><div>실행 중인 항목 없음</div><button>열기</button></div>
<div class=card><div>1</div><span>오프라인</span><div>마지막 접속 12월 5일 오후 11:02</div><button>열기</button></div></div></div></body>"""
def card(name, email, extra=""):
    return f"<div class=card><div>{name}</div><small>{email}</small>{extra}<div><button>수정</button><button>삭제</button><button>▷ 실행</button></div></div>"
BAN = "<p>보고된 정지 종료: 2026-12-04 09:28:00 UTC (재확인 안 됨) · Game account blocked (reason 2) (2)</p><p>This account has been blocked for being involved in botting activities.</p><p>보고 시각: 2026-12-03 21:27:52 UTC</p>"
PAGE = ("<body><h2>2</h2><span>온라인</span><p>세션 슬롯 207개 중 0개 사용 중 · 한 번에 10개씩</p><div>프로필 32</div>"
        "<div>KMS 게임 경로가 설정되지 않았습니다.</div><div class=grid>"
        + card("타워", "kin***@yahoo.com", "<span>안정</span><span>200.203.5.165:5432</span>")
        + card("2", "koc***@outlook.kr", "<span>안정</span><span>Auto</span><span>2에서</span><span>200.203.7.194:5432</span>")
        + card("2-1", "eun***@naver.com", BAN + "<span>안정</span>")
        + "</div></body>")
PAGE = PAGE.replace("▷ 실행", "실행")  # buttons carry the bare label, like the site

with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page()
    pg.set_content(HOME)
    comps = v.read_computers(pg)
    assert comps == [{"name": "2", "online": True, "lastSeen": ""}, {"name": "1", "online": False, "lastSeen": "마지막 접속 12월 5일 오후 11:02"}], comps
    pg.set_content(PAGE)
    r = v.read_profiles(pg)
    assert r["slots"] == {"total": 207, "used": 0}, r["slots"]
    ps = r["profiles"]
    assert [x["name"] for x in ps] == ["타워", "2", "2-1"], ps
    assert ps[0]["email"] == "kin***@yahoo.com" and ps[0]["proxy"] == "200.203.5.165:5432" and not ps[0]["banned"]
    assert ps[1]["auto"] and ps[1]["pcBadge"] == "2에서" and not ps[1]["banned"]
    assert ps[2]["banned"] and "blocked" in ps[2]["ban"] and "2026-12-03 21:27:52" in ps[2]["ban"], ps[2]
    assert any("KMS" in n for n in r["notes"]), r["notes"]
    b.close()
print("OK: parser reads computers, slots, profiles, proxy, Auto badge, ban text")
