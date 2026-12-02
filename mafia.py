# -*- coding: utf-8 -*-
"""S&B 마피아 — 바탕화면에 띄워 두고 동료들과 온라인으로 하는 마피아 게임.

연결: config.json 의 Supabase Realtime(Broadcast) 채널을 방 코드별로 쓴다 (먼작귀펫과 같은 방식).
진행: 방을 만든 사람(방장) PC가 사회자 역할 — 게임 엔진과 AI 플레이어가 방장 PC에서 돈다.
"""
import json
import math
import os
import queue
import random
import re
import secrets
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mafia_core as core  # noqa: E402
import desk as deskmod  # noqa: E402

VERSION = "4.0"
# 설정(닉네임·고유 ID·창 위치)은 PC마다 따로 — 게임 폴더를 압축해 나눠줘도 ID가 겹치지 않게
APPDIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SnBMafia")
SETTINGS = os.path.join(APPDIR, "settings.json")
ROLE_HIST = os.path.join(APPDIR, "role_history.json")    # 사람별 최근 직업 (방장 PC) — 시민만 계속 나오지 않게
STATS = os.path.join(APPDIR, "my_stats.json")             # 내 전적 (내 PC 에 저장 → 누가 방장이든 이어짐)
APP_NAME = "아기새 채팅방"                                 # 🐣 남이 볼 수 있는 곳(창 제목·작업 표시줄·시작 화면)에 쓰는 위장 이름
KBFILE = os.path.join(APPDIR, "kb.json")
ERRLOG = os.path.join(APPDIR, "error.log")


def log_error(where, exc=None):
    """화면에 안 보이는 오류를 %APPDATA%\\SnBMafia\\error.log 에 남김 (문제 찾기용, 최근 것만)."""
    import traceback
    try:
        txt = "".join(traceback.format_exception(*exc)) if exc else traceback.format_exc()
        os.makedirs(APPDIR, exist_ok=True)
        old = ""
        if os.path.exists(ERRLOG):
            with open(ERRLOG, encoding="utf-8", errors="ignore") as f:
                old = f.read()[-60000:]
        with open(ERRLOG, "w", encoding="utf-8") as f:
            f.write(old + f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] v{VERSION} {where}\n{txt}")
    except Exception:
        pass                   # 📚 AI 지식 베이스 (게임 전반 교훈, 방장 PC)
LOGDIR = os.path.join(APPDIR, "logs")                     # 판별 채팅 기록 · 이상한 말 표시
OLD_SETTINGS = os.path.join(HERE, "settings.json")


def build_no():
    """자동 업데이트 버전 번호 (version.json). 없으면 0."""
    try:
        with open(os.path.join(HERE, "version.json"), encoding="utf-8") as f:
            return int(json.load(f).get("version", 0))
    except Exception:
        return 0


BUILD = build_no()


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


# ---------------------------------------------------------------- 연결 (먼작귀펫 Net 과 같은 프로토콜)

def ws_url(url, key):
    if url.startswith(("ws://", "wss://")):
        return url
    host = url.replace("https://", "").replace("http://", "").rstrip("/")
    return f"wss://{host}/realtime/v1/websocket?apikey={key}&vsn=1.0.0"


class Net:
    """Supabase Realtime Broadcast 채널 하나. 받은 메시지는 q 로, 끊기면 3초 뒤 다시 연결."""

    def __init__(self, url, key, room):
        self.url, self.topic = ws_url(url, key), "realtime:mafia-" + room
        self.q, self.ws, self.ready, self.alive, self.ref = queue.Queue(), None, False, True, 0
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import websocket
        while self.alive:
            self.ws = websocket.WebSocketApp(self.url, on_open=self._open, on_message=self._msg,
                                             on_error=lambda ws, e: self.q.put(("error", str(e))))
            self.ws.run_forever()
            self.ready = False
            if self.alive:
                self.q.put(("error", "연결 끊김 — 다시 연결 중"))
                time.sleep(3)

    def _raw(self, topic, event, payload):
        with self.lock:
            self.ref += 1
            self.ws.send(json.dumps({"topic": topic, "event": event, "payload": payload,
                                     "ref": str(self.ref), "join_ref": "1"}))

    def _open(self, ws):
        self.ref = 0
        self._raw(self.topic, "phx_join", {"config": {"broadcast": {"ack": False, "self": False},
                                                       "presence": {"enabled": False}, "private": False}})

    def _msg(self, ws, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            return
        if m.get("topic") != self.topic:
            return
        p = m.get("payload") or {}
        ev = m.get("event")
        if ev == "phx_reply" and m.get("ref") == "1":
            self.ready = p.get("status") == "ok"
            self.q.put(("open", None) if self.ready else ("error", str(p.get("response"))))
        elif ev == "broadcast" and isinstance(p.get("payload"), dict):
            self.q.put(("msg", p["payload"]))
        elif ev in ("phx_error", "phx_close"):
            self.ready = False
            self.q.put(("error", ev))

    def send(self, msg):
        if self.ready:
            try:
                self._raw(self.topic, "broadcast", {"type": "broadcast", "event": "m", "payload": msg})
            except Exception:
                pass

    def heartbeat(self):
        try:
            self.ws and self.ws.sock and self.ws.sock.connected and self._raw("phoenix", "heartbeat", {})
        except Exception:
            pass

    def close(self):
        self.alive = False
        try:
            self.ws and self.ws.close()
        except Exception:
            pass


class Solo:
    """혼자 연습 (AI 들과만)."""
    def __init__(self):
        self.q, self.ready = queue.Queue(), True

    def send(self, msg):
        pass

    def heartbeat(self):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------- 방장 (사회자)

class Host:
    """대기실 인원 관리 + 게임 진행 + 플레이어별 화면 정보 방송."""

    def __init__(self, me, nick, net, stylist=None):
        self.me, self.net, self.stylist = me, net, stylist
        self.chars = deskmod.available_chars() or list(deskmod.ALL_CHARS)
        self.members = {me: dict(nick=nick, seen=time.time(), ch=core.pick_chars(1, self.chars)[0])}
        self.order = [me]
        self.total = 6
        self.off = set()                                   # 방장이 끈 직업
        self.game, self.gid = None, ""
        self.last_lobby, self.sent_ver, self.last_views = 0, -1, 0
        self.lobby_chat = []
        self.notices = []
        self.banmal = True                                 # AI 반말 허용
        self.bomb = True                                   # 💣 폭탄 이벤트
        self.test = {}                                     # config.json 테스트 플래그
        self.big_mode = "half"                             # config.json claude_big_mode: key / half / all
        self.diff = 4                                      # 방 난이도 1(쉬움) ~ 7(어려움)
        self.free_talk = True                              # config.json claude_free_talk: Claude 가 직접 말 만들기
        self.hist = read_json(ROLE_HIST, {})               # id → 최근 직업들
        self.logged = False

    def humans(self):
        out = []
        for m in self.order:                      # 같은 사람이 두 번 들어가지 않게 (나갔다 다시 들어온 경우)
            if m in self.members and m not in out:
                out.append(m)
        return out

    def drop(self, mid):
        self.members.pop(mid, None)
        if mid in self.order:
            self.order.remove(mid)
        self.last_lobby = 0

    def nick_of(self, mid):
        return self.members.get(mid, {}).get("nick", "?")

    def _unique(self, mid, nick):
        nick = (nick or "손님").strip()[:10] or "손님"
        taken = {v["nick"] for k, v in self.members.items() if k != mid}
        base, k = nick, 2
        while nick in taken:
            nick, k = f"{base}{k}", k + 1
        return nick

    def handle(self, m):
        t, mid = m.get("t"), m.get("id")
        if not mid or mid == self.me:
            return
        if t == "hi":
            if mid not in self.members and m.get("build") is not None and m.get("build") != BUILD:
                self.notices.append(f"🚨 {str(m.get('nick', '?'))[:10]}님은 버전이 달라요 (상대 v{m.get('build')} / 나 v{BUILD}). "
                                    "둘 다 껐다 켜면 최신으로 맞춰져요.")
            if mid not in self.members:
                used = {v.get("ch") for v in self.members.values()}
                self.members[mid] = dict(nick=self._unique(mid, m.get("nick")), seen=time.time(),
                                         ch=core.pick_chars(1, self.chars, used)[0])
                if mid not in self.order:
                    self.order.append(mid)
                self.last_lobby = 0
            self.members[mid]["seen"] = time.time()
            if m.get("tier") in core.TIER and self.members[mid].get("tier") != m.get("tier"):
                self.members[mid]["tier"] = m.get("tier")
                self.last_lobby = 0
            if isinstance(m.get("rec"), dict) and self.members[mid].get("rec") != m.get("rec"):
                self.members[mid]["rec"] = {k: int(v) for k, v in m["rec"].items() if isinstance(v, (int, float))}
                self.last_lobby = 0
            if "rdy" in m and not self.game:
                on = bool(m.get("rdy"))
                if self.members[mid].get("rdy") != on:
                    self.members[mid]["rdy"] = on
                    self.last_lobby = 0
        elif t == "bye":
            if self.game and mid in self.game.players:
                self.game.bomb_drop(mid)                   # 폭탄 든 채 나가면 가장 가까운 사람에게
            if mid in self.members and not (self.game and mid in self.game.players):
                self.drop(mid)
        elif t == "act" and self.game:
            self.act(mid, m.get("k"), m.get("target"), m.get("text"))
        elif t == "lchat" and mid in self.members:
            pass  # 대기실 채팅은 모두에게 직접 방송됨

    def act(self, pid, kind, target=None, text=None):
        g = self.game
        if not g:
            return
        if kind == "night":
            g.night_action(pid, target)
        elif kind == "vote":
            g.vote(pid, target)
        elif kind == "ready":
            g.set_ready(pid)
        elif kind == "extend":
            g.extend(pid, 20 if target == "+" else -20)
        elif kind == "seduce":
            g.seduce(pid, target)
        elif kind == "judge":
            g.judge_vote(pid, bool(target))
        elif kind == "say":
            g.say(pid, text, target if isinstance(target, list) else None)
        elif kind == "bomb_pass":
            g.bomb_pass(pid, target)
        elif kind == "spin":
            g.spin(pid)
        elif kind == "gpred":
            g.ghost_predict(pid, target)
        elif kind == "frag":
            g.take_frag(pid, target)
        elif kind == "whisper":
            g.whisper(pid, target, text)

    def waiting(self):
        """준비 안 한 사람 (방장 제외)."""
        return [h for h in self.humans() if h != self.me and not self.members[h].get("rdy")]

    def start(self):
        if self.waiting():
            return False
        hs = self.humans()
        total = max(self.total, len(hs), core.MIN_PLAYERS)
        mem = [dict(id=h, name=self.nick_of(h), ai=False, ch=self.members[h].get("ch"), tier=self.members[h].get("tier"))
               for h in hs]
        mem += core.ai_members(total - len(hs), {m["name"] for m in mem}, chars=self.chars,
                               used_chars={m["ch"] for m in mem}, diff=self.diff)
        random.shuffle(mem)
        self.gid = uuid.uuid4().hex[:8]
        self.game = core.Game(mem, now=time.time(), stylist=self.stylist, off=tuple(self.off),
                              banmal=self.banmal, history={h: self.hist.get(h, []) for h in hs},
                              bomb=self.bomb, test=self.test, diff=self.diff)
        self.game.big_mode = "key" if self.diff <= 2 else ("all" if self.diff >= 6 else self.big_mode)   # 어려움은 전부 Sonnet
        self.game.free_talk = self.free_talk
        self.game.kb = core.KB(KBFILE)                    # 📚 지난 판들 교훈 (판마다 최신으로 다시 읽음)
        self.game.lesson_writer = getattr(self, "lesson_writer", None)
        self._bo_told = False
        self.logged = False
        self.sent_ver = -1
        self.last_lobby = 0
        for h in hs:                                   # 다음 판은 다시 준비부터
            self.members[h]["rdy"] = False
        return True

    def save_game(self):
        """게임이 끝나면: 사람별 직업 기록 + 판 로그 저장 (방장 PC)."""
        g = self.game
        if not g or self.logged:
            return
        self.logged = True
        for p in g.players.values():
            if not p.ai:
                self.hist[p.id] = (self.hist.get(p.id, []) + [p.role])[-6:]
        write_json(ROLE_HIST, self.hist)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        write_json(os.path.join(LOGDIR, f"game_{stamp}_{self.gid}.json"), dict(
            gid=self.gid, when=stamp, winner=g.winner, build=BUILD,
            players=[dict(name=p.name, ai=p.ai, role=p.role, persona=p.persona) for p in g.players.values()],
            chat=[dict(n=m["n"], k=m["k"], sc=m["sc"], x=m["x"]) for m in g.chat],
            ai=g.ai_log, big_mode=g.big_mode, usage=g.usage))

    def back_to_lobby(self):
        self.game, self.gid = None, ""
        self.last_lobby = 0

    def lobby_msg(self):
        return dict(t="lobby", host=self.me, gid=self.gid, started=bool(self.game), total=self.total, build=BUILD,
                    members=[dict(id=h, nick=self.nick_of(h), ch=self.members[h].get("ch"), tier=self.members[h].get("tier"),
                                 rec=self.members[h].get("rec"), rdy=h == self.me or bool(self.members[h].get("rdy"))) for h in self.humans()],
                    diff=self.diff,
                    plan=core.plan_text(max(self.total, len(self.humans()), core.MIN_PLAYERS), self.off),
                    off=sorted(self.off), banmal=self.banmal, bomb=self.bomb,
                    llm=bool(self.stylist))

    def tick(self, now):
        """→ 방장 화면에 쓸 (lobby, view)."""
        # 대기실에서 10초 넘게 소식 없는 사람 정리
        if not self.game:
            for mid in [k for k, v in self.members.items() if k != self.me and now - v["seen"] > 12]:
                self.drop(mid)
        if now - self.last_lobby > 2.0:
            self.last_lobby = now
            self.net.send(self.lobby_msg())
        g = self.game
        st = getattr(self.stylist, "status", "") if self.stylist else ""
        if st and st != getattr(self, "_llm_told", ""):
            self._llm_told = st
            self.notices.append("🤖 Claude 연결 OK — AI 가 상황을 보고 말해요." if st == "ok"
                                else f"🤖 Claude 연결 문제: {st} → 기본 대사로 진행해요. (시작 화면 맨 아래 '🤖 AI 대화'에서 키를 다시 넣어 주세요)")
        if g:
            b = g.bomb
            if b and b["holder"] in self.members and b["holder"] != self.me \
                    and now - self.members[b["holder"]].get("seen", now) > 9:
                g.bomb_drop(b["holder"])                   # 폭탄 든 사람 연결 끊김
            g.tick(now)
            if self.stylist and getattr(self.stylist, "big_off", False) and not getattr(self, "_bo_told", True):
                self._bo_told = True
                self.notices.append(f"🤖 Sonnet 을 못 써서 이번 판은 Haiku 로만 말해요 — {getattr(self.stylist, 'big_reason', '')}"
                                    " (config.json 의 claude_model_big 이름이나 키 권한을 확인해 주세요)")
            if g.phase == "end":
                if not self.logged and self.stylist:
                    self.notices.append(g.usage_line())       # 방장에게만: 이번 판 Sonnet/Haiku/기본 대사 횟수 + 예상 비용
                self.save_game()
            changed = g.version != self.sent_ver
            if changed or now - self.last_views > 2.5:
                self.sent_ver, self.last_views = g.version, now
                for h in self.humans():
                    if h != self.me and h in g.players:
                        self.net.send(dict(t="view", to=h, gid=self.gid, v=g.view(h, now)))
                if any(h not in g.players for h in self.humans()):
                    self.net.send(dict(t="view", to="*", gid=self.gid, v=g.view(None, now)))
        return self.lobby_msg(), (g.view(self.me, now) if g else None)


# ---------------------------------------------------------------- 화면

BG, PANEL, LINE, TXT, SUB = "#f4f5f9", "#ffffff", "#dde0e8", "#1f2330", "#6b7280"
ACCENT, RED, GOLD, NIGHT = "#3d7bfd", "#e5484d", "#b7791f", "#e3e6fb"
SOFT = "#e8ebf2"           # 보조 버튼 (밝은 회색, 글자는 진하게)
PHASE_TXT = {"intro": "🎲 직업 확인", "selfintro": "🙋 자기소개", "night": "🌙 밤", "morning": "🌅 아침", "day": "🌞 낮 토론",
             "vote": "🗳 투표", "defense": "🎤 최후 변론", "judge": "👍👎 찬반 투표", "verdict": "🔨 결과",
             "end": "🏁 게임 끝"}
PHASE_BG = {"night": NIGHT, "intro": "#ece6fb", "selfintro": "#e2f4e6", "morning": "#fdf0dc", "day": "#e2eefc",
            "vote": "#fce4e7", "defense": "#fde9d4", "judge": "#fce4e7", "verdict": "#fce4e7", "end": "#e1f5e7"}


class App:
    def __init__(self):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tk = tk
        self.cfg = read_json(os.path.join(HERE, "config.json"), {})
        self.st = read_json(SETTINGS, None)
        if self.st is None:                      # 옛 위치(게임 폴더)의 설정은 닉네임 등만 가져오고 ID는 새로
            self.st = {k: v for k, v in read_json(OLD_SETTINGS, {}).items() if k != "id"}
        self.root = tk.Tk()
        self.root.report_callback_exception = lambda *a: log_error("tk", a)
        self.root.title(APP_NAME)                          # 🐣 바깥에 보이는 이름은 위장 (작업 표시줄·창 제목)
        try:
            from PIL import ImageTk
            self._icon = [ImageTk.PhotoImage(deskmod.chick_icon(sz), master=self.root) for sz in (64, 32, 16)]
            self.root.iconphoto(True, *self._icon)
        except Exception:
            pass
        self.root.configure(bg=BG)
        try:
            self.S = max(1.0, self.root.winfo_fpixels("1i") / 96)
        except Exception:
            self.S = 1.0
        fams = set(tkfont.families())
        self.FF = next((f for f in ("맑은 고딕", "Malgun Gothic", "Noto Sans CJK KR", "NanumGothic") if f in fams), "TkDefaultFont")
        self.EF = "Segoe UI Emoji" if "Segoe UI Emoji" in fams else self.FF
        w, h = self.px(440), self.px(760)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = self.st.get("x", sw - w - self.px(24)), self.st.get("y", max(0, sh - h - self.px(70)))
        x, y = min(max(0, x), sw - 100), min(max(0, y), sh - 100)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(self.px(260), self.px(190))
        self.pinned = self.st.get("pin", True)
        self.root.attributes("-topmost", self.pinned)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.me = self.st.get("id") or uuid.uuid4().hex[:10]
        self.st["id"] = self.me
        self.net = self.host = None
        self.lobby, self.view, self.gid, self.last_seq = None, None, "", 0
        self.view_at, self.last_hi, self.last_hb, self.last_from_host = 0, 0, 0, 0
        self.my_ready = False
        self.status = ("", SUB)
        self.room = ""
        self.cells = []
        self.hover = None
        self._last_draw = None
        self.desk = deskmod.Desk(self.root, on_click=self.desk_click)
        self.desk.anchor = self.desk_anchor
        self.root.bind("<Configure>", self.on_resize, add="+")
        self._desk_key = None
        self.prev_phase, self.prev_alive = None, {}
        self._ev_seen, self._roul_t0 = 0, None
        self._stop_job = None
        self._rel = {}
        self.desk.refocus = self.refocus
        # 먼작귀펫처럼: 입력칸이 비었을 때 ← → 걷기 · Shift+← → 달리기 · ↑ 점프.
        # bind_all → 투명 창이 포커스를 잠깐 가져가도 키가 들어온다
        for d, k in ((-1, "Left"), (1, "Right")):
            self.root.bind_all(f"<KeyPress-{k}>", lambda e, d=d: self.key_walk(d, True, e))
            self.root.bind_all(f"<KeyRelease-{k}>", lambda e, d=d: self.key_walk(d, False, e))
        self.root.bind_all("<Control-m>", lambda e: (self.ctrl_m(), "break")[1])   # ─ 몰래모드 (몰래 모드) · 두 번 = 완전 숨김
        self.root.bind_all("<Control-M>", lambda e: (self.ctrl_m(), "break")[1])
        self._cm_t = 0.0
        self.root.bind_all("<F1>", lambda e: (self.open_keys(), "break")[1])   # ? 단축키 가이드
        self.card_hold, self.held = False, []
        self.mini = bool(self.st.get("mini"))               # 몰래모드로 끝냈으면 다음 방도 몰래모드로
        self.root.bind_all("<KeyPress-Up>", lambda e: self.key_jump())
        self.root.bind_all("<KeyPress-Down>", lambda e: self.key_down())
        self.root.bind_all("<KeyRelease-Up>", lambda e: self.desk.ghost_key("up", False))
        self.root.bind_all("<KeyRelease-Down>", lambda e: self.desk.ghost_key("down", False))
        self.desk.frag_cb = lambda fid: self.do_act("frag", fid)
        self.wmode = None                                 # 👻 속삭임 고르는 중: "sus" / "safe"
        self.build_start()
        self.root.after(200, self.loop)
        self.new_build = None
        self.root.after(5000, self.check_update)

    def check_update(self):
        """켜 둔 동안 20분마다 새 버전이 나왔는지 본다 (받는 건 다음에 켤 때)."""
        def run():
            try:
                import launcher
                base, man = launcher.remote_manifest(self.cfg)
                if man and int(man.get("version", 0)) > BUILD:
                    self.new_build = int(man["version"])
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
        self.root.after(20 * 60 * 1000, self.check_update)

    def px(self, v):
        return int(v * self.S)

    def f(self, size, bold=False):
        return (self.FF, size, "bold" if bold else "normal")

    # ------------------------------------------------ 시작 화면
    def clear(self):
        for w in self.root.winfo_children():
            w.destroy()

    def build_start(self):
        tk = self.tk
        self.clear()
        self.chat_fr = None
        fr = tk.Frame(self.root, bg=BG)
        fr.pack(fill="both", expand=True, padx=self.px(28), pady=self.px(26))
        try:
            from PIL import ImageTk
            self._logo = ImageTk.PhotoImage(deskmod.chick_icon(self.px(72)), master=self.root)
            tk.Label(fr, image=self._logo, bg=BG).pack(pady=(self.px(20), self.px(6)))
        except Exception:
            tk.Label(fr, text="🐣", bg=BG, fg=TXT, font=(self.EF, 40)).pack(pady=(self.px(20), 0))
        tk.Label(fr, text=APP_NAME, bg=BG, fg=TXT, font=self.f(22, True)).pack()
        tk.Label(fr, text="우리끼리 쓰는 작은 채팅방", bg=BG, fg=SUB, font=self.f(10)).pack(pady=(0, self.px(22)))

        def field(label, val):
            tk.Label(fr, text=label, bg=BG, fg=SUB, font=self.f(10), anchor="w").pack(fill="x")
            e = tk.Entry(fr, font=self.f(13), bg=PANEL, fg=TXT, insertbackground=TXT, relief="flat",
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
            e.insert(0, val)
            e.pack(fill="x", ipady=self.px(6), pady=(self.px(2), self.px(12)))
            return e
        self.e_nick = field("닉네임", self.st.get("nick", ""))
        self.e_room = field("방 코드 (참가할 때 입력 / 만들 때 비워두면 자동 생성)", self.st.get("room", ""))
        online = bool(self.cfg.get("url") and self.cfg.get("key"))
        self.btn(fr, "방 만들기 (내가 방장)", lambda: self.enter("host"), ACCENT, state=online).pack(fill="x", pady=self.px(3))
        self.btn(fr, "참가하기", lambda: self.enter("join"), SOFT, state=online).pack(fill="x", pady=self.px(3))
        self.btn(fr, "혼자 연습 (AI 들과만)", lambda: self.enter("solo"), SOFT).pack(fill="x", pady=self.px(3))
        if not online:
            tk.Label(fr, text="config.json 에 서버 정보가 없어 온라인은 꺼져 있어요.", bg=BG, fg=RED,
                     font=self.f(9)).pack(pady=self.px(6))
        key = self.api_key()
        llm = (f"🤖 AI 대화: Claude 켜짐 (키 …{key[-4:]})  ·  클릭해서 변경" if key
               else "🤖 AI 대화: 기본 대사  ·  클릭해서 Claude API 키 넣기 (방장만 필요)")
        lk = tk.Label(fr, text=llm, bg=BG, fg=GOLD if key else SUB, font=self.f(9), cursor="hand2")
        lk.pack(side="bottom", pady=(self.px(4), 0))
        lk.bind("<Button-1>", lambda e: self.ask_key())
        upd = os.environ.get("SNB_UPDATED")
        tk.Label(fr, text=(f"🌟 새 버전으로 업데이트됨 (v{BUILD})" if upd else f"v{VERSION} · 빌드 {BUILD}"),
                 bg=BG, fg=GOLD if upd else "#555b6e", font=self.f(9 if upd else 8)).pack(side="bottom")
        self.e_nick.focus_set()
        self.e_nick.bind("<Return>", lambda e: self.e_room.focus_set())

    def api_key(self):
        """Claude API 키 — 이 PC 설정(%APPDATA%)에만 저장. config.json 에 적어 둔 것도 읽음."""
        return core.clean_key(self.st.get("claude_api_key") or self.cfg.get("claude_api_key") or "")

    def ask_key(self):
        from tkinter import simpledialog
        k = simpledialog.askstring(
            "Claude API 키",
            "방장 PC에만 넣으면 AI 들이 Claude 로 대화해요.\n"
            "키는 이 PC 설정에만 저장되고, 게임 폴더를 공유해도 같이 가지 않아요.\n"
            "(console.anthropic.com → API Keys 에서 발급 · 비우고 확인하면 끔)",
            initialvalue=self.st.get("claude_api_key", ""), show="*", parent=self.root)
        if k is None:
            return
        k = core.clean_key(k)
        self.st["claude_api_key"] = k
        write_json(SETTINGS, self.st)
        if k:
            self.test_key_ui(k)
        nick, room = self.e_nick.get(), self.e_room.get()
        self.build_start()
        self.e_nick.delete(0, "end")
        self.e_nick.insert(0, nick)
        self.e_room.delete(0, "end")
        self.e_room.insert(0, room)

    def test_key_ui(self, k):
        """넣은 키로 바로 한 번 연결해 보고 결과를 알려줌."""
        from tkinter import messagebox
        res = {}

        def run():
            res["v"] = core.test_key(k, self.cfg.get("claude_model", "claude-haiku-5-5"))
        th = threading.Thread(target=run, daemon=True)
        th.start()

        def wait():
            if th.is_alive():
                self.root.after(150, wait)
                return
            ok, msg = res.get("v", (False, "확인 실패"))
            (messagebox.showinfo if ok else messagebox.showwarning)("Claude 연결 확인", msg, parent=self.root)
        self.root.after(150, wait)

    def btn(self, parent, text, cmd, color, state=True, small=False):
        tk = self.tk
        fg = TXT if color in (SOFT, PANEL, BG) else "white"
        b = tk.Button(parent, text=text, command=cmd, bg=color, fg=fg, activebackground=color,
                      activeforeground=fg, relief="flat", bd=0, cursor="hand2",
                      font=self.f(10 if small else 12, True), padx=self.px(10), pady=self.px(3 if small else 7),
                      state="normal" if state else "disabled", disabledforeground="#777")
        return b

    def enter(self, mode):
        nick = self.e_nick.get().strip()[:10]
        if not nick:
            self.e_nick.configure(highlightbackground=RED)
            return
        room = "".join(ch for ch in self.e_room.get().strip().upper() if ch.isalnum())[:12]
        if mode == "join" and not room:
            self.e_room.configure(highlightbackground=RED)
            return
        if mode == "host" and not room:
            room = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
        self.st.update(nick=nick, room=room if mode != "solo" else self.st.get("room", ""))
        write_json(SETTINGS, self.st)
        self.nick, self.mode = nick, mode
        self.room = room if mode != "solo" else "연습"
        if mode == "solo":
            self.net = Solo()
        else:
            self.net = Net(self.cfg["url"], self.cfg["key"], room)
        stylist = None
        if mode != "join" and self.api_key():
            stylist = core.make_claude_stylist(self.api_key(), self.cfg.get("claude_model", "claude-haiku-5-5"),
                                               self.cfg.get("claude_model_big", "claude-sonnet-5-5") or None)
        self.host = Host(self.me, nick, self.net, stylist) if mode != "join" else None
        if self.host:
            self.host.off = set(self.st.get("roles_off", [])) & set(core.OPTIONAL)
            self.host.banmal = self.st.get("banmal", True)
            self.host.bomb = self.st.get("bomb", True)
            self.host.diff = core.norm_diff(self.st.get("diff", 4))
            self.host.members[self.me]["tier"] = self.my_tier()
            self.host.members[self.me]["rec"] = self.my_rec()
            self.host.test = {k[5:]: v for k, v in self.cfg.items() if k.startswith("test_") and v}
            bm = str(self.cfg.get("claude_big_mode", "half")).lower()
            self.host.big_mode = bm if bm in ("key", "half", "all") else "half"
            self.host.free_talk = self.cfg.get("claude_free_talk", True) is not False
            if stylist:
                self.host.lesson_writer = core.make_lesson_writer(
                    self.api_key(), self.cfg.get("claude_model_big", "claude-sonnet-5-5") or "claude-haiku-5-5")
        if mode == "solo":
            self.host.total = 8
        self.lobby, self.view, self.gid, self.last_seq = None, None, "", 0
        self.lobby_lines = []
        self.last_from_host = time.time()
        self.status = ("연결 중…", GOLD) if mode != "solo" else ("혼자 연습", SUB)
        self.build_game()

    # ------------------------------------------------ 게임 화면
    def build_game(self):
        tk = self.tk
        self.clear()
        self._last_draw = None
        top = tk.Frame(self.root, bg=PANEL)
        top.pack(fill="x")
        # 위쪽 영역(방 정보·직업·목록·버튼)을 한 상자에 → 채팅창과의 경계를 손가락 따라 부드럽게 끌어 조절
        self.upper = tk.Frame(self.root, bg=BG)
        self.upper.pack(fill="x")
        self.upper_h = self.st.get("upper_h")
        self.l_phase = tk.Label(top, text="대기실", bg=PANEL, fg=TXT, font=self.f(15, True), anchor="w")
        self.l_phase.pack(side="left", padx=self.px(12), pady=self.px(8))
        self.b_mini = tk.Button(top, text="─", command=self.toggle_mini, bg=PANEL, fg=SUB, relief="flat", bd=0,
                                font=self.f(11, True), cursor="hand2", activebackground=PANEL)
        self.b_mini.pack(side="right", padx=(0, self.px(8)))
        tk.Button(top, text="?", command=self.open_keys, bg=PANEL, fg=SUB, relief="flat", bd=0, font=self.f(11, True),
                  cursor="hand2", activebackground=PANEL).pack(side="right")
        self.l_timer = tk.Label(top, text="", bg=PANEL, fg=GOLD, font=self.f(15, True))
        self.l_timer.pack(side="right", padx=self.px(6))
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=self.px(10), pady=(self.px(6), 0))
        self.l_room = tk.Label(bar, text="", bg=BG, fg=SUB, font=self.f(9), anchor="w", cursor="hand2")
        self.l_room.pack(side="left")
        self.l_room.bind("<Button-1>", lambda e: self.copy_room())
        tk.Button(bar, text="나가기", command=self.leave, bg=BG, fg=SUB, relief="flat", bd=0, font=self.f(9),
                  cursor="hand2", activebackground=BG).pack(side="right")
        self.b_pin = tk.Button(bar, text="", command=self.toggle_pin, bg=BG, fg=SUB, relief="flat", bd=0,
                               font=self.f(9), cursor="hand2", activebackground=BG)
        self.b_pin.pack(side="right", padx=self.px(6))
        self.b_alpha = tk.Button(bar, text="", command=self.cycle_alpha, bg=BG, fg=SUB, relief="flat", bd=0,
                                 font=self.f(9), cursor="hand2", activebackground=BG)
        self.b_alpha.pack(side="right", padx=self.px(4))
        self.b_chars = tk.Button(bar, text="", command=self.cycle_chars, bg=BG, fg=SUB, relief="flat", bd=0,
                                 font=self.f(9), cursor="hand2", activebackground=BG)
        self.b_chars.pack(side="right", padx=self.px(4))
        tk.Button(bar, text="📋 직업판", command=self.open_board, bg=BG, fg=SUB, relief="flat", bd=0,
                  font=self.f(9), cursor="hand2", activebackground=BG).pack(side="right", padx=self.px(4))
        self.bar = bar
        self.toggle_pin(False)
        self.cycle_alpha(False)
        self.cycle_chars(False)

        self.role_fr = tk.Frame(self.root, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.role_fr.pack(fill="x", padx=self.px(10), pady=self.px(6))
        self.l_role = tk.Label(self.role_fr, text="", bg=PANEL, fg=TXT, font=self.f(12, True), anchor="w")
        self.l_role.pack(fill="x", padx=self.px(10), pady=(self.px(6), 0))
        self.l_desc = tk.Label(self.role_fr, text="", bg=PANEL, fg=SUB, font=self.f(9), anchor="w",
                               justify="left", wraplength=self.px(390))
        self.l_desc.pack(fill="x", padx=self.px(10), pady=(0, self.px(6)))

        self.cv = tk.Canvas(self.root, bg=BG, highlightthickness=0, height=self.px(200))
        self.cv.pack(fill="x", padx=self.px(6))
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<Configure>", lambda e: self.redraw(force=True))

        self.l_hint = tk.Label(self.root, text="", bg=BG, fg=GOLD, font=self.f(10, True), wraplength=self.px(410))
        self.l_hint.pack(fill="x", padx=self.px(10))
        self.act_fr = tk.Frame(self.root, bg=BG)
        self.act_fr.pack(fill="x", padx=self.px(10), pady=self.px(4))
        self._act_key = None

        # 입력칸을 먼저 아래에 고정 → 창이 작아도 채팅 기록 쪽만 줄어든다
        self.l_chat = tk.Label(self.root, text="", bg=BG, fg=SUB, font=self.f(9), anchor="w")
        self.l_chat.pack(side="bottom", fill="x", padx=self.px(12), pady=(0, self.px(6)))
        inp = tk.Frame(self.root, bg=BG)
        inp.pack(side="bottom", fill="x", padx=self.px(10), pady=(self.px(8), self.px(2)))
        chat = tk.Frame(self.root, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        chat.pack(fill="both", expand=True, padx=self.px(10), pady=(self.px(2), 0))
        self.chat_fr, self.top_fr = chat, top
        # ━ 끌어서 채팅창 크기 조절: 위로 끌면 위쪽(직업 설명·목록)이 접히며 채팅창이 커짐, 아래로 끌면 반대. 더블클릭 = 자동
        self.grip = tk.Frame(self.root, bg=BG, height=self.px(9), cursor="sb_v_double_arrow")
        gl = tk.Frame(self.grip, bg="#c9ceda", height=self.px(3), width=self.px(46), cursor="sb_v_double_arrow")
        gl.place(relx=.5, rely=.5, anchor="center")
        for w_ in (self.grip, gl):
            w_.bind("<ButtonPress-1>", self.grip_start)
            w_.bind("<B1-Motion>", self.grip_move)
            w_.bind("<ButtonRelease-1>", self.grip_end)
            w_.bind("<Double-Button-1>", lambda e: self.set_user_mode(None))
        self.grip.pack(fill="x", padx=self.px(10), before=chat)
        self.txt = tk.Text(chat, bg=PANEL, fg=TXT, font=self.f(10), relief="flat", wrap="char", height=4,
                           padx=self.px(8), pady=self.px(6), state="disabled", cursor="arrow", spacing1=self.px(2))
        sb = tk.Scrollbar(chat, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.tag_configure("sys", foreground="#4a5bd4")
        self.txt.tag_configure("priv", foreground=GOLD)
        self.txt.tag_configure("mafia", foreground="#d33b45")
        self.txt.tag_configure("dead", foreground="#8a8f9c")
        self.txt.tag_configure("me", foreground="#2457c5")
        self.txt.tag_configure("name", font=self.f(10, True))
        self.txt.tag_configure("sysc", justify="center", foreground="#5b6478", font=self.f(9), spacing1=self.px(7),
                               spacing3=self.px(5))
        self.txt.tag_configure("privl", foreground=GOLD, font=self.f(9, True), spacing1=self.px(4), spacing3=self.px(3))
        self.txt.tag_configure("head", font=self.f(9, True), spacing1=self.px(8))
        self.txt.tag_configure("body", lmargin1=self.px(14), lmargin2=self.px(14), rmargin=self.px(4), spacing1=self.px(1),
                               spacing3=self.px(2))
        self.txt.tag_configure("mine", justify="right", lmargin1=self.px(14), lmargin2=self.px(14), rmargin=self.px(4),
                               spacing1=self.px(7), spacing3=self.px(3))
        self.txt.tag_configure("minebg", foreground="#2457c5", font=self.f(10, True))   # 배경(형광펜) 없이 글자색만
        self.txt.tag_configure("nbg", foreground="#1f2330")
        self.txt.tag_configure("flag", background="#fff1c2")
        self.txt.tag_configure("reply", foreground="#7b8292", font=self.f(8), spacing1=self.px(1))
        self.unread = 0
        self.b_jump = tk.Button(chat, text="↓", command=self.jump_bottom, bg="#2b3245", fg="white", relief="flat", bd=0,
                                font=self.f(9, True), cursor="hand2", activebackground="#3b4560", activeforeground="white",
                                padx=self.px(10), pady=self.px(3))

        def _ys(a, b_, sb=sb):
            sb.set(a, b_)
            self.root.after_idle(self.update_jump)
        self.txt.configure(yscrollcommand=_ys)
        self.txt.bind("<Double-Button-1>", self.flag_line)
        self.txt.bind("<Button-3>", self.reply_menu)              # 우클릭 → └ 답장
        self.txt.bind("<Button-2>", self.reply_menu)              # (맥 트랙패드)
        for txt, d in (("◀", -1), ("▶", 1)):
            b = self.btn(inp, txt, None, SOFT, small=True)
            b.configure(command=lambda: None, padx=self.px(6))
            b.bind("<ButtonPress-1>", lambda e, d=d: self.desk.walk(d))
            b.bind("<ButtonRelease-1>", lambda e: self.desk.stop())
            b.pack(side="left", padx=(0, self.px(3)))
        bj = self.btn(inp, "▲", lambda: self.key_jump(force=True), SOFT, small=True)
        bj.configure(padx=self.px(6))
        bj.pack(side="left", padx=(0, self.px(3)))
        bp = self.btn(inp, "▼", lambda: self.bomb_pass_ui(), SOFT, small=True)   # 💣 건네기
        bp.configure(padx=self.px(6))
        bp.pack(side="left", padx=(0, self.px(6)))
        self.inp_fr = inp
        self.reply_bar = tk.Frame(self.root, bg="#eef1fb")
        self.l_reply = tk.Label(self.reply_bar, text="", bg="#eef1fb", fg="#4a5bd4", font=self.f(9, True), anchor="w")
        self.l_reply.pack(side="left", fill="x", expand=True, padx=(self.px(10), 0), pady=self.px(2))
        tk.Button(self.reply_bar, text="X", command=lambda: self.set_reply(None), bg="#eef1fb", fg=SUB, relief="flat",
                  bd=0, font=self.f(9, True), cursor="hand2").pack(side="right", padx=self.px(8))
        self.reply_to = None
        self.inp_move = [b_ for b_ in inp.winfo_children()]          # ◀ ▶ ▲ ▼ (몰래모드 모드에선 숨김)
        self.e_chat = tk.Entry(inp, font=self.f(11), bg=PANEL, fg=TXT, insertbackground=TXT, relief="flat",
                               highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
        self.e_chat.pack(side="left", fill="x", expand=True, ipady=self.px(5))
        self.e_chat.bind("<Return>", lambda e: (self.root.after(60, self.send_chat), "break")[1])   # 한글 조합이 끝난 뒤 보냄
        # (스페이스 점프는 뺌: 한글 조합 중 스페이스를 가로채 글자가 사라지는 문제) — 점프는 ↑ 키
        self.b_send = self.btn(inp, "전송", self.send_chat, ACCENT, small=True)
        self.b_send.pack(side="right", padx=(self.px(6), 0))
        self._chat_mode = None
        self.e_chat.focus_set()
        self.update_room_label()
        self.size_mode = None
        self.apply_size(self.size_for_height())
        if self.mini:                                        # 몰래모드 상태로 방에 들어오면 그대로 유지
            self.mini = False
            self.toggle_mini()

    # ------------------------------------------------ ─ 몰래모드 (몰래 모드): 채팅창만 작게, 캐릭터·연출 모두 숨김
    def toggle_mini(self):
        if not getattr(self, "chat_fr", None) or not self.chat_fr.winfo_exists():
            return
        self.mini = not self.mini
        self.desk.muted = self.mini
        self._desk_key = None
        if self.mini:
            self._geo_full = (self.root.winfo_width(), self.root.winfo_height())
            for b_ in self.inp_move:
                b_.pack_forget()
            for w_ in ("cardwin",):
                o = getattr(self, w_, None)
                if o is not None and o.winfo_exists():
                    o.destroy()
            x, y = self.root.winfo_x(), self.root.winfo_y()
            fw = self._geo_full[0]
            w, h = self.px(320), self.px(280)
            self.root.geometry(f"{w}x{h}+{x + max(0, fw - w)}+{y}")
            self.b_mini.configure(text="□")
            self.size_mode = None
            self.apply_size("chat")
        else:
            for b_ in self.inp_move:
                b_.pack(side="left", padx=(0, self.px(3)), before=self.e_chat)
            w, h = getattr(self, "_geo_full", (self.px(440), self.px(760)))
            x, y = self.root.winfo_x(), self.root.winfo_y()
            self.root.geometry(f"{w}x{h}+{max(0, x - (w - self.root.winfo_width()))}+{y}")
            self.b_mini.configure(text="─")
            self.size_mode = None
            self.root.update_idletasks()
            self.apply_size(self.size_for_height())
        self.st["mini"] = self.mini
        self._chat_mode = None
        self._act_key = None
        self.sync_desk()
        self.redraw(True)
        self.root.after(60, self.keep_on_screen)
        self.root.after(150, self.jump_bottom)


    def keep_on_screen(self):
        """창 제목줄이 화면 밖으로 나가 옮길 수도 없게 되는 것 방지 → 지금 모니터 작업 영역 안으로."""
        try:
            self.root.update_idletasks()
            M = deskmod.MON
            wa = deskmod.work_area_of(self.root) or (M["x"], M["y"], M["w"] or self.root.winfo_screenwidth(),
                                                     (M["h"] or self.root.winfo_screenheight()) - 48)
            wx, wy, ww, wh = wa
            x, y = self.root.winfo_x(), self.root.winfo_y()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            h2 = min(h, wh - 40)                               # 제목줄(약 30px)까지 들어가게
            nx = min(max(x, wx), wx + ww - min(w, ww))
            ny = min(max(y, wy), wy + wh - h2 - 32)
            ny = max(ny, wy)
            if (nx, ny, h2) != (x, y, h):
                self.root.geometry(f"{w}x{h2}+{nx}+{ny}")
        except Exception:
            pass

    def ctrl_m(self):
        """Ctrl+M 한 번 = 몰래모드 켜기/끄기 · 빠르게 두 번 = 창을 완전히 내림 (작업 표시줄로).
        한 번 눌렀을 땐 0.35초 기다려 보고 두 번째가 없을 때만 몰래모드를 바꿈 → 두 번 누를 때 창이 커졌다 작아지는 깜빡임 없음."""
        now = time.time()
        if now < getattr(self, "_cm_block", 0):
            return
        pend = getattr(self, "_cm_job", None)
        if pend is not None:                                  # 두 번째 눌림
            self.root.after_cancel(pend)
            self._cm_job = None
            if not self.mini:
                self.toggle_mini()
            self.hide_all()
            return

        def single():
            self._cm_job = None
            self.toggle_mini()
        self._cm_job = self.root.after(350, single)

    def hide_all(self):
        """🙈 완전 숨김: 창을 작업 표시줄로 내림 (몰래모드 상태 유지 → 캐릭터·연출도 없음).
        되돌리기: 작업 표시줄 아이콘 클릭, 또는 Ctrl+M (Windows)."""
        self.desk.muted = True
        for w_ in ("cardwin", "profwin", "popup"):
            o = getattr(self, w_, None)
            try:
                if o is not None and o.winfo_exists():
                    o.destroy()
            except Exception:
                pass
        try:
            self.root.iconify()
        except Exception:
            self.root.withdraw()
        self._hidden = True
        self._cm_armed = False                                # 지금 누르고 있는 Ctrl+M 을 먼저 뗄 때까지 무시
        self.root.after(150, self._watch_hidden)

    def _watch_hidden(self):
        """숨긴 동안: Ctrl+M 을 누르면(포커스가 없어도) 다시 띄움 — Windows 만."""
        if not getattr(self, "_hidden", False):
            return
        if self.root.state() == "normal":                     # 작업 표시줄에서 눌러 다시 열었음
            self._hidden = False
            return
        if sys.platform == "win32":
            try:
                import ctypes
                ks = ctypes.windll.user32.GetAsyncKeyState
                down = bool(ks(0x11) & 0x8000 and ks(0x4D) & 0x8000)   # Ctrl + M
                if not down:
                    self._cm_armed = True                     # 한 번 손을 뗀 뒤에야 다시 열기 가능
                elif self._cm_armed:
                    self._hidden = False
                    self.root.deiconify()
                    self.root.lift()
                    self.root.focus_force()
                    self._cm_block = time.time() + .8         # 손 떼기 전 반복 입력으로 몰래모드가 풀리지 않게
                    return
            except Exception:
                pass
        self.root.after(120, self._watch_hidden)

    def mini_pick(self, w):
        """몰래모드 모드: 캐릭터를 못 누르니 이름 목록에서 고르기."""
        me = (self.view or {}).get("me") or {}
        ids = me.get("targets") or []
        names = {p["id"]: p["n"] for p in (self.view or {}).get("players", [])}
        m = self.tk.Menu(self.root, tearoff=0, font=self.f(10))
        for t in ids:
            m.add_command(label=names.get(t, t), command=lambda t=t: self.pick_target(t))
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            m.grab_release()

    # ------------------------------------------------ 반응형: 창 높이에 따라 자동으로 접힘
    SIZE_STEPS = ((660, "big"), (500, "small"), (360, "nolist"), (0, "chat"))

    def size_for_height(self):
        if getattr(self, "mini", False):
            return "chat"
        h = (self.root.winfo_height() if self.root.winfo_ismapped() else self.px(760)) / self.S
        auto = next(m for lim, m in self.SIZE_STEPS if h >= lim)
        return auto

    def upper_nat(self):
        """위쪽 영역의 원래(다 펼친) 높이."""
        tot = 0
        for w in self.upper.pack_slaves():
            pd = w.pack_info().get("pady", 0)
            if isinstance(pd, (tuple, list)):
                pd = sum(int(float(x)) for x in pd)
            elif isinstance(pd, str):
                pts = pd.split()
                pd = sum(int(float(x)) for x in pts) if len(pts) > 1 else int(float(pts[0] or 0)) * 2
            else:
                pd = int(pd) * 2
            tot += w.winfo_reqheight() + pd
        return tot

    def upper_min(self):
        """끝까지 남기는 것: 버튼 줄 + 안내 한 줄."""
        h = self.act_fr.winfo_reqheight() + self.px(10)
        if self.l_hint.winfo_manager():
            h += self.l_hint.winfo_reqheight()
        return h

    def set_upper(self, h, save=False):
        nat = self.upper_nat()
        if h is None or h >= nat - 1:
            self.upper_h = None
            self.upper.pack_propagate(True)
            self.upper.configure(height=0)
        else:
            self.upper_h = max(self.upper_min(), int(h))
            self.upper.pack_propagate(False)
            self.upper.configure(height=self.upper_h)
        if save:
            if self.upper_h is None:
                self.st.pop("upper_h", None)
            else:
                self.st["upper_h"] = self.upper_h
            write_json(SETTINGS, self.st)

    def grip_start(self, e):
        self._grip_y = e.y_root
        self._grip_h0 = self.upper.winfo_height()
        self._grip_nat = self.upper_nat()
        if getattr(self, "_anim", None):
            self.root.after_cancel(self._anim)
            self._anim = None

    def grip_move(self, e):
        """손가락(마우스)을 1:1 로 따라감 — 끊김 없이."""
        h = self._grip_h0 + (e.y_root - self._grip_y)
        h = max(self.upper_min(), min(self._grip_nat, h))
        if h >= self._grip_nat - 1:
            self.set_upper(None)
        else:
            self.upper_h = int(h)
            self.upper.pack_propagate(False)
            self.upper.configure(height=self.upper_h)

    def grip_end(self, e=None):
        h = self.upper.winfo_height()
        nat = self.upper_nat()
        if nat - h < self.px(24):                      # 거의 다 펼쳤으면 부드럽게 끝까지
            return self.animate_upper(nat, save=True)
        self.set_upper(h, save=True)

    def animate_upper(self, target, save=False, dur=.22):
        """ease-out 으로 스르륵."""
        if getattr(self, "_anim", None):
            self.root.after_cancel(self._anim)
        h0, t0 = self.upper.winfo_height(), time.time()
        nat = self.upper_nat()

        def step():
            a = min(1.0, (time.time() - t0) / dur)
            e = 1 - (1 - a) ** 3
            h = h0 + (target - h0) * e
            if a >= 1:
                self._anim = None
                self.set_upper(None if target >= nat - 1 else target, save=save)
                return
            self.upper.pack_propagate(False)
            self.upper.configure(height=int(h))
            self._anim = self.root.after(12, step)
        step()

    def set_user_mode(self, m):
        """더블클릭: 다 펼치기(자동)."""
        self.animate_upper(self.upper_nat(), save=True)

    def on_resize(self, e=None):
        if e is not None and e.widget is not self.root:
            return
        if getattr(self, "_rs_job", None):
            self.root.after_cancel(self._rs_job)
        self._rs_job = self.root.after(60, lambda: self.apply_size(self.size_for_height()))

    def apply_size(self, mode):
        """big: 설명+큰 목록 / small: 작은 목록 / nolist: 목록 숨김 / chat: 채팅만 (단계·시간 한 줄 + 채팅)."""
        if not getattr(self, "chat_fr", None) or mode == self.size_mode:
            return
        self.size_mode = mode
        for w in (self.bar, self.role_fr, self.cv, self.l_hint, self.act_fr):
            w.pack_forget()
        self.l_desc.pack_forget()
        big = mode == "big"
        self.l_phase.configure(font=self.f(15 if mode != "chat" else 11, True))
        self.l_timer.configure(font=self.f(15 if mode != "chat" else 11, True))
        self.l_phase.pack_configure(pady=self.px(8 if mode != "chat" else 3))
        up = dict(in_=self.upper)
        # 아래쪽(버튼·안내)을 먼저 붙여 두면, 경계를 끌어 올릴 때 목록 → 직업 칸 순서로 부드럽게 가려짐 (버튼은 끝까지 남음)
        self.act_fr.pack(side="bottom", fill="x", padx=self.px(10), pady=self.px(4 if mode != "chat" else 1), **up)
        if mode != "chat":
            self.l_hint.pack(side="bottom", fill="x", padx=self.px(10), **up)
            self.bar.pack(side="top", fill="x", padx=self.px(10), pady=(self.px(6), 0), **up)
            self.role_fr.pack(side="top", fill="x", padx=self.px(10), pady=self.px(6), **up)
            self.l_role.configure(font=self.f(12 if big else 10, True))
            self.l_role.pack_configure(pady=(self.px(6), 0) if big else self.px(4))
            if big:
                self.l_desc.pack(fill="x", padx=self.px(10), pady=(0, self.px(6)))
        if mode in ("big", "small"):
            self.cv.pack(side="top", fill="x", padx=self.px(6), **up)
        if getattr(self, "mini", False):
            self.upper.pack_propagate(True)
            self.upper.configure(height=0)
        elif self.upper_h is not None:
            self.root.after_idle(lambda: self.set_upper(self.upper_h))
        if mode == "chat":
            self.l_chat.pack_forget()
        elif not self.l_chat.winfo_ismapped():
            self.l_chat.pack(side="bottom", fill="x", padx=self.px(12), pady=(0, self.px(6)), before=self.inp_fr)
        g_ = getattr(self, "grip", None)
        if g_ is not None:
            g_.pack_forget()
            if not getattr(self, "mini", False):
                g_.pack(fill="x", padx=self.px(10), before=self.chat_fr)
        self._last_draw = None
        self._act_key = None
        self.redraw(force=True)

    # ------------------------------------------------ 투명도: 마우스가 떠나면 흐려짐
    ALPHAS = (1.0, 0.8, 0.5, 0.2)

    def cycle_alpha(self, flip=True):
        a = self.st.get("alpha", 1.0)
        if flip:
            i = min(range(len(self.ALPHAS)), key=lambda k: abs(self.ALPHAS[k] - a))
            a = self.ALPHAS[(i + 1) % len(self.ALPHAS)]
            self.st["alpha"] = a
            write_json(SETTINGS, self.st)
        self.b_alpha.configure(text=f"◐ {int(a * 100)}%")
        self._alpha_now = None

    def update_alpha(self, now):
        """마우스가 창 위에 있거나 새 채팅이 오면 또렷하게, 아니면 설정한 투명도로."""
        try:
            px_, py_ = self.root.winfo_pointerxy()
            x0, y0 = self.root.winfo_rootx(), self.root.winfo_rooty()
            inside = x0 <= px_ < x0 + self.root.winfo_width() and y0 - 30 <= py_ < y0 + self.root.winfo_height()
        except Exception:
            inside = True
        base = self.st.get("alpha", 1.0)
        # 새 채팅이 와도 투명도는 그대로 (예전엔 3.5초 동안 거의 불투명해져서 몰래 하기 불편했음)
        target = 1.0 if inside else base
        if target != getattr(self, "_alpha_now", None):
            self._alpha_now = target
            try:
                self.root.attributes("-alpha", target)
            except Exception:
                pass

    # ------------------------------------------------ 바탕화면 캐릭터 표시: 모두 / 사람만 / 끄기
    CHARS = ("all", "humans", "off")
    CHARS_TXT = {"all": "👥 캐릭터 모두", "humans": "🙂 사람만", "off": "🚫 캐릭터 끔"}

    def cycle_chars(self, flip=True):
        c = self.st.get("chars", "all")
        if flip:
            c = self.CHARS[(self.CHARS.index(c) + 1) % 3] if c in self.CHARS else "all"
            self.st["chars"] = c
            write_json(SETTINGS, self.st)
            self._desk_key = None
        self.b_chars.configure(text=self.CHARS_TXT.get(c, self.CHARS_TXT["all"]))

    def toggle_pin(self, flip=True):
        if flip:
            self.pinned = not self.pinned
            self.st["pin"] = self.pinned
            self.root.attributes("-topmost", self.pinned)
        self.b_pin.configure(text="📌 항상 위" if self.pinned else "📍 고정 해제됨")

    def copy_room(self):
        if self.mode != "solo":
            self.root.clipboard_clear()
            self.root.clipboard_append(self.room)
            self.add_line("sys", f"방 코드 {self.room} 를 복사했어요. 동료에게 보내 주세요.")

    def update_room_label(self):
        txt, col = self.status
        if self.new_build and not getattr(self, "_told_new", False):
            self._told_new = True
            self.add_line("priv", f"🌟 새 버전(v{self.new_build})이 나왔어요. 판이 끝나면 껐다 켜 주세요.")
        if self.mode == "solo":
            self.l_room.configure(text="🧪 혼자 연습 모드", fg=SUB)
        else:
            dot = "🟢" if self.net and self.net.ready else "🔴"
            self.l_room.configure(text=f"{dot} 방 코드 {self.room}  (클릭해서 복사)   {txt}", fg=col)

    # ------------------------------------------------ 채팅
    def flag_line(self, e):
        """게임 끝 화면에서 채팅 줄을 더블클릭 → '이상했던 AI 말'로 표시 (다음 개선 재료)."""
        if not (self.view and self.view.get("phase") == "end"):
            return "break"
        t = self.txt
        i = t.index(f"@{e.x},{e.y}")
        a, b = t.index(f"{i} linestart"), t.index(f"{i} lineend")
        line = t.get(a, b).strip()
        for tg in t.tag_names(i):                             # 이름이 윗줄에 있어도 '이름: 말' 로 기록
            if tg.startswith("msg") and tg[3:].isdigit() and int(tg[3:]) < len(getattr(self, "_msgs", [])):
                line = self._msgs[int(tg[3:])]
        if not line:
            return "break"
        t.tag_add("flag", a, b)
        try:
            os.makedirs(LOGDIR, exist_ok=True)
            with open(os.path.join(LOGDIR, "flags.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(dict(when=time.strftime("%Y%m%d_%H%M%S"), gid=self.gid, line=line,
                                        build=BUILD), ensure_ascii=False) + "\n")
        except Exception:
            pass
        self.add_line("priv", f"🚩 표시했어요: {line[:30]}")
        return "break"

    def color_of(self, name):
        """사람마다 고정 색 (게임 중엔 목록 동그라미 색과 같게)."""
        c = getattr(self, "ncol", {}).get(name)
        if c:
            return c
        h = sum(ord(ch) for ch in name or "?")
        return core.COLORS[h % len(core.COLORS)]

    def ctag(self, col, kind):
        """색별 태그: name(진한 글자) / bg(옅은 말풍선 바탕) / bar(색 막대)."""
        key = f"{kind}_{col.lstrip('#')}"
        if key not in getattr(self, "_ctags", set()):
            self.__dict__.setdefault("_ctags", set()).add(key)
            r, g, b = int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)
            if kind == "name":
                self.txt.tag_configure(key, foreground="#%02x%02x%02x" % (int(r * .55), int(g * .55), int(b * .55)))
            elif kind == "bg":
                self.txt.tag_configure(key, background="#%02x%02x%02x" % (int(r + (255 - r) * .78), int(g + (255 - g) * .78),
                                                                          int(b + (255 - b) * .78)))
            else:
                self.txt.tag_configure(key, foreground=col)
        return key

    def add_line(self, kind, text, name="", mine=False, re_=None):
        """카톡처럼: 말한 사람 색 동그라미 + 이름(연속이면 생략) + 옅은 색 말풍선, 내 말은 오른쪽, 사회자는 가운데.
        re_: [사람 이름, 그 사람 말 앞부분] → 누구 말에 대한 대답인지 └ 인용 한 줄."""
        if not mine:
            self.flash_until = time.time() + 3.5
        t = self.txt
        at_bottom = self.chat_at_bottom()
        t.configure(state="normal")
        now = time.time()
        msgs = self.__dict__.setdefault("_msgs", [])
        mt = f"msg{len(msgs)}"
        msgs.append(f"{name}: {text}" if name else text)
        self.__dict__.setdefault("_msgmeta", []).append((name, text, kind) if name and not mine else None)
        if kind in ("sys", "priv") or not name:
            t.insert("end", text + "\n", ("sysc" if kind == "sys" else "privl", mt))
            self._last_spk = None
        elif mine:
            pre = {"mafia": "[마피아] ", "dead": "[유령] "}.get(kind, "")
            if re_ and len(re_) >= 2:
                t.insert("end", f"└ {re_[0]}: {re_[1]}\n", ("mine", "reply"))
            t.insert("end", pre + text, ("mine", "minebg", mt))
            t.insert("end", "\n", ("mine",))
            self._last_spk = (name, kind, True)
            self._last_spk_t = now
        else:
            col = self.color_of(name)
            if kind == "mafia":
                col = "#d33b45"
            elif kind == "dead":
                col = "#8a8f9c"
            same = getattr(self, "_last_spk", None) == (name, kind, False) and now - getattr(self, "_last_spk_t", 0) < 30
            if not same:
                pre = {"mafia": "🔪 ", "dead": "👻 "}.get(kind, "")
                t.insert("end", "● ", ("head", self.ctag(col, "bar")))
                t.insert("end", pre + name, ("head", self.ctag(col, "name")))
                tr = getattr(self, "ntier", {}).get(name)
                ph = self.glove_photo(tr, self.px(15)) if tr in core.TIER else None
                if ph is not None:
                    t.insert("end", " ", ("head",))
                    t.image_create("end", image=ph, align="center", padx=1)
                t.insert("end", "\n", ("head",))
            if re_ and len(re_) >= 2:
                t.insert("end", f"└ {re_[0]}: {re_[1]}\n", ("body", "reply"))
            t.insert("end", text, ("body", "nbg", mt))
            t.insert("end", "\n", ("body",))
            self._last_spk = (name, kind, False)
            self._last_spk_t = now
        t.configure(state="disabled")
        if at_bottom or mine:                             # 위로 올려 보는 중이면 그대로 두고 ↓ 버튼만
            t.see("end")
            self.unread = 0
        else:
            self.unread = getattr(self, "unread", 0) + (0 if kind == "sys" and not name else 1)
        self.update_jump()

    # ------------------------------------------------ 채팅 스크롤: 올려 보는 중엔 안 내려감 + ↓ 플로팅 버튼
    def chat_at_bottom(self):
        try:
            return self.txt.yview()[1] >= 0.999
        except Exception:
            return True

    def update_jump(self):
        b = getattr(self, "b_jump", None)
        if b is None or not b.winfo_exists():
            return
        if self.chat_at_bottom():
            self.unread = 0
            b.place_forget()
            return
        n = getattr(self, "unread", 0)
        b.configure(text=f"↓ 새 메시지 {n}" if n else "↓")
        b.place(relx=.5 if n else 1.0, rely=1.0, x=0 if n else -self.px(26), y=-self.px(10),
                anchor="s" if n else "se")
        b.lift()

    def jump_bottom(self):
        self.txt.see("end")
        self.txt.yview_moveto(1.0)
        self.unread = 0
        self.b_jump.place_forget()
        self.root.after(80, self.update_jump)

    # ------------------------------------------------ └ 답장
    def reply_menu(self, e):
        idx = self.txt.index(f"@{e.x},{e.y}")
        mt = next((tg for tg in self.txt.tag_names(idx) if tg.startswith("msg")), None)
        meta = getattr(self, "_msgmeta", [])
        try:
            m = meta[int(mt[3:])] if mt else None
        except (ValueError, IndexError):
            m = None
        if not m or not self.chat_mode()[0]:
            return "break"
        menu = self.tk.Menu(self.root, tearoff=0, font=self.f(10))
        menu.add_command(label=f"└ {m[0]}에게 답장", command=lambda: self.set_reply(m[:2]))
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()
        return "break"

    def set_reply(self, m):
        self.reply_to = tuple(m) if m else None
        bar = getattr(self, "reply_bar", None)
        if bar is None or not bar.winfo_exists():
            return
        if m:
            q = m[1] if len(m[1]) <= 20 else m[1][:20] + "…"
            self.l_reply.configure(text=f"└ {m[0]}에게 답장 중: {q}")
            bar.pack(side="bottom", fill="x", padx=self.px(10), after=self.inp_fr)
            self.focus_chat()
        else:
            bar.pack_forget()

    def chat_mode(self):
        """→ (입력 가능?, 안내 문구)"""
        v = self.view
        if not v:
            return True, "💬 대기실 채팅"
        me = v.get("me")
        if not me:
            return False, "👀 관전 중에는 채팅할 수 없어요"
        if v["phase"] == "end":
            return True, "💬 전체 채팅"
        if me.get("jailed"):
            return False, "🔒 감옥에 있어요 — 내일 아침 석방 (읽기만 할 수 있어요)"
        if not me["alive"]:
            return True, "👻 유령 채팅 — 죽은 사람끼리만 보여요"
        if v["phase"] == "night" and me.get("medium"):
            return True, "🔮 영매: 밤엔 유령들과 대화할 수 있어요 (유령 채팅)"
        if v["phase"] == "night":
            if me.get("mchat"):
                return True, "🔪 마피아 채팅 — 마피아 팀만 보여요"
            return False, "🌙 밤에는 말할 수 없어요 (마피아만 몰래 대화)"
        if v["phase"] == "defense":
            if me.get("accused"):
                return True, "🎤 당신의 최후 변론! 지금은 당신만 말할 수 있어요"
            return False, f"🎤 {v.get('accused', '')}님 최후 변론 중 — 들어 주세요"
        return True, "💬 전체 채팅 — AI 이름을 부르거나 질문하면 AI 가 바로 대답해요"

    def update_chat_box(self):
        ok, msg = self.chat_mode()
        if (ok, msg) == self._chat_mode:
            return
        self._chat_mode = (ok, msg)
        self.l_chat.configure(text=msg, fg=SUB if ok else GOLD)
        if ok:
            if str(self.e_chat.cget("state")) != "normal":
                self.e_chat.configure(state="normal", bg=PANEL)
            self.b_send.configure(state="normal")
            self.focus_chat()
        else:
            self.e_chat.configure(state="disabled", disabledbackground="#1c1e26")
            self.b_send.configure(state="disabled")

    def send_chat(self):
        if not self.chat_mode()[0]:
            return
        text = self.e_chat.get().strip()
        if not text:
            return
        self.e_chat.delete(0, "end")
        rt = getattr(self, "reply_to", None)
        self.set_reply(None)
        if self.view and self.lobby and self.lobby.get("started"):
            self.do_act("say", target=list(rt) if rt else None, text=text)
        else:   # 대기실 채팅
            self.net.send(dict(t="lchat", id=self.me, nick=self.nick, x=text[:200]))
            self.add_line("say", text, self.nick, True)
            self.desk.say(self.me, text[:200])

    # ------------------------------------------------ 🧤 내 전적 · 티어
    def my_stats(self):
        if not hasattr(self, "_stats"):
            self._stats = read_json(STATS, {}) or {}
            for k, v in dict(games=0, wins=0, streak=0, best=0, by_diff={}, recent=[], gids=[],
                             vhit=0, vtot=0, mvp={}, gpts=0).items():
                self._stats.setdefault(k, v)
        return self._stats

    def my_rec(self):
        """방 사람들에게 보여 줄 내 전적 요약."""
        s = self.my_stats()
        return dict(g=s["games"], w=s["wins"], st=s.get("streak", 0), b=s.get("best", 0), vh=s.get("vhit", 0),
                    vt=s.get("vtot", 0), m=sum((s.get("mvp") or {}).values()), gp=s.get("gpts", 0))

    def rec_of(self, nick):
        if nick == self.nick:
            return self.my_rec()
        if self.host:
            for h, mm in self.host.members.items():
                if self.host.nick_of(h) == nick and mm.get("rec"):
                    return mm["rec"]
        return getattr(self, "nrec", {}).get(nick)

    def open_profile(self, nick, tier, ai=False):
        """👤 같은 방 사람의 장갑 · 전적 카드."""
        tk = self.tk
        old = getattr(self, "profwin", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        p = self.profwin = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        tier = tier if tier in core.TIER else "white"
        t = core.TIER[tier]
        c = deskmod.TIER_RGB.get(tier, (180, 180, 190))
        col = "#%02x%02x%02x" % tuple(c[:3])
        body = tk.Frame(p, bg=PANEL, highlightthickness=2, highlightbackground=col)
        body.pack(fill="both", expand=True)
        head = tk.Frame(body, bg=PANEL)
        head.pack(fill="x", padx=self.px(12), pady=(self.px(10), self.px(4)))
        ph = self.glove_photo(tier, self.px(46))
        if ph is not None:
            tk.Label(head, image=ph, bg=PANEL).pack(side="left", padx=(0, self.px(10)))
        nm = tk.Frame(head, bg=PANEL)
        nm.pack(side="left", fill="x")
        tk.Label(nm, text=nick + ("  · AI" if ai else ""), bg=PANEL, fg=TXT, font=self.f(13, True), anchor="w").pack(fill="x")
        tk.Label(nm, text=t["name"], bg=PANEL, fg=col, font=self.f(10, True), anchor="w").pack(fill="x")
        r = None if ai else self.rec_of(nick)
        lines = []
        if ai:
            lines = ["AI 플레이어예요. 장갑은 AI 실력(난이도)에 따라 붙어요."]
        elif not r:
            lines = ["전적 정보가 아직 없어요 (상대가 옛 버전이면 안 보여요)."]
        else:
            g, w = r.get("g", 0), r.get("w", 0)
            lines.append(f"🎮 {g}판 {w}승 {g - w}패 · 승률 {w * 100 // g}%" if g else "🎮 아직 판 기록이 없어요")
            if g:
                lines.append(f"🔥 연승 {r.get('st', 0)} (최고 {r.get('b', 0)})")
            if r.get("vt"):
                lines.append(f"🎯 투표 정확도 {r['vh'] * 100 // r['vt']}% ({r['vh']}/{r['vt']})")
            if r.get("m") or r.get("gp"):
                lines.append(f"🏅 MVP {r.get('m', 0)}회 · 🔮 유령 예언 {r.get('gp', 0)}점")
        for ln in lines:
            tk.Label(body, text=ln, bg=PANEL, fg=TXT if not ai else SUB, font=self.f(10), anchor="w", justify="left",
                     wraplength=self.px(250)).pack(fill="x", padx=self.px(14))
        tk.Label(body, text="클릭하면 닫혀요", bg=PANEL, fg="#a0a6b4", font=self.f(8), anchor="e").pack(
            fill="x", padx=self.px(10), pady=(self.px(6), self.px(6)))
        p.update_idletasks()
        x = self.root.winfo_rootx() - p.winfo_reqwidth() - self.px(8)
        if x < 0:
            x = self.root.winfo_rootx() + self.root.winfo_width() + self.px(8)
        p.geometry(f"+{x}+{self.root.winfo_rooty() + self.px(120)}")
        p.bind("<Button-1>", lambda e: p.destroy())
        for w_ in p.winfo_children():
            w_.bind("<Button-1>", lambda e: p.destroy())
        p.after(10000, lambda: p.destroy() if p.winfo_exists() else None)

    def profile_of_id(self, pid):
        v, lb = self.view, self.lobby or {}
        for q in (v or {}).get("players", []):
            if q["id"] == pid:
                return self.open_profile(q["n"], q.get("tier"), q.get("ai"))
        for mm in lb.get("members", []):
            if mm["id"] == pid:
                return self.open_profile(mm["nick"], mm.get("tier"))
        if pid == self.me:
            self.open_profile(self.nick, self.my_tier())

    def my_tier(self):
        s = self.my_stats()
        return core.tier_of(s["games"], s["wins"])

    def stats_text(self):
        s = self.my_stats()
        g, w = s["games"], s["wins"]
        t = core.TIER[core.tier_of(g, w)]
        wr = f"{w * 100 / g:.0f}%" if g else "-"
        bd = " · ".join(f"{'Lv' + d if d.isdigit() else d} {v[1]}/{v[0]}" for d, v in s["by_diff"].items() if v[0])
        rec = "".join("○" if r else "●" for r in s["recent"][-10:])
        va = f" · 🎯 투표 정확도 {s['vhit'] * 100 // s['vtot']}%" if s.get("vtot") else ""
        return (f"🧤 {t['name']} — {g}판 {w}승 승률 {wr}" + (f" · 연승 {s['streak']} (최고 {s['best']})" if g else "") + va
                + (f"\n   난이도별 승/판: {bd}" if bd else "") + (f"\n   최근: {rec}  (○승 ●패)" if rec else "")
                + f"\n   {core.next_tier_hint(g, w)}")

    def show_stats(self):
        self.open_tiers()
        return
        self.add_line("priv", self.stats_text())
        tb = "  ".join(f"{n}" + (f" {int(r * 100)}%↑" if r else " 배치") + (f"·{gm}판" if gm > 5 else "")
                       for k, n, c, r, gm in core.TIERS)
        self.add_line("priv", "   티어: " + tb)

    def record_result(self, gid, v):
        """게임이 끝나면 내 승패를 내 PC 에 기록."""
        s = self.my_stats()
        me = v.get("me") or {}
        role = me.get("role")
        if not gid or gid in s["gids"] or not v.get("winner") or not role:
            return
        team = "마피아" if role in core.MAFIA_TEAM else "시민"
        if role == "월급루팡":
            win = self.me in (v.get("jwin") or [])
        else:
            win = v["winner"] == team
        before = core.tier_of(s["games"], s["wins"])
        s["games"] += 1
        s["wins"] += win
        s["streak"] = s["streak"] + 1 if win else 0
        s["best"] = max(s["best"], s["streak"])
        d = str(core.norm_diff(v.get("diff", 4)))
        bd = s["by_diff"].setdefault(d, [0, 0])
        bd[0] += 1
        bd[1] += win
        s["recent"] = (s["recent"] + [bool(win)])[-30:]
        if team == "시민" and role != "월급루팡":             # 투표 정확도는 시민 팀일 때만 (마피아는 일부러 시민을 찍으니까)
            vh, vt = (me.get("vacc") or [0, 0])[:2]
            s["vhit"] += vh
            s["vtot"] += vt
        for ti in me.get("mvp") or []:
            s["mvp"][ti] = s["mvp"].get(ti, 0) + 1
        s["gpts"] += me.get("gpts", 0)
        s["gids"] = (s["gids"] + [gid])[-50:]
        write_json(STATS, s)
        after = core.tier_of(s["games"], s["wins"])
        self.add_line("priv", ("🏆 승리! " if win else "😢 패배… ") + self.stats_text().split("\n")[0])
        if after != before:
            up = [t[0] for t in core.TIERS].index(after) > [t[0] for t in core.TIERS].index(before)
            self.add_line("priv", ("🎉 티어 상승! " if up else "티어 변경: ") + f"{core.TIER[before]['name']} → {core.TIER[after]['name']}")
            if up:
                c_ = core.TIER[after]["color"]
                self.root.after(4500, lambda: (self.desk.banner("승급!", f"{core.TIER[before]['name']} → {core.TIER[after]['name']}",
                                                                color=c_ + (255,), tint="#0a0614", dim=.45, shake=True),
                                               self.desk.fx(self.me, "dance", 5)))
        if self.host:
            self.host.members[self.me]["tier"] = after
            self.host.members[self.me]["rec"] = self.my_rec()
            self.host.last_lobby = 0
        self.last_hi = 0

    def toggle_diff(self, step=1):
        h = self.host
        if not h or h.game:
            return
        h.diff = max(1, min(7, core.norm_diff(h.diff) + step))
        self.st["diff"] = h.diff
        write_json(SETTINGS, self.st)
        h.last_lobby = 0
        self._act_key = None

    def toggle_ready(self):
        self.my_ready = not self.my_ready
        self.last_hi = time.time()
        self.net.send(dict(t="hi", id=self.me, nick=self.nick, ver=VERSION, build=BUILD, rdy=self.my_ready, tier=self.my_tier(), rec=self.my_rec()))
        self._act_key = None

    def do_act(self, kind, target=None, text=None):
        if self.host:
            self.host.act(self.me, kind, target, text)
        else:
            self.net.send(dict(t="act", id=self.me, k=kind, target=target, text=text))

    # ------------------------------------------------ 루프
    def loop(self):
        try:
            self.step()
        except Exception as e:  # 화면이 멈추지 않게
            import traceback
            traceback.print_exc()
        self.root.after(150, self.loop)

    def step(self):
        if not self.net:
            return
        now = time.time()
        while True:
            try:
                kind, m = self.net.q.get_nowait()
            except queue.Empty:
                break
            if kind == "open":
                self.status = ("연결됨", SUB)
            elif kind == "error":
                self.status = (f"연결 문제: {m}"[:40], RED)
            elif kind == "msg":
                self.on_msg(m, now)
        if now - self.last_hb > 20:
            self.last_hb = now
            self.net.heartbeat()
        if self.host:
            while self.host.notices:
                self.add_line("priv", self.host.notices.pop(0))
            self.lobby, v = self.host.tick(now)
            if v is not None:
                self.set_view(self.host.gid, v, now)
            elif self.view is not None:
                self.view = None
                self.gid = ""
        else:
            if now - self.last_hi > 2:
                self.last_hi = now
                self.net.send(dict(t="hi", id=self.me, nick=self.nick, ver=VERSION, build=BUILD, rdy=self.my_ready, tier=self.my_tier(), rec=self.my_rec()))
            if self.lobby and now - self.last_from_host > 10:
                self.status = ("방장 연결이 끊긴 것 같아요…", RED)
            elif not self.lobby and now - self.last_from_host > 8 and self.net.ready:
                self.status = ("이 방 코드에 방장이 없어요. 코드를 확인하세요.", RED)
        self.update_room_label()
        self.update_chat_box()
        self.update_jump()
        self.update_alpha(now)
        self.sync_desk()
        ps = self.desk.take_pos(now)
        if ps:
            self.net.send(dict(t="pos", ps=ps))
        self.redraw()

    def on_msg(self, m, now):
        t = m.get("t")
        if t == "pos":
            self.desk.on_pos(m.get("ps"))
            return
        if t == "lchat" and not (self.lobby or {}).get("started"):
            self.desk.say(m.get("id"), str(m.get("x", ""))[:200])
        if self.host:
            if t == "lchat":
                self.add_line("say", str(m.get("x", ""))[:200], str(m.get("nick", "?"))[:10])
            else:
                self.host.handle(m)
            return
        if t == "lobby":
            if self.lobby and m.get("host") != self.lobby.get("host") and now - self.last_from_host < 6:
                return          # 다른 방장(중복 방) 무시
            self.lobby, self.last_from_host = m, now
            self.__dict__.setdefault("nrec", {}).update({mm["nick"]: mm.get("rec") for mm in m.get("members", [])
                                                         if mm.get("rec")})
            if m.get("build") is not None and m.get("build") != BUILD and not getattr(self, "_warned_build", False):
                self._warned_build = True
                self.add_line("priv", f"🚨 방장과 버전이 달라요 (방장 v{m.get('build')} / 나 v{BUILD}). "
                                      "껐다 켜면 최신으로 맞춰져요.")
            if self.status[1] == RED:
                self.status = ("연결됨", SUB)
            if not m.get("started") and self.view is not None:
                self.view, self.gid = None, ""
                self.add_line("sys", "— 대기실로 돌아왔어요 —")
        elif t == "view":
            self.my_ready = False                     # 게임이 시작되면 준비 상태 초기화
            to, gid = m.get("to"), m.get("gid")
            if to == self.me:
                self.personal = gid
            elif to != "*" or getattr(self, "personal", None) == gid:
                return
            self.last_from_host = now
            self.set_view(gid, m.get("v"), now)
        elif t == "lchat" and not (self.lobby or {}).get("started"):
            self.__dict__.setdefault("ntier", {}).update({mm["nick"]: mm.get("tier") for mm in (self.lobby or {}).get("members", [])})
            self.add_line("say", str(m.get("x", ""))[:200], str(m.get("nick", "?"))[:10])
        elif t == "bye" and self.lobby and m.get("id") == self.lobby.get("host"):
            self.status = ("방장이 나갔어요.", RED)

    def set_view(self, gid, v, now):
        if not isinstance(v, dict):
            return
        fresh = gid != self.gid
        if fresh:
            self.gid, self.last_seq = gid, 0
            self.txt.configure(state="normal")
            self.txt.delete("1.0", "end")
            self.txt.configure(state="disabled")
            self.prev_phase, self.prev_alive = v.get("phase"), {p["id"]: p["a"] for p in v["players"]}
            self._ev_seen = max([e["id"] for e in v.get("ev", [])] + [0])   # 새 판: 지난 연출은 건너뜀
        first = self.last_seq == 0
        if fresh and v.get("me") and v.get("phase") not in ("end", None) and v.get("day", 0) <= 1 and not self.mini:
            try:
                self.card_draw(v["me"], len(v.get("players", [])))
            except Exception:
                log_error("card_draw_start")
                self.release_hold()
        self.view, self.view_at = v, now
        # 🕒 초시계: 받은 남은 시간을 그대로 쓰면 네트워크 지연 때문에 1초씩 왔다 갔다 함 → 내 시계로 마감 시각을 잡고,
        #   같은 단계에선 1.5초 넘게 어긋날 때(시간 연장 등)만 다시 맞춤
        tgt = now + float(v.get("rf", v.get("remain", 0)))
        tk_ = (gid, v.get("phase"), v.get("day"))
        if tk_ != getattr(self, "_t_key", None) or abs(tgt - getattr(self, "_t_end", 0)) > 1.5:
            self._t_key, self._t_end = tk_, tgt
        elif tgt < self._t_end:
            self._t_end -= min(.05, self._t_end - tgt)               # 살짝 빠르면 아주 조금씩만 당김
        self.ncol = {p["n"]: p["c"] for p in v.get("players", []) if p.get("c")}
        self.ntier = {p["n"]: p.get("tier") for p in v.get("players", [])}
        if v.get("phase") == "end" and v.get("winner"):
            self.record_result(gid, v)
        for c in v.get("chat", []):
            if c["s"] > self.last_seq:
                self.last_seq = c["s"]
                if self.card_hold:                              # 🎴 카드를 다 볼 때까지 채팅은 잠깐 모아 둠 (직업 스포 방지)
                    self.held.append(c)
                    continue
                k = c["k"]
                if k == "sys":
                    self.add_line("priv" if c.get("p") else "sys", c["x"])
                    if not first and (not c.get("p") or c["x"].startswith("🔨 당신의 한 표")):
                        try:
                            self.sys_fx(c["x"], v)
                        except Exception:
                            pass
                else:
                    self.add_line(k, c["x"], c["n"], c.get("me"), c.get("re"))
                    if not first and c.get("w"):
                        self.desk.say(c["w"], c["x"], k)
        self.phase_effects(v)

    # ------------------------------------------------ 그리기
    def layout(self, n):
        W = max(self.cv.winfo_width(), self.px(380))
        if getattr(self, "size_mode", "big") == "small":
            cols = 6
            ch = self.px(50)
        else:
            cols = 4 if n > 6 or n == 4 else 3
            ch = self.px(96)
        cw = W / cols
        rows = (n + cols - 1) // cols
        return cols, cw, ch, rows

    def redraw(self, force=False):
        if not hasattr(self, "cv"):
            return
        v, lb = self.view, self.lobby
        now = time.time()
        if v:
            remain = max(0, math.ceil(getattr(self, "_t_end", now + v["remain"]) - now - 1e-6))
            self.l_timer.configure(text=f"{remain // 60}:{remain % 60:02d}" if v["phase"] != "end" else "")
            ph = v["phase"]
            day = f" {v['day']}" if ph in ("night", "day", "vote") and v["day"] else ""
            label = PHASE_TXT.get(ph, ph) + day
            if ph == "end":
                label = "🎉 시민 팀 승리!" if v["winner"] == "시민" else "😈 마피아 팀 승리!"
            if self.mini:                                      # 🙈 몰래 모드: 위 제목만 무난하게
                label = "🕒 시간"
            self.l_phase.configure(text=label)
            bgc = PHASE_BG.get(ph, PANEL) if not self.mini else PANEL
            self.l_phase.master.configure(bg=bgc)
            self.l_phase.configure(bg=bgc)
            self.l_timer.configure(bg=bgc)
        else:
            self.l_timer.configure(text="")
            self.l_phase.configure(text="💬 채팅실" if self.mini else "대기실", bg=PANEL)
            self.l_phase.master.configure(bg=PANEL)
            self.l_timer.configure(bg=PANEL)
        key = (json.dumps(v, sort_keys=True) if v else None, json.dumps(lb, sort_keys=True) if lb else None,
               self.hover, self.cv.winfo_width())
        if key == self._last_draw and not force:
            return
        self._last_draw = key
        self.draw_role()
        self.draw_players()
        self.draw_actions()

    def draw_role(self):
        v = self.view
        me = (v or {}).get("me")
        if me and self.card_hold:
            self.l_role.configure(text="🎴 직업 카드를 뽑는 중…", fg=TXT)
            self.l_desc.configure(text="카드를 고르면 내 직업이 공개돼요.")
        elif me:
            icon = core.ROLE_ICON.get(me["role"], "")
            team = {"mafia": "마피아 팀", "jester": "중립 · 혼자 승리"}.get(me["team"], "시민 팀")
            dead = "  ·  💀 사망 (관전 중)" if not me["alive"] else ""
            self.l_role.configure(text=f"{icon} 내 직업: {me['role']}   ({team}){dead}",
                                  fg=RED if me["team"] == "mafia" else ("#8e44ad" if me["team"] == "jester" else TXT))
            self.l_desc.configure(text=me["desc"])
        elif v:
            self.l_role.configure(text="👀 관전 중", fg=TXT)
            self.l_desc.configure(text="이번 판이 끝나면 다음 판부터 참가할 수 있어요.")
        else:
            lb = self.lobby
            if self.host:
                txt = "👑 내가 방장이에요. 인원을 정하고 시작하세요."
            elif lb:
                txt = "방장이 게임을 시작하길 기다리는 중…"
            else:
                txt = "방을 찾는 중…"
            self.l_role.configure(text=txt, fg=TXT)
            llm = ("  ·  🤖 AI 대화: Claude" if lb and lb.get("llm") else "") + \
                  ("  ·  AI 반말 허용" if lb and lb.get("banmal", True) else "  ·  AI 존댓말만" if lb else "")
            self.l_desc.configure(text=("이번 판 직업 — 직업을 누르면 특성을 볼 수 있어요" + llm) if lb else "")
        self.draw_chips()

    def draw_chips(self):
        """대기실: 이번 판 직업을 칩으로 (누르면 특성 팝업)."""
        tk = self.tk
        fr = getattr(self, "chips_fr", None)
        if fr is None or not fr.winfo_exists():
            fr = self.chips_fr = tk.Frame(self.role_fr, bg=PANEL)
            self._chips_key = None
        if self.view is not None or not self.lobby:
            if fr.winfo_ismapped():
                fr.pack_forget()
            self._chips_key = None
            return
        total, off, _, _ = self.board_state()
        roles = core.role_plan(total, off)
        key = (total, tuple(sorted(off)), self.size_mode)
        if not fr.winfo_ismapped():
            fr.pack(fill="x", padx=self.px(8), pady=(0, self.px(6)))
        if key == self._chips_key:
            return
        self._chips_key = key
        for w in fr.winfo_children():
            w.destroy()
        line = tk.Frame(fr, bg=PANEL)
        line.pack(fill="x")
        width, maxw = 0, max(self.root.winfo_width(), self.px(380)) - self.px(60)
        for role in core.BOARD_ORDER:
            cnt = roles.count(role)
            if not cnt:
                continue
            mafia = core.ROLE_INFO[role][0] == "mafia"
            text = f"{core.ROLE_ICON.get(role, '')} {role}" + (f" ×{cnt}" if cnt > 1 else "")
            chip = tk.Label(line, text=text, bg="#fde2e4" if mafia else "#e6eefc", fg=RED if mafia else "#2457c5",
                            font=self.f(9, True), padx=self.px(7), pady=self.px(2), cursor="hand2")
            w = chip.winfo_reqwidth() + self.px(4)
            if width + w > maxw:                      # 줄바꿈
                line = tk.Frame(fr, bg=PANEL)
                line.pack(fill="x", pady=(self.px(3), 0))
                chip.destroy()
                chip = tk.Label(line, text=text, bg="#fde2e4" if mafia else "#e6eefc",
                                fg=RED if mafia else "#2457c5", font=self.f(9, True), padx=self.px(7),
                                pady=self.px(2), cursor="hand2")
                width = 0
            chip.pack(side="left", padx=(0, self.px(4)))
            chip.bind("<Button-1>", lambda e, r_=role: self.role_popup(r_, e))
            width += w

    def role_popup(self, role, e=None):
        """직업 하나의 특성 팝업 (아무 데나 누르거나 마우스가 나가면 닫힘)."""
        tk = self.tk
        old = getattr(self, "popup", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        p = self.popup = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg=LINE)
        mafia = core.ROLE_INFO[role][0] == "mafia"
        jst = core.ROLE_INFO[role][0] == "jester"
        body = tk.Frame(p, bg=PANEL)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        head = tk.Frame(body, bg="#fde2e4" if mafia else "#e6eefc")
        head.pack(fill="x")
        tk.Label(head, text=f"{core.ROLE_ICON.get(role, '')} {role}", bg=head["bg"], fg=RED if mafia else "#2457c5",
                 font=self.f(14, True)).pack(side="left", padx=self.px(12), pady=self.px(8))
        tk.Label(head, text="마피아 팀" if mafia else ("중립 · 혼자 승리" if jst else "시민 팀"), bg=head["bg"],
                 fg=RED if mafia else ("#8e44ad" if jst else "#2457c5"),
                 font=self.f(9, True)).pack(side="right", padx=self.px(12))
        tk.Label(body, text=core.ROLE_INFO[role][1], bg=PANEL, fg=TXT, font=self.f(10), justify="left",
                 anchor="w", wraplength=self.px(300)).pack(fill="x", padx=self.px(12), pady=(self.px(8), self.px(4)))
        for t in core.ROLE_TRAITS.get(role, []):
            tk.Label(body, text="•  " + t, bg=PANEL, fg=SUB, font=self.f(9), anchor="w").pack(fill="x", padx=self.px(14))
        need = core.OPTIONAL.get(role)
        foot = core.WIN_TEXT["mafia" if mafia else ("jester" if jst else "town")] + (f"  ·  {need}인부터 등장" if need else "  ·  항상 등장")
        tk.Label(body, text=foot, bg=PANEL, fg="#a0a6b4", font=self.f(8), anchor="w").pack(
            fill="x", padx=self.px(12), pady=(self.px(6), self.px(10)))
        p.update_idletasks()
        x = (e.x_root if e else self.root.winfo_rootx()) - p.winfo_reqwidth() // 2
        y = (e.y_root if e else self.root.winfo_rooty()) + self.px(14)
        x = min(max(0, x), self.root.winfo_screenwidth() - p.winfo_reqwidth())
        y = min(y, self.root.winfo_screenheight() - p.winfo_reqheight() - self.px(10))
        p.geometry(f"+{x}+{y}")
        for w in [p, body, head] + list(body.winfo_children()) + list(head.winfo_children()):
            w.bind("<Button-1>", lambda ev: p.destroy())
        p.bind("<Leave>", lambda ev: p.after(150, lambda: p.winfo_exists() and not self._pointer_in(p) and p.destroy()))

    def _pointer_in(self, w):
        try:
            x, y = w.winfo_pointerxy()
            return w.winfo_rootx() <= x < w.winfo_rootx() + w.winfo_width() and \
                w.winfo_rooty() <= y < w.winfo_rooty() + w.winfo_height()
        except Exception:
            return False

    def glove_photo(self, tier, size):
        key = (tier, int(size))
        cache = self.__dict__.setdefault("_gloves", {})
        if key not in cache:
            try:
                from PIL import ImageTk
                sc = deskmod.SC["v"]
                deskmod.SC["v"] = 1
                try:
                    im = deskmod.glove_img(tier, int(size))
                finally:
                    deskmod.SC["v"] = sc
                cache[key] = ImageTk.PhotoImage(im, master=self.root)
            except Exception:
                cache[key] = None
        return cache[key]

    def draw_glove(self, cv, x, y, r, tier):
        ph = self.glove_photo(tier, r * 2.2)
        if ph is not None:
            cv.create_image(x, y, image=ph)
            return
        self._draw_glove_shapes(cv, x, y, r, tier)

    def _draw_glove_shapes(self, cv, x, y, r, tier):
        """🧤 작은 벙어리장갑 (티어 색). 별 장갑은 별 무늬."""
        t = core.TIER[tier]
        col = "#%02x%02x%02x" % t["color"]
        cv.create_oval(x - r * 1.1, y - r * 1.1, x + r * 1.1, y + r * 1.1, fill="white", outline="#1b1d24", width=1)
        cv.create_oval(x - r * .55, y - r * .7, x + r * .5, y + r * .45, fill=col, outline="#1b1d24", width=1)   # 손바닥
        cv.create_oval(x - r * .85, y - r * .25, x - r * .3, y + r * .2, fill=col, outline="#1b1d24", width=1)  # 엄지
        cv.create_rectangle(x - r * .5, y + r * .35, x + r * .45, y + r * .7, fill="white" if tier != "white" else "#cfd3dc",
                            outline="#1b1d24", width=1)                                                       # 소매
        if tier == "star":
            cv.create_text(x, y - r * .15, text="★", font=self.f(max(6, int(r * .9)), True), fill="white")

    def draw_players(self):
        cv = self.cv
        cv.delete("all")
        v, lb = self.view, self.lobby
        rows = []
        if v:
            rows = v["players"]
            if self.card_hold:                                  # 🎴 카드 뽑는 동안엔 직업 표시 숨김
                rows = [dict(p_, r=None, tag=None) for p_ in rows]
        elif lb:
            mem = lb.get("members", [])
            total = max(lb.get("total", 0), len(mem), core.MIN_PLAYERS)
            rows = [dict(id=m["id"], n=m["nick"], ai=False, a=True, c=core.COLORS[i % 12], r=None, tier=m.get("tier"),
                         tag=None if m["id"] == lb.get("host") else ("🆗 준비" if m.get("rdy") else "🕒 준비 전"),
                         rdy=bool(m.get("rdy")), host=m["id"] == lb.get("host")) for i, m in enumerate(mem)]
            rows += [dict(id=None, n="AI", ai=True, a=True, c=SOFT, r=None, tag=None, ghost=True)
                     for _ in range(total - len(mem))]
        n = len(rows)
        if not n:
            cv.configure(height=self.px(40))
            return
        cols, cw, ch, nrow = self.layout(n)
        cv.configure(height=int(nrow * ch + self.px(6)))
        me = (v or {}).get("me") or {}
        targets = set(me.get("targets") or [])
        self.cells = []
        small = getattr(self, "size_mode", "big") == "small"
        R = self.px(13 if small else 25)
        for i, p in enumerate(rows):
            cx = (i % cols) * cw + cw / 2
            cy = (i // cols) * ch + self.px(18 if small else 34)
            pid = p.get("id")
            is_t = pid in targets
            alive = p.get("a", True)
            fill = p["c"] if alive else "#d9dbe1"
            if p.get("ghost"):
                cv.create_oval(cx - R, cy - R, cx + R, cy + R, outline="#c3c7d1", dash=(3, 3), width=2)
                cv.create_text(cx, cy, text="🤖", font=(self.EF, 9 if small else 15), fill=SUB)
                cv.create_text(cx, cy + R + self.px(9 if small else 13), text="AI 자리", font=self.f(8 if small else 9), fill=SUB)
                continue
            if is_t and self.hover == pid:
                cv.create_oval(cx - R - 6, cy - R - 6, cx + R + 6, cy + R + 6, outline="#f59f00", width=2)
            if me.get("pick") == pid:
                cv.create_oval(cx - R - 5, cy - R - 5, cx + R + 5, cy + R + 5, outline="#f59f00", width=3)
            if p.get("mp"):
                cv.create_oval(cx - R - 9, cy - R - 9, cx + R + 9, cy + R + 9, outline=RED, width=2, dash=(4, 2))
            if p.get("turn"):
                cv.create_oval(cx - R - 7, cy - R - 7, cx + R + 7, cy + R + 7, outline="#2f9e44", width=3)
            if p.get("acc") and v and v["phase"] in ("defense", "judge"):
                cv.create_oval(cx - R - 7, cy - R - 7, cx + R + 7, cy + R + 7, outline="#ff9b3d", width=3)
            tr = p.get("tier")
            if tr in core.TIER and tr != "white" and alive:
                tc = "#%02x%02x%02x" % core.TIER[tr]["color"]
                lv = [t_[0] for t_ in core.TIERS].index(tr)
                rw = 2 if lv < 4 else (3 if lv < 6 else 4)
                cv.create_oval(cx - R - 4, cy - R - 4, cx + R + 4, cy + R + 4, outline=tc, width=rw)
                if tr == "star":
                    for an in (.6, 2.3, 4.1):
                        sx_, sy_ = cx + (R + 4) * math.cos(an), cy + (R + 4) * math.sin(an)
                        r_ = self.px(4)
                        cv.create_polygon(sx_, sy_ - r_, sx_ + r_ * .3, sy_ - r_ * .3, sx_ + r_, sy_, sx_ + r_ * .3, sy_ + r_ * .3,
                                          sx_, sy_ + r_, sx_ - r_ * .3, sy_ + r_ * .3, sx_ - r_, sy_, sx_ - r_ * .3, sy_ - r_ * .3,
                                          fill="#ffe27a", outline="#d69600")
            cv.create_oval(cx - R, cy - R, cx + R, cy + R, fill=fill, outline=TXT if pid == self.me else "",
                           width=2)
            cv.create_text(cx, cy, text=(p["n"][:1] or "?"), font=self.f(9 if small else 15, True),
                           fill="#1b1d24" if alive else "#777")
            if p.get("tier") in core.TIER:
                self.draw_glove(cv, cx - R * .8, cy - R * .78, R * (.5 if small else .42), p["tier"])
            if not alive:
                cv.create_text(cx, cy, text="X", font=self.f(15 if small else 26, True), fill=RED)
            name = p["n"] + ("" if small or pid != self.me else " (나)")
            if small and p.get("ai"):
                name += "·AI"
            cv.create_text(cx, cy + R + self.px(8 if small else 11), text=name[:9], font=self.f(8 if small else 9, True),
                           fill=TXT if alive else "#9aa0ac")
            ln = p.get("lean") or ""
            if ln and alive:                                     # 🗳 AI 투표 의향 (→노예 / 고민 중)
                has_sub = not small and (p.get("host") or p.get("r") or p.get("tag"))
                lc = "#c2410c" if ln.startswith("→") else ("#2f9e44" if ln == "투표 완료" else SUB)
                cv.create_text(cx, cy + R + self.px(19 if small else (38 if has_sub else 25)), text=ln[:8],
                               font=self.f(7 if small else 8, True), fill=lc)
            if small:
                if p.get("v"):
                    cv.create_oval(cx + R - self.px(4), cy - R - self.px(3), cx + R + self.px(10), cy - R + self.px(11),
                                   fill=RED, outline="")
                    cv.create_text(cx + R + self.px(3), cy - R + self.px(4), text=str(p["v"]), font=self.f(8, True), fill="white")
                if (v and v["phase"] == "vote" and p.get("voted")) or (v and v["phase"] == "day" and p.get("rd")) \
                        or (not v and p.get("rdy") and not p.get("host")):
                    cv.create_text(cx - R - self.px(3), cy + R - self.px(3), text="●", font=self.f(8, True), fill="#2f9e44")
                self.cells.append((pid, cx, cy, R + self.px(8)))
                continue
            sub = []
            if p.get("host"):
                sub.append("👑 방장")
            if p.get("r"):
                sub.append(core.ROLE_ICON.get(p["r"], "") + p["r"])
            elif p.get("tag"):
                sub.append(p["tag"])
            if p.get("wh") and alive and not small:              # 👻 오늘 유령이 가리킨 사람
                sub.append("👻의심" if p["wh"] == "sus" else "👻믿음")
            if sub:
                col = RED if (p.get("r") in core.MAFIA_TEAM or p.get("tag") == "마피아") else GOLD
                cv.create_text(cx, cy + R + self.px(25), text=" ".join(sub), font=self.f(8, True), fill=col)
            if p.get("ai"):
                bx, by = cx + R - self.px(4), cy - R + self.px(2)
                cv.create_rectangle(bx - self.px(11), by - self.px(7), bx + self.px(11), by + self.px(7),
                                    fill="#dfe5ff", outline="")
                cv.create_text(bx, by, text="AI", font=self.f(7, True), fill="#3b4a8a")
            if p.get("v"):
                bx, by = cx - R + self.px(2), cy - R + self.px(2)
                cv.create_oval(bx - self.px(10), by - self.px(10), bx + self.px(10), by + self.px(10), fill=RED, outline="")
                cv.create_text(bx, by, text=str(p["v"]), font=self.f(9, True), fill="white")
            if (v and v["phase"] == "vote" and p.get("voted")) or (v and v["phase"] == "day" and p.get("rd")) \
                    or (not v and p.get("rdy") and not p.get("host")):
                cv.create_text(cx + R + self.px(2), cy + R - self.px(4), text="●", font=self.f(10, True), fill="#2f9e44")
            self.cells.append((pid, cx, cy, R + self.px(10)))

    # ------------------------------------------------ 바탕화면 캐릭터
    def sync_desk(self):
        if not self.net:
            return
        v, lb = self.view, self.lobby
        rows, sims = [], {self.me}
        if v:
            for p in v["players"]:
                role = p.get("r") if p["id"] != self.me and not self.card_hold else None
                tag = role or (p.get("tag") if p.get("tag") in ("마피아", "마피아 아님") and not self.card_hold else None)
                if p.get("acc") and v["phase"] in ("defense", "judge"):
                    tag = "🎤 변론"
                if p.get("turn"):
                    tag = "🙋 소개"
                if p.get("jail"):
                    tag = "감옥"
                elif p.get("bomb"):
                    tag = "폭탄"
                elif p.get("pen") and not tag:
                    tag = p["pen"]
                if p.get("wh") and not tag and p["a"]:
                    tag = "👻 의심" if p["wh"] == "sus" else "👻 믿음"
                rows.append(dict(id=p["id"], n=p["n"], ch=p.get("ch"), ai=p["ai"], alive=p["a"], tier=p.get("tier"),
                                 sub=tag or (p.get("lean") if (p.get("lean") or "").startswith("→") else ""),
                                 mafia=(role in core.MAFIA_TEAM) or tag == "마피아"))
                if self.host and p["ai"]:
                    sims.add(p["id"])
        elif lb:
            rows = [dict(id=m["id"], n=m["nick"], ch=m.get("ch"), ai=False, alive=True, tier=m.get("tier"),
                         sub="방장" if m["id"] == lb.get("host") else "") for m in lb.get("members", [])]
        elif self.mode == "solo" or self.host:
            rows = [dict(id=self.me, n=self.nick, ch=self.host.members[self.me].get("ch") if self.host else None,
                         ai=False, alive=True, tier=self.my_tier())]
        show = "off" if self.mini else self.st.get("chars", "all")
        if show == "off":
            rows = []
        elif show == "humans":
            rows = [r_ for r_ in rows if not r_.get("ai")]
        mode, focus = "free", None
        if v:
            ph = v["phase"]
            if ph in ("vote", "judge", "verdict", "intro"):
                mode = "line"
            elif ph == "defense":
                mode, focus = "stage", next((p["id"] for p in v["players"] if p.get("acc")), None)
            elif ph == "selfintro":
                mode, focus = "stage", next((p["id"] for p in v["players"] if p.get("turn")), None)
            elif ph == "night":
                mode = "night"
        self.desk.set_mode(mode, focus, [p["id"] for p in v["players"]] if v else [r_["id"] for r_ in rows])
        self.sync_bomb(v)
        gme = (v or {}).get("me") or {}
        self.desk.set_ghost(bool(gme.get("ghost")) and show != "off", gme.get("frags") or [])
        key = json.dumps([rows, sorted(sims)], sort_keys=True)
        if key != self._desk_key:
            self._desk_key = key
            self.desk.sync(rows, self.me, sims)

    def desk_anchor(self):
        """무대 중심 = 채팅창 가로 가운데 (논리 px)."""
        try:
            return (self.root.winfo_rootx() - deskmod.MON["x"] + self.root.winfo_width() / 2) / deskmod.SC["v"]
        except Exception:
            return self.desk.W / 2

    def sync_bomb(self, v):
        """💣 폭탄·감옥·룰렛을 바탕화면에. (방장은 AI 를 움직이고 위치를 엔진에 알려 줌)"""
        d = self.desk
        b = (v or {}).get("bomb")
        d.bomb = (b["holder"], b.get("fz", 0)) if b else None
        d.jail_ids = {p["id"] for p in (v or {}).get("players", []) if p.get("jail")}
        me = (v or {}).get("me") or {}
        d.hl = d.nearest(self.me, me.get("btg") or []) if me.get("holder") else None
        r_ = (v or {}).get("roul")
        if r_:
            key = (r_["who"], r_.get("res"))
            if r_.get("el") is not None and getattr(self, "_roul_key", None) != key:
                self._roul_key, self._roul_t0 = key, time.time() - r_["el"]
            who = next((p["n"] for p in v["players"] if p["id"] == r_["who"]), "")
            info = dict(r_, label=f"룰렛 — {who}" + (" (↑ 로 돌리기!)" if r_["who"] == self.me else ""))
            d.roul = (info, self._roul_t0 if r_.get("el") is not None else None)
        else:
            d.roul = None
        g = self.host.game if self.host else None
        if g:
            g.update_pos(d.positions(), d.reach)
            d.drive(g.ai_moves)
        for e in (v or {}).get("ev", []):
            if e["id"] <= self._ev_seen:
                continue
            self._ev_seen = e["id"]
            name = next((p["n"] for p in v["players"] if p["id"] == e.get("who")), "")
            k = e["k"]
            if k == "arrive":
                d.banner("폭탄 도착!", f"{name}님이 폭탄을 들었어요", color=(255, 170, 60, 255), tint="#1a0d00", dim=0.35)
                d.fx(e["who"], "surprise", 2.5)
            elif k == "pass":
                d.fx(e["who"], "surprise", 1.8)
                d.fx(e.get("frm"), "jump", 1.2)
            elif k == "boom":
                d.banner("펑!", f"{name}님", color=(255, 90, 60, 255), tint="#200000", dim=0.4, shake=True)
                d.fx(e["who"], "flat", 4)
            elif k == "rres":
                d.fx(e["who"], "dance" if e.get("res") == "pass" else "flat", 3.5)
            elif k == "free":
                d.fx(e["who"], "jump", 2)

    def sys_fx(self, x, v):
        """사회자 공지 → 바탕화면 연출 (배너 · 흔들림 · 캐릭터 동작)."""
        ids = {p["n"]: p["id"] for p in v.get("players", [])}
        nm = lambda pat: (re.search(pat, x) or [None, ""])[1]
        B = self.desk.banner
        if x.startswith("🔨 당신의 한 표"):
            B("결정적 한 표!", "당신의 표가 결과를 갈랐어요", color=(255, 214, 90, 255), tint="#140c00", dim=.4, shake=True)
            self.desk.fx(self.me, "jump", 2.5)
        elif x.startswith("👻 어디선가"):
            m_ = re.search(r"「(.+)」", x)
            sus_ = "의심" in x
            B("👻 유령: " + ("의심하세요!" if sus_ else "믿어도 돼요"), (m_[1] if m_ else "").replace("…", " —"),
              color=(180, 215, 255, 255), tint="#020818", dim=.45)
            tn = nm(r"「(\S+?)님")
            if tn in ids:
                self.desk.fx(ids[tn], "surprise", 2.5)
        elif x.startswith("🔮 예언 결과") and re.search(re.escape(self.nick) + r" 적중", x):
            B("예언 적중!", "유령 예언 점수를 얻었어요", color=(200, 160, 255, 255), tint="#0c0414", dim=.35)
        elif x.startswith("🏅") and any(pt.endswith(" " + self.nick) for pt in x.split(": ", 1)[-1].split(" · ")):
            pt = next(pt for pt in x.split(": ", 1)[-1].split(" · ") if pt.endswith(" " + self.nick))
            B("MVP!", pt[: -len(self.nick)].strip() + f" · {self.nick}님", color=(255, 214, 90, 255), tint="#140c00",
              dim=.45, shake=True)
            self.desk.fx(self.me, "dance", 5)
        elif x.startswith("🔥"):
            n = nm(r"(\d+)명 남았")
            B("운명의 시간", f"{n}명 남았어요 · 오늘 투표가 승부를 가려요", color=(255, 120, 60, 255), tint="#1a0500", dim=.5, shake=True)
        elif x.startswith("📊 투표 결과"):
            top = re.search(r"투표 결과: (\S+) (\d+)표", x)
            if top:
                B("투표 결과", f"최다 득표 · {top[1]} {top[2]}표", color=(255, 210, 90, 255), tint="#140c00", dim=.3)
                if top[1] in ids:
                    self.desk.fx(ids[top[1]], "surprise", 3)
        elif x.startswith("동점"):
            B("동점!", "아무도 처형되지 않아요", color=(220, 224, 235, 255), tint="#05070d", dim=.3)
        elif x.startswith("모두 기권"):
            B("전원 기권", "오늘은 아무도 처형되지 않아요", color=(220, 224, 235, 255), tint="#05070d", dim=.3)
        elif x.startswith("🙏"):
            n = nm(r"🙏 (\S+?)님이")
            B("살았다!", f"{n}님 생존", color=(120, 230, 140, 255), tint="#001405", dim=.35)
            if n in ids:
                self.desk.fx(ids[n], "dance", 3.5)
        elif x.startswith("🏛"):
            n = nm(r"🏛 (\S+?)님은")
            B("정치인 특권!", f"{n}님은 투표로 처형되지 않아요", color=(200, 160, 255, 255), tint="#0c0414", dim=.4, shake=True)
        elif x.startswith("💉"):
            n = nm(r"💉 (\S+?)님이")
            B("치료 성공!", f"의사가 {n}님을 살렸어요", color=(130, 235, 170, 255), tint="#00140a", dim=.4)
            if n in ids:
                self.desk.fx(ids[n], "jump", 2.5)
        elif x.startswith("💂"):
            n = nm(r"💂 (\S+?)님이")
            B("버텨 냈다!", f"{n}님은 군인", color=(170, 205, 255, 255), tint="#00081a", dim=.4, shake=True)
            if n in ids:
                self.desk.fx(ids[n], "jump", 2.5)
        elif x.startswith("🌅"):
            B("평화로운 밤", "아무도 죽지 않았어요", color=(255, 226, 170, 255), tint="#120a00", dim=.3)
        elif x.startswith("📰"):
            r = re.search(r"결과 (\S+?)님의 직업은 \[(\S+)\]", x)
            if r:
                maf = r[2] in core.MAFIA_TEAM
                B("특종!", f"{r[1]}님 = {r[2]}", color=(255, 80, 90, 255) if maf else (150, 200, 255, 255),
                  tint="#1a0003" if maf else "#00081a", dim=.45, shake=maf)
                if r[1] in ids:
                    self.desk.fx(ids[r[1]], "surprise" if maf else "jump", 3)

    def card_draw(self, me, n):
        """게임 시작 연출: 뒤집힌 카드 중 한 장을 고르면 내 직업 카드가 뒤집힘 (직업은 이미 정해져 있음)."""
        tk = self.tk
        from PIL import Image, ImageTk
        old = getattr(self, "cardwin", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        role, team = me["role"], core.ROLE_INFO.get(me["role"], ("town",))[0]
        self.card_hold, self.held = True, []
        self.desk.muted = True                                    # 카드 보는 동안 바탕화면 연출이 카드를 가리지 않게
        self.root.after(40000, self.release_hold)                  # 혹시 창이 안 닫혀도 40초 뒤엔 풀기
        W, H = self.px(760), self.px(520)
        w = self.cardwin = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        M = deskmod.MON                                           # 채팅창이 있는 모니터 가운데
        sx, sy = M["w"] or self.root.winfo_screenwidth(), M["h"] or self.root.winfo_screenheight()
        w.geometry(f"{W}x{H}+{M['x'] + (sx - W) // 2}+{M['y'] + (sy - H) // 2}")
        cv = tk.Canvas(w, width=W, height=H, bg="#121829", highlightthickness=2, highlightbackground="#d4af37")
        cv.pack(fill="both", expand=True)
        cw = self.px(120)
        back = deskmod.card_back_img(cw)
        front = deskmod.role_card_img(role, team, self.px(190))
        keep = []

        w._keep = keep                                            # 그림 참조를 창에 붙여 둠 (안 그러면 애니메이션이 끝난 뒤
                                                                  #  파이썬이 그림을 지워서 카드가 빈칸으로 보였음)

        def tkimg(im):
            ph = ImageTk.PhotoImage(im, master=self.root)
            keep.append(ph)
            return ph

        bph = tkimg(back)
        k = max(3, min(12, n or 3))                           # 카드 수 = 이번 판 인원 수
        sp = min(cw * .62, (W - self.px(70) - cw) / max(1, k - 1))   # 많으면 촘촘하게 겹쳐서 화면 안에
        cards = []
        cy = H * .5
        for i in range(k):
            ang = (i - (k - 1) / 2)
            tx, ty = W / 2 + ang * sp, cy + abs(ang) * self.px(6 if k > 8 else 8)
            it = cv.create_image(W / 2, H + cw, image=bph)
            cards.append(dict(it=it, tx=tx, ty=ty, x=W / 2, y=H + cw))
        title = cv.create_text(W / 2, self.px(46), text="🎴 직업 카드를 한 장 고르세요", fill="#f5e6b8",
                               font=self.f(17, True))
        hint = cv.create_text(W / 2, H - self.px(30), text="아무 카드나 클릭 · 8초 뒤 자동으로 뽑혀요",
                              fill="#8a93ad", font=self.f(9))
        st = dict(phase="deal", t=time.time(), pick=None)

        def close(_=None):
            if w.winfo_exists():
                w.destroy()
            self.release_hold()

        w.bind("<Destroy>", lambda e: self.root.after(10, self.release_hold) if e.widget is w else None)

        def pick(i):
            if st["phase"] != "deal":
                return
            st.update(phase="lift", t=time.time(), pick=i)
            cv.itemconfigure(hint, text="")
            cv.itemconfigure(title, text="두근두근…")

        for i, c in enumerate(cards):
            cv.tag_bind(c["it"], "<Button-1>", lambda e, i_=i: pick(i_))
            cv.tag_bind(c["it"], "<Enter>", lambda e, c_=c: c_.update(hv=-self.px(18)))
            cv.tag_bind(c["it"], "<Leave>", lambda e, c_=c: c_.update(hv=0))
        w.after(8000, lambda: pick(random.randrange(k)) if w.winfo_exists() else None)

        def glow_img(r):
            im = Image.new("RGBA", (r * 2, r * 2), (0, 0, 0, 0))
            from PIL import ImageDraw, ImageFilter
            g = ImageDraw.Draw(im)
            col = deskmod.CARD_TEAM.get(team, deskmod.CARD_TEAM["town"])[0]
            g.ellipse((r * .25, r * .25, r * 1.75, r * 1.75), fill=col + (170,))
            return im.filter(ImageFilter.GaussianBlur(r * .22))

        def reveal():
            if st.get("shown"):
                return
            st["shown"] = True
            cv.delete("all")
            w.lift()
            gl = cv.create_image(W * .34, H * .5, image=tkimg(glow_img(self.px(190))))
            cv.lower(gl)
            cv.create_image(W * .34, H * .5, image=tkimg(front))
            icon = core.ROLE_ICON.get(role, "")
            tcol = {"mafia": "#ff6b78", "jester": "#c48bf0"}.get(team, "#8fb8ff")
            x0 = W * .58
            cv.create_text(x0, H * .17, text=f"당신은 {icon} {role}입니다.", fill=tcol, anchor="w",
                           font=self.f(19, True))
            cv.create_text(x0, H * .27, text=me.get("desc") or core.ROLE_INFO[role][1], fill="#e8ecf6", anchor="nw",
                           width=W * .39, font=self.f(10))
            rel, line = core.ROLE_PAIR.get(role, ([], ""))
            if rel:
                cv.create_text(x0, H * .55, text="함께하면 좋은 카드", fill="#8a93ad", anchor="w", font=self.f(9, True))
                for j, r in enumerate(rel[:3]):
                    im = deskmod.role_card_img(r, core.ROLE_INFO[r][0], self.px(70))
                    cv.create_image(x0 + self.px(38) + j * self.px(82), H * .70, image=tkimg(im))
                cv.create_text(x0, H * .86, text=f"🤝 {line}", fill="#f5e6b8", anchor="w", width=W * .4,
                               font=self.f(10, True))
            if me.get("mates"):
                cv.create_text(W * .34, H * .93, text="동료: " + ", ".join(me["mates"]), fill="#ff9aa5",
                               font=self.f(10, True))
            cv.create_text(W - self.px(16), self.px(16), text="X", fill="#8a93ad", anchor="ne", font=self.f(12, True),
                           tags="x")
            cv.tag_bind("x", "<Button-1>", close)
            cv.bind("<Button-1>", close)
            w.after(12000, close)

        def tick():
            if not w.winfo_exists():
                return
            try:
                if not tick_body():
                    w.after(30, tick)
            except Exception:
                log_error("card_draw")
                try:
                    reveal()                                      # 애니메이션이 실패해도 결과 카드는 꼭 보여 주기
                except Exception:
                    log_error("card_reveal")
                    close()

        def tick_body():
            st["n"] = st.get("n", 0) + 1
            if st["n"] % 10 == 0:                                 # 바탕화면 효과 창에 가리지 않게
                w.lift()
                w.attributes("-topmost", True)
            el = time.time() - st["t"]
            ph = st["phase"]
            if ph == "deal":
                for i, c in enumerate(cards):
                    a = max(0, min(1, (el - i * .08) / .5))
                    e = 1 - (1 - a) ** 3
                    c["hy"] = c.get("hy", 0) + (c.get("hv", 0) - c.get("hy", 0)) * .35
                    cv.coords(c["it"], W / 2 + (c["tx"] - W / 2) * e, (H + cw) + (c["ty"] - H - cw) * e + c["hy"])
            elif ph == "lift":
                a = min(1, el / .7)
                e = 1 - (1 - a) ** 3
                for i, c in enumerate(cards):
                    if i == st["pick"]:
                        y0 = c["ty"] + c.get("hy", 0)
                        cv.coords(c["it"], c["tx"] + (W * .34 - c["tx"]) * e, y0 + (H * .5 - y0) * e)
                    else:
                        cv.coords(c["it"], c["tx"] + (c["tx"] - W / 2) * e * 1.6, c["ty"] + e * H)
                if a >= 1:
                    st.update(phase="flip", t=time.time())
            elif ph == "flip":
                a = min(1, el / .6)
                c = cards[st["pick"]]
                if a < .5:
                    sc = 1 - a * 2
                    src, ww = back, cw
                else:
                    sc = (a - .5) * 2
                    src, ww = front, self.px(190)
                if a < 1:
                    nw = max(2, int(src.width * sc))
                    cv.itemconfigure(c["it"], image=tkimg(src.resize((nw, src.height))))
                else:
                    reveal()
                    return True
            return False

        tick()

    def release_hold(self):
        """카드 창이 닫힘 → 모아 둔 채팅(직업 안내 포함)을 이제 보여 줌."""
        if not self.card_hold:
            return
        self.card_hold = False
        self.desk.muted = self.mini
        held, self.held = self.held, []
        for c in held:
            k = c["k"]
            if k == "sys":
                self.add_line("priv" if c.get("p") else "sys", c["x"])
            else:
                self.add_line(k, c["x"], c["n"], c.get("me"), c.get("re"))
        self._last_draw = None
        self._desk_key = None
        try:
            self.redraw(True)
        except Exception:
            pass

    def phase_effects(self, v):
        ph = v.get("phase")
        if ph == "vote" and self.prev_phase != "vote":
            self.desk.banner("투표 시간", "처형할 사람을 고르세요", color=(255, 214, 102, 255), tint="#120c00", dim=.25)
        if ph == "defense" and self.prev_phase != "defense":
            acc = next((p["id"] for p in v["players"] if p.get("n") == v.get("accused")), None)
            if acc:
                self.desk.fx(acc, "surprise", 3)
        if ph == "end" and self.prev_phase not in ("end", None) and v.get("winner"):
            win = v["winner"]
            B = self.desk.banner
            B("시민 승리!" if win == "시민" else "마피아 승리!", "직업이 공개됐어요",
              color=(120, 190, 255, 255) if win == "시민" else (255, 70, 86, 255),
              tint="#00081a" if win == "시민" else "#1a0003", dim=.5, shake=True)
            for p in v["players"]:
                team = "마피아" if p.get("r") in core.MAFIA_TEAM else "시민"
                self.desk.fx(p["id"], "dance" if team == win else "flat", 6)
        if ph == "night" and self.prev_phase != "night":
            self.desk.banner("Night Time", f"{v.get('day', 0)}번째 밤", color=(214, 226, 255, 255),
                             tint="#00051a", dim=0.5)
        if ph == "defense" and self.prev_phase != "defense":
            self.desk.banner("최후 변론", f"{v.get('accused', '')}님", color=(255, 196, 92, 255), tint="#140a00", dim=0.3)
        alive = {p["id"]: p["a"] for p in v["players"]}
        for p in v["players"]:
            if self.prev_alive.get(p["id"]) and not p["a"]:
                if p["id"] == self.me:
                    sub = "당신은 죽었습니다 · 이제 유령끼리만 대화할 수 있어요"
                else:
                    sub = f"{p['n']}님" + (f" ({p['r']})" if p.get("r") else "")
                if ph in ("verdict", "night", "end") and p.get("r") and p["id"] != self.me:   # 투표로 처형 → 정체 공개
                    if p["r"] in core.MAFIA_TEAM:
                        self.desk.banner("마피아 검거!", f"{p['n']}님의 정체는 {p['r']}", color=(255, 70, 86, 255),
                                         tint="#1a0003", dim=0.55, shake=True)
                    else:
                        self.desk.banner("시민이었다…", f"{p['n']}님은 {p['r']}였어요", color=(150, 180, 255, 255),
                                         tint="#00051a", dim=0.5)
                    continue
                self.desk.banner("사망", sub, color=(255, 70, 86, 255), tint="#1a0003", dim=0.5)
        self.prev_phase, self.prev_alive = ph, alive

    def desk_click(self, pid):
        if pid == self.me:                      # 내 캐릭터 → 채팅창을 앞으로
            try:
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                self.e_chat.focus_set()
            except Exception:
                pass
            return
        self.pick_target(pid)

    def chat_ready(self):
        return hasattr(self, "e_chat") and self.e_chat.winfo_exists()

    def focus_chat(self):
        """채팅칸에 포커스 — 이미 있거나 한글 조합 중이면 건드리지 않음 (건드리면 조합 중인 글자가 사라짐)."""
        try:
            if not self.chat_ready() or str(self.e_chat.cget("state")) != "normal":
                return
            if self.root.focus_get() is self.e_chat or ime_busy():
                return
            self.e_chat.focus_set()
        except Exception:
            pass

    def can_move_key(self):
        """입력칸이 비었고 한글 조합 중이 아닐 때만 방향키로 조종 (글 쓰는 중엔 커서 이동)."""
        if not self.chat_ready():
            return True
        return not self.e_chat.get() and not ime_busy()

    def key_walk(self, d, press, e=None):
        if not self.net:
            return
        if self.desk.ghost:                                # 👻 유령: 상하좌우로 떠다님
            if not press or self.can_move_key():
                self.desk.ghost_key("left" if d < 0 else "right", press)
                return "break" if press else None
            return
        if press:
            if not self.can_move_key():
                return
            if self._stop_job:
                self.root.after_cancel(self._stop_job)
                self._stop_job = None
            run = bool(e is not None and e.state & 0x1) or time.time() - self._rel.get(d, 0) < 0.3
            self.desk.walk(d, run)
            return "break"
        self._rel[d] = time.time()
        if self._stop_job:
            self.root.after_cancel(self._stop_job)
        self._stop_job = self.root.after(60, self._key_stop)

    def _key_stop(self):
        self._stop_job = None
        self.desk.stop()

    def key_jump(self, force=False):
        if self.desk.ghost and (force or self.can_move_key()):
            self.desk.ghost_key("up", True)
            return "break"
        me = ((self.view or {}).get("me") or {})
        if me.get("spin") and (force or self.can_move_key()):
            self.do_act("spin")                            # 🎰 내 룰렛 돌리기
            return "break"
        if self.net and (force or self.can_move_key()):
            self.desk.jump()
            return "break"

    def key_down(self):
        if self.desk.ghost and self.can_move_key():
            self.desk.ghost_key("down", True)
            return "break"
        if self.net and self.can_move_key() and ((self.view or {}).get("me") or {}).get("holder"):
            self.bomb_pass_ui()
            return "break"

    def bomb_pass_ui(self):
        """💣 건네기: 가까이 있는 사람(테두리 강조)에게. 판정은 방장이 최신 위치로."""
        me = ((self.view or {}).get("me") or {})
        if not me.get("holder"):
            return
        t = self.desk.nearest(self.me, me.get("btg") or [])
        if t is None:
            self.add_line("priv", "💣 더 가까이 가야 건넬 수 있어요 (← → 로 다가가기)")
            return
        self.do_act("bomb_pass", t)

    def refocus(self):
        """투명 창(캐릭터·Night Time 등)이 새로 생기며 가져간 키보드 포커스를 채팅창으로 돌려준다."""
        try:
            f = self.root.focus_get()
        except Exception:
            f = None
        if f is not None and f.winfo_toplevel() is not self.root and self.chat_ready():
            self.focus_chat()

    def pick_target(self, pid):
        v = self.view
        me = (v or {}).get("me")
        if not me or pid not in (me.get("targets") or []):
            return
        if me.get("ghost"):
            if self.wmode and me.get("whisper"):
                self.do_act("whisper", pid, self.wmode)
                self.wmode = None
            elif v["phase"] in ("day", "vote"):
                self.do_act("gpred", pid)
            return
        if v["phase"] == "night" and me.get("medium"):
            return True, "🔮 영매: 밤엔 유령들과 대화할 수 있어요 (유령 채팅)"
        if v["phase"] == "day":
            self.do_act("seduce", pid)
        elif v["phase"] == "night":
            self.do_act("night", pid)
        elif v["phase"] == "vote":
            self.do_act("vote", pid)

    def hit(self, x, y):
        for pid, cx, cy, r in self.cells:
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                return pid
        return None

    def on_motion(self, e):
        pid = self.hit(e.x, e.y)
        targets = set(((self.view or {}).get("me") or {}).get("targets") or [])
        h = pid if pid in targets else None
        self.cv.configure(cursor="hand2" if h else "")
        if h != self.hover:
            self.hover = h
            self.redraw()

    def on_click(self, e):
        self.focus_chat()
        v = self.view
        me = (v or {}).get("me")
        pid = self.hit(e.x, e.y)
        if pid is None:
            return
        if not me or pid not in (me.get("targets") or []):     # 고를 대상이 아니면 → 그 사람 장갑·전적 카드
            return self.profile_of_id(pid)
        self.pick_target(pid)

    def draw_actions(self):
        tk = self.tk
        v, lb = self.view, self.lobby
        me = (v or {}).get("me") or {}
        ph = v["phase"] if v else "lobby"
        hint = ""
        btns = []
        if v is None:
            if self.host:
                total = self.host.total
                hs = len(self.host.humans())
                hint = (f"사람 {hs}명 + AI {max(0, max(total, core.MIN_PLAYERS) - hs)}명  ·  난이도 {self.host.diff}: "
                        f"{core.DIFF_DESC[core.norm_diff(self.host.diff)]}  ·  반말 {'허용' if self.host.banmal else '안 함'} · 💣 {'켜짐' if self.host.bomb else '꺼짐'}")
                wait = self.host.waiting()
                if wait:
                    names = ", ".join(self.host.nick_of(w) for w in wait[:3]) + (" 외" if len(wait) > 3 else "")
                    hint = f"🕒 준비 기다리는 중: {names}  ·  모두 준비하면 시작할 수 있어요"
                start = (f"준비 {hs - 1 - len(wait)}/{hs - 1}", None, None) if wait else ("시작 ▶", self.host_start, ACCENT)
                btns = [("−", lambda: self.set_total(-1), SOFT), (f"총 {max(total, hs)}명", None, None),
                        ("+", lambda: self.set_total(1), SOFT), ("📋 직업", self.open_board, SOFT),
                        start, ("◀", lambda: self.toggle_diff(-1), SOFT, 1), (f"난이도 {self.host.diff}/7", None, None, 1),
                        ("▶", lambda: self.toggle_diff(1), SOFT, 1),
                        ("반말 " + ("ON" if self.host.banmal else "OFF"), self.toggle_banmal, SOFT, 1),
                        ("💣 " + ("ON" if self.host.bomb else "OFF"), self.toggle_bomb, SOFT, 1),
                        ("🧤", self.show_stats, SOFT, 1), ("📚", self.open_kb, SOFT, 1)]
            else:
                dd = f'{core.norm_diff((self.lobby or {}).get("diff", 4))}/7'
                if self.my_ready:
                    hint = f"🆗 준비 완료! 방장이 시작하길 기다려요  ·  난이도 {dd}"
                    btns = [("📋 직업판 보기", self.open_board, SOFT), ("🧤 티어판", self.show_stats, SOFT),
                            ("준비 취소", self.toggle_ready, SOFT)]
                else:
                    hint = f"준비 버튼을 눌러 주세요 👋  ·  난이도 {dd}: {core.DIFF_DESC.get(dd, '')}"
                    btns = [("📋 직업판 보기", self.open_board, SOFT), ("🧤 티어판", self.show_stats, SOFT),
                            ("🆗 준비", self.toggle_ready, ACCENT)]
        elif me.get("ghost") and ph in ("day", "vote", "night", "defense", "judge", "verdict", "morning"):
            frag = f"🌟 조각 {me.get('fragn', 0)}/3" if not me.get("whisper") else "🌟 속삭임 준비됨"
            gp = me.get("gpred")
            gpn = "없음" if gp == "none" else next((p["n"] for p in v["players"] if p["id"] == gp), "")
            stat = f"{frag} · 🔮 {me.get('gpts', 0)}점"
            if self.wmode and me.get("whisper") and ph in ("day", "vote"):
                hint = "👻 속삭일 대상을 클릭하세요 — " + ("이 사람을 의심하라고" if self.wmode == "sus" else "이 사람을 믿으라고")
                btns = [("취소", lambda: setattr(self, "wmode", None) or self.redraw(True), SOFT)]
            elif ph in ("day", "vote"):
                hint = (f"🔮 예언: 오늘 처형될 사람을 클릭 (지금: {gpn})" if gp else "🔮 예언: 오늘 처형될 사람을 클릭하세요") + \
                       f"  ·  {stat}  ·  방향키로 유령을 움직여 🌟를 모으세요"
                btns = [("🔮 처형 없음", lambda: self.do_act("gpred", "none"), SOFT)]
                if me.get("whisper"):                             # 줄이 넘치지 않게 둘째 줄로
                    btns += [("👻 의심하라", lambda: setattr(self, "wmode", "sus") or self.redraw(True), "#6b5bd6", 1),
                             ("👻 믿으라", lambda: setattr(self, "wmode", "safe") or self.redraw(True), "#6b5bd6", 1)]
            else:
                hint = f"👻 유령이에요. 방향키로 떠다니며 🌟 기억 조각을 모으세요  ·  {stat}"
        elif ph == "night":
            if me.get("act"):
                if me.get("picked") and not (me["role"] in ("마피아", "의사")):
                    hint = "선택 완료. 아침을 기다리세요."
                else:
                    hint = "🌙 " + me["act"] + ("  (바탕화면 캐릭터 클릭)" if getattr(self, "size_mode", "big") in ("nolist", "chat") else "  (아바타 클릭)")
                    btns = [("이번 밤은 안 씀", lambda: self.do_act("night", None), SOFT)]
            elif me.get("mchat"):
                hint = "🔪 마피아끼리 몰래 대화할 수 있어요."
            elif me:
                hint = "😴 밤입니다. 아침을 기다리세요." if me.get("alive") else "👻 유령끼리만 대화할 수 있어요."
        elif ph == "day" and me.get("act"):
            hint = me["act"] + ("  (바탕화면 캐릭터 클릭)" if getattr(self, "size_mode", "big") in ("nolist", "chat")
                                else "  (아바타 클릭)")
            btns = [("토론 끝", lambda: self.do_act("ready"), SOFT)] if not me.get("ready") else []
            if me.get("ext"):
                btns += [("🕒 +20초", lambda: self.do_act("extend", "+"), SOFT)]
        elif ph == "day" and me.get("jailed"):
            hint = "🔒 감옥에 있어요. 내일 아침에 풀려나요 (채팅은 읽기만)"
        elif ph == "day" and me.get("spin"):
            hint = "🎰 룰렛을 돌리세요! (↑ 키 또는 버튼 · 5초 뒤 자동)"
            btns = [("🎰 돌리기", lambda: self.do_act("spin"), ACCENT)]
        elif ph == "day" and me.get("holder"):
            hint = "💣 폭탄을 들고 있어요! ← → 로 다가가서 ↓ (또는 ▼ 버튼) 로 건네세요"
            btns = [("▼ 건네기", self.bomb_pass_ui, ACCENT)]
        elif ph == "day" and v.get("bomb"):
            hint = "💣 폭탄이 돌고 있어요! 들고 있는 사람에게서 도망치세요 (← → · Shift 달리기 · ↑ 점프)"
            btns = [("토론 끝 (💣 중)", None, None)]
        elif ph == "day":
            if me.get("alive"):
                if me.get("ready"):
                    hint = "● 토론 끝 표시함. 모두 누르면 바로 투표로 넘어가요."
                else:
                    hint = "💬 토론하세요. 이름을 넣어 말하면 AI 들도 반응해요."
                    btns = [("토론 끝", lambda: self.do_act("ready"), SOFT)]
                if me.get("ext"):                     # 하루 한 번: 시간 늘리기 / 줄이기
                    btns += [("🕒 +20초", lambda: self.do_act("extend", "+"), SOFT),
                             ("» −20초", lambda: self.do_act("extend", "-"), SOFT)]
        elif ph == "vote" and me.get("alive") and not me.get("targets") and (me.get("jailed") or me.get("novote")):
            hint = "🔒 감옥에 있어서 투표할 수 없어요" if me.get("jailed") else "🗳 오늘은 투표권이 없어요 (폭탄 패널티)"
        elif ph == "vote":
            if me.get("alive"):
                hint = ("🗳 처형할 사람의 바탕화면 캐릭터를 클릭하세요" if getattr(self, "size_mode", "big") in ("nolist", "chat") else "🗳 처형할 사람을 클릭하세요") \
                    + ("  (다시 클릭하면 변경)" if me.get("picked") else "  ·  🔒 몇 표인지는 마감 후 공개")
                btns = [("기권", lambda: self.do_act("vote", None), SOFT)]
        elif ph == "selfintro":
            if me.get("myturn"):
                hint = "🙋 내 차례! 채팅으로 한 줄 자기소개 해 주세요"
            elif v.get("turn"):
                hint = f"🙋 {v['turn']}님 자기소개 중… 첫인상을 잘 봐 두세요"
            else:
                hint = "🙋 자기소개 시간"
        elif ph == "defense":
            hint = ("🎤 당신의 최후 변론! 채팅으로 살려 달라고 호소하세요" if me.get("accused")
                    else f"🎤 {v.get('accused', '')}님의 최후 변론을 들어 주세요")
        elif ph == "judge":
            if me.get("act"):
                j = me.get("judge")
                hint = f"👍👎 {v.get('accused', '')}님 처형에 " + ("찬성했어요 (바꿀 수 있어요)" if j is True else
                                                                "반대했어요 (바꿀 수 있어요)" if j is False else "찬성 / 반대?")
                btns = [("👍 찬성" + (" ●" if j is True else ""), lambda: self.do_act("judge", True), "#b8434f"),
                        ("👎 반대" + (" ●" if j is False else ""), lambda: self.do_act("judge", False), "#3f6fb5")]
            elif me.get("accused"):
                hint = "🙏 다들 찬반을 고르는 중… 운명을 기다리세요"
        elif ph == "end":
            hint = "수고하셨어요! 이상했던 AI 말은 채팅 줄을 더블클릭해 🚩 표시해 주세요."
            if self.host:
                btns = [("대기실로 (다시 하기)", self.host_lobby, ACCENT)]
        if getattr(self, "size_mode", "big") == "chat":
            btns = [b for b in btns if b[1] is not None]
        if self.mini and v is None:                          # 몰래모드 대기실: 시작 버튼만
            btns = [b for b in btns if "시작" in b[0]]
        if self.mini and me and me.get("targets") and ph not in ("end", "lobby"):
            lab = {"vote": "🗳 투표할 사람 ▼", "night": "🌙 능력 대상 ▼"}.get(ph, "🎯 고르기 ▼")
            if me.get("ghost"):
                lab = "👻 속삭일 사람 ▼" if self.wmode else "🔮 예언 ▼"
            btns = [(lab, "PICK", SOFT)] + btns
        key = (hint, tuple(b[0] for b in btns), self.mini)
        self.l_hint.configure(text=hint)
        if key == self._act_key:
            return
        self._act_key = key
        for w in self.act_fr.winfo_children():
            w.destroy()
        rows = {}
        for b in btns:                                       # 4번째 값이 1이면 둘째 줄 (대기실 설정 버튼)
            r = b[3] if len(b) > 3 else 0
            if r not in rows:
                rows[r] = tk.Frame(self.act_fr, bg=BG)
                rows[r].pack(side="top", fill="x", pady=(0, self.px(3)))
        if self.view and not self.mini:                      # 게임 중엔 항상 투표판·티어판
            if 0 not in rows:
                rows[0] = tk.Frame(self.act_fr, bg=BG)
                rows[0].pack(side="top", fill="x")
            self.btn(rows[0], "🧤", self.open_tiers, SOFT, small=True).pack(side="right", padx=self.px(2))
            self.btn(rows[0], "🗳 투표판", self.open_votes, SOFT, small=True).pack(side="right", padx=self.px(2))
        order = sorted(btns, key=lambda b: 0 if "시작" in b[0] else 1)   # 시작 버튼은 먼저 오른쪽에 자리 잡기
        for b in order:
            text, cmd, col = b[:3]
            fr = rows[b[3] if len(b) > 3 else 0]
            if cmd is None:
                tk.Label(fr, text=text, bg=BG, fg=TXT, font=self.f(12, True)).pack(side="left", padx=self.px(8))
            elif cmd == "PICK":
                pb = self.btn(fr, text, None, col, small=True)
                pb.configure(command=lambda pb=pb: self.mini_pick(pb))
                pb.pack(side="left", padx=self.px(3))
            else:
                side = "right" if "시작" in text else "left"
                self.btn(fr, text, cmd, col, small=True).pack(side=side, padx=self.px(3))
        if self.upper_h is not None and not self.mini:
            self.root.after_idle(lambda: self.upper_h is not None and self.upper_h < self.upper_min()
                                 and self.set_upper(self.upper_min()))

    # ------------------------------------------------ 🗳 투표판
    def popup(self, attr, title, w=460, h=600):
        tk = self.tk
        old = getattr(self, attr, None)
        if old and old.winfo_exists():
            old.destroy()
        b = tk.Toplevel(self.root)
        setattr(self, attr, b)
        b.title(APP_NAME)                                  # 작업 표시줄엔 위장 이름만
        b.configure(bg=BG)
        b.attributes("-topmost", True)
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        bw, bh = self.px(w), min(self.px(h), self.root.winfo_screenheight() - self.px(80))
        b.geometry(f"{bw}x{bh}+{max(0, x - bw - self.px(10))}+{max(0, y)}")
        cv = tk.Canvas(b, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(b, command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        body = tk.Frame(cv, bg=BG)
        win = cv.create_window((self.px(12), self.px(10)), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: cv.configure(scrollregion=(0, 0, e.width, e.height + self.px(20))))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width - self.px(24)))
        b.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        b.bind("<Button-4>", lambda e: cv.yview_scroll(-1, "units"))
        b.bind("<Button-5>", lambda e: cv.yview_scroll(1, "units"))
        return b, body

    def chip(self, parent, text, col, fg=TXT):
        tk = self.tk
        f = tk.Frame(parent, bg=col)
        dot = tk.Label(f, text="●", bg=col, fg=self.color_of(text), font=self.f(9))
        dot.pack(side="left", padx=(self.px(4), 0))
        tk.Label(f, text=text, bg=col, fg=fg, font=self.f(9, True)).pack(side="left", padx=(self.px(2), self.px(6)),
                                                                          pady=self.px(1))
        return f

    KEYS = [
        ("🙈 몰래 하기", [("Ctrl + M", "몰래모드 켜기 / 끄기 (채팅창만 작게, 캐릭터·연출 숨김)"),
                       ("Ctrl + M 빠르게 두 번", "창을 작업 표시줄로 완전히 숨기기"),
                       ("Ctrl + M (숨긴 상태)", "다시 열기 — 다른 프로그램을 보고 있어도 됨"),
                       ("─ / □ 버튼", "몰래모드 켜기 / 펼치기")]),
        ("💬 채팅", [("Enter", "보내기"),
                    ("우클릭 (채팅 줄)", "└ 그 사람에게 답장"),
                    ("더블클릭 (채팅 줄)", "중요한 말 표시"),
                    ("↓ 새 메시지 버튼", "위로 올려 보다가 맨 아래로"),
                    ("채팅창 위 회색 막대 끌기", "채팅창 크기 조절 (더블클릭 = 다 펼치기)")]),
        ("🕹 캐릭터 (입력칸이 비었을 때)", [("← →", "걷기"), ("↑", "점프"),
                                     ("↓", "💣 폭탄 건네기 (들고 있을 때)"),
                                     ("← → ↑ ↓ (죽은 뒤)", "👻 유령으로 떠다니며 🌟 기억 조각 모으기")]),
        ("🖱 클릭", [("캐릭터·이름 클릭", "투표·능력 대상 고르기 / 대상이 아니면 그 사람 장갑·전적 카드"),
                    ("직업 칩 클릭", "직업 설명"), ("F1 · ? 버튼", "이 단축키 가이드")]),
    ]

    def open_keys(self):
        """? 단축키 가이드."""
        tk = self.tk
        _, body = self.popup("keywin", "? 단축키", 440, 560)
        tk.Label(body, text="? 단축키 가이드", bg=BG, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        tk.Label(body, text="F1 로 언제든 다시 볼 수 있어요", bg=BG, fg=SUB, font=self.f(9), anchor="w").pack(
            fill="x", pady=(0, self.px(6)))
        for title, rows in self.KEYS:
            tk.Label(body, text=title, bg=BG, fg=TXT, font=self.f(11, True), anchor="w").pack(fill="x", pady=(self.px(8), self.px(2)))
            card = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
            card.pack(fill="x")
            for k, d in rows:
                r = tk.Frame(card, bg=PANEL)
                r.pack(fill="x", padx=self.px(8), pady=self.px(3))
                tk.Label(r, text=k, bg="#eef1fb", fg="#3346c8", font=self.f(9, True), padx=self.px(6),
                         pady=self.px(1)).pack(side="left", anchor="n")
                tk.Label(r, text=d, bg=PANEL, fg=TXT, font=self.f(9), anchor="w", justify="left",
                         wraplength=self.px(230)).pack(side="left", fill="x", expand=True, padx=(self.px(8), 0))

    def open_kb(self):
        """📚 AI 노트: 지난 판들에서 쌓인 교훈 (방장 PC)."""
        tk = self.tk
        kb = core.KB(KBFILE)
        d = kb.d
        _, body = self.popup("kbwin", "📚 AI 노트", 470, 600)
        tk.Label(body, text="📚 AI 노트", bg=BG, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        tk.Label(body, text=f"지금까지 {d['games']}판에서 배운 것 — 다음 판 AI 들이 추리할 때 참고해요 (사람별 습관은 안 적음)",
                 bg=BG, fg=SUB, font=self.f(9), anchor="w", justify="left", wraplength=self.px(420)).pack(fill="x", pady=(0, self.px(8)))

        def sec(title, items, empty):
            tk.Label(body, text=title, bg=BG, fg=TXT, font=self.f(11, True), anchor="w").pack(fill="x", pady=(self.px(6), self.px(2)))
            card = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
            card.pack(fill="x")
            for t in items or [empty]:
                tk.Label(card, text=("•  " + t) if items else t, bg=PANEL, fg=TXT if items else SUB, font=self.f(9),
                         anchor="w", justify="left", wraplength=self.px(410)).pack(fill="x", padx=self.px(10), pady=self.px(2))
        w = d.get("wins", {})
        sec("📊 판 결과", [f"시민 {w.get('시민', 0)}승 · 마피아 {w.get('마피아', 0)}승"] if d["games"] else [], "아직 기록이 없어요")
        sec("🔎 통계로 본 패턴", kb.stat_lines(), "2판 이상 쌓이면 보여요")
        ls = sorted(d.get("lessons", []), key=lambda x: -(x.get("s", 1) + .3 * x.get("n", 1)))
        sec("💡 교훈 (Claude 가 판마다 정리 · 맞으면 점수↑ 틀리면 버림)",
            [f"{x['t']}  (확인 {x.get('n', 1)}번)" for x in ls[:20]], "Claude 연결(API 키)된 방장 PC 에서 판이 끝나면 쌓여요")
        sec("🙅 식상해서 피하는 말", kb.avoid(12), "아직 없어요")

        def reset():
            try:
                os.remove(KBFILE)
            except OSError:
                pass
            self.open_kb()
        self.btn(body, "노트 비우기", reset, SOFT, small=True).pack(anchor="e", pady=self.px(10))

    def open_votes(self):
        """🗳 투표판: 날짜별로 누가 누구를 찍었는지 · 찬반 · 결과."""
        tk = self.tk
        v = self.view or {}
        _, body = self.popup("vboard", "🗳 투표판", 470, 640)
        tk.Label(body, text="🗳 투표판", bg=BG, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        tk.Label(body, text="끝난 투표만 보여요. 투표 중에는 비공개 (소신 투표)", bg=BG, fg=SUB, font=self.f(9),
                 anchor="w").pack(fill="x", pady=(0, self.px(8)))
        vl = v.get("vlog") or []
        if not vl:
            tk.Label(body, text="아직 끝난 투표가 없어요.", bg=BG, fg=SUB, font=self.f(10)).pack(pady=self.px(20))
            return
        for day in reversed(vl):
            card = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
            card.pack(fill="x", pady=self.px(4))
            head = tk.Frame(card, bg=PANEL)
            head.pack(fill="x", padx=self.px(10), pady=(self.px(6), self.px(2)))
            tk.Label(head, text=f"{day['day']}일째 투표", bg=PANEL, fg=TXT, font=self.f(11, True)).pack(side="left")
            if day.get("result"):
                rc = RED if day["result"].startswith("처형") else "#2f9e44"
                tk.Label(head, text=f"{day['target']} → {day['result']}", bg=PANEL, fg=rc, font=self.f(10, True)).pack(side="right")
            got = {}
            for who, tg in day["votes"]:
                got.setdefault(tg, []).append(who)
            mx = max([len(w) for k, w in got.items() if k] + [1])
            for tg, ws in sorted(got.items(), key=lambda kv: (kv[0] is None, -len(kv[1]))):
                row = tk.Frame(card, bg=PANEL)
                row.pack(fill="x", padx=self.px(10), pady=self.px(2))
                lab = tg or "기권"
                tk.Label(row, text=lab, bg=PANEL, fg=SUB if tg is None else TXT, width=7, anchor="w",
                         font=self.f(10, True)).pack(side="left")
                bar = tk.Canvas(row, bg=PANEL, highlightthickness=0, width=self.px(60), height=self.px(14))
                bar.pack(side="left")
                if tg:
                    bar.create_rectangle(0, self.px(3), self.px(56) * len(ws) / mx, self.px(12), fill=self.color_of(tg), outline="")
                tk.Label(row, text=f"{len(ws)}", bg=PANEL, fg=SUB, font=self.f(9, True)).pack(side="left", padx=(self.px(2), self.px(6)))
                wrap = tk.Frame(row, bg=PANEL)
                wrap.pack(side="left", fill="x", expand=True)
                for i_, w_ in enumerate(ws):
                    self.chip(wrap, w_, SOFT).grid(row=i_ // 3, column=i_ % 3, sticky="w", padx=self.px(2), pady=self.px(1))
            if day.get("judge"):
                jr = tk.Frame(card, bg=PANEL)
                jr.pack(fill="x", padx=self.px(10), pady=(self.px(4), self.px(8)))
                ys = [n for n, y in day["judge"] if y]
                ns = [n for n, y in day["judge"] if not y]
                tk.Label(jr, text=f"찬반 — 👍 {len(ys)}: " + (", ".join(ys) or "-"), bg=PANEL, fg="#c2410c",
                         font=self.f(9), anchor="w", justify="left", wraplength=self.px(400)).pack(fill="x")
                tk.Label(jr, text=f"         👎 {len(ns)}: " + (", ".join(ns) or "-"), bg=PANEL, fg="#1d4ed8",
                         font=self.f(9), anchor="w", justify="left", wraplength=self.px(400)).pack(fill="x")

    # ------------------------------------------------ 🧤 티어판
    def open_tiers(self):
        """🧤 티어판: 내 장갑 · 다음 티어까지 · 장갑 단계표 · 이 방 사람들 장갑."""
        tk = self.tk
        s = self.my_stats()
        g, w = s["games"], s["wins"]
        cur = core.tier_of(g, w)
        t = core.TIER[cur]
        _, body = self.popup("tboard", "🧤 티어판", 470, 700)
        tk.Label(body, text="🧤 장갑 티어", bg=BG, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        tk.Label(body, text="승률로 장갑 색이 정해져요. 전적은 내 PC 에 저장돼서 누가 방장이든 이어져요.",
                 bg=BG, fg=SUB, font=self.f(9), anchor="w").pack(fill="x", pady=(0, self.px(8)))
        # 내 카드
        card = tk.Frame(body, bg=PANEL, highlightthickness=2, highlightbackground="#%02x%02x%02x" % t["color"])
        card.pack(fill="x", pady=self.px(4))
        top = tk.Frame(card, bg=PANEL)
        top.pack(fill="x", padx=self.px(12), pady=self.px(10))
        ph = self.glove_photo(cur, self.px(64))
        if ph is not None:
            tk.Label(top, image=ph, bg=PANEL).pack(side="left")
        info = tk.Frame(top, bg=PANEL)
        info.pack(side="left", fill="x", expand=True, padx=self.px(12))
        tk.Label(info, text=f"{self.nick or '나'}  ·  {t['name']}", bg=PANEL, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        wr = f"{w * 100 / g:.0f}%" if g else "-"
        tk.Label(info, text=f"{g}판 {w}승 {g - w}패  ·  승률 {wr}  ·  연승 {s['streak']} (최고 {s['best']})", bg=PANEL, fg=SUB,
                 font=self.f(10), anchor="w").pack(fill="x")
        tk.Label(info, text="🎯 " + core.next_tier_hint(g, w), bg=PANEL, fg=GOLD, font=self.f(10, True), anchor="w").pack(fill="x")
        rec = s["recent"][-15:]
        if rec:
            rr = tk.Frame(card, bg=PANEL)
            rr.pack(fill="x", padx=self.px(12), pady=(0, self.px(8)))
            tk.Label(rr, text="최근", bg=PANEL, fg=SUB, font=self.f(9)).pack(side="left", padx=(0, self.px(6)))
            for r_ in rec:
                tk.Label(rr, text="승" if r_ else "패", bg="#2f9e44" if r_ else "#adb5bd", fg="white",
                         font=self.f(8, True), width=2).pack(side="left", padx=1)
        ex = []
        if s.get("vtot"):
            ex.append(f"🎯 투표 정확도 {s['vhit'] * 100 // s['vtot']}% ({s['vhit']}/{s['vtot']})")
        if s.get("mvp"):
            ex.append("🏅 " + " ".join(f"{k_} ×{v_}" for k_, v_ in s["mvp"].items()))
        if s.get("gpts"):
            ex.append(f"🔮 유령 예언 {s['gpts']}점")
        if ex:
            tk.Label(card, text="   ".join(ex), bg=PANEL, fg=TXT, font=self.f(9, True), anchor="w", justify="left",
                     wraplength=self.px(560)).pack(fill="x", padx=self.px(12), pady=(0, self.px(6)))
        bd = [(d_, v_) for d_, v_ in s["by_diff"].items() if v_[0]]
        if bd:
            tk.Label(card, text="난이도별  " + "   ".join(f"{'Lv' + d_ if d_.isdigit() else d_}: {v_[1]}승 / {v_[0]}판"
                                                for d_, v_ in sorted(bd, key=lambda x: (not x[0].isdigit(), x[0]))), bg=PANEL, fg=SUB,
                     font=self.f(9), anchor="w").pack(fill="x", padx=self.px(12), pady=(0, self.px(8)))
        # 단계표
        tk.Label(body, text="장갑 단계", bg=BG, fg=TXT, font=self.f(11, True), anchor="w").pack(fill="x", pady=(self.px(10), self.px(4)))
        for k, n, c, r, gm in reversed(core.TIERS):
            row = tk.Frame(body, bg=PANEL if k != cur else "#fff7db", highlightthickness=1,
                           highlightbackground=LINE if k != cur else "#%02x%02x%02x" % c)
            row.pack(fill="x", pady=self.px(2))
            ph = self.glove_photo(k, self.px(30))
            if ph is not None:
                tk.Label(row, image=ph, bg=row["bg"]).pack(side="left", padx=self.px(8), pady=self.px(4))
            tk.Label(row, text=n, bg=row["bg"], fg=TXT, font=self.f(11, True), width=8, anchor="w").pack(side="left")
            cond = "배치 중 (5판 미만)" if r is None else (f"승률 {int(r * 100)}% 이상" if r else "승률 40% 미만") + \
                (f" · {gm}판 이상" if gm > 5 else "")
            tk.Label(row, text=cond, bg=row["bg"], fg=SUB, font=self.f(9), anchor="w").pack(side="left", fill="x", expand=True)
            if k == cur:
                tk.Label(row, text="← 나", bg=row["bg"], fg=GOLD, font=self.f(10, True)).pack(side="right", padx=self.px(8))
        # 이 방 사람들
        v, lb = self.view, self.lobby or {}
        ppl = [(p["n"], p.get("tier"), p.get("ai")) for p in (v or {}).get("players", [])] or \
              [(m_["nick"], m_.get("tier"), False) for m_ in lb.get("members", [])]
        if ppl:
            tk.Label(body, text="이 방 장갑", bg=BG, fg=TXT, font=self.f(11, True), anchor="w").pack(fill="x", pady=(self.px(10), self.px(4)))
            grid = tk.Frame(body, bg=BG)
            grid.pack(fill="x")
            for i_, (n_, tr, ai) in enumerate(ppl):
                cell = tk.Frame(grid, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
                cell.grid(row=i_ // 3, column=i_ % 3, sticky="ew", padx=self.px(2), pady=self.px(2))
                ph = self.glove_photo(tr or "white", self.px(22))
                if ph is not None:
                    tk.Label(cell, image=ph, bg=PANEL).pack(side="left", padx=self.px(4))
                inf = tk.Frame(cell, bg=PANEL)
                inf.pack(side="left", pady=self.px(3))
                tk.Label(inf, text=n_[:7] + (" ·AI" if ai else ""), bg=PANEL, fg=TXT, font=self.f(9, True), anchor="w").pack(fill="x")
                rc = None if ai else self.rec_of(n_)
                sub_ = core.TIER.get(tr or "white", {}).get("name", "") if ai or not rc or not rc.get("g") else \
                    f"{rc['g']}판 {rc['w'] * 100 // rc['g']}%"
                tk.Label(inf, text=sub_, bg=PANEL, fg=SUB, font=self.f(8), anchor="w").pack(fill="x")
                for w_ in (cell, inf, *inf.winfo_children(), *cell.winfo_children()):
                    w_.configure(cursor="hand2")
                    w_.bind("<Button-1>", lambda e, a_=(n_, tr, ai): self.open_profile(*a_))
            for c_ in range(3):
                grid.grid_columnconfigure(c_, weight=1)

    # ------------------------------------------------ 직업판
    def board_state(self):
        """→ (총 인원, 끈 직업, 방장이 바꿀 수 있나, 진행 중인가)"""
        v, lb = self.view, self.lobby or {}
        if v:
            return len(v["players"]), set(lb.get("off", [])), False, True
        if self.host:
            return max(self.host.total, len(self.host.humans()), core.MIN_PLAYERS), set(self.host.off), True, False
        total = max(lb.get("total", 6), len(lb.get("members", [])), core.MIN_PLAYERS)
        return total, set(lb.get("off", [])), False, False

    def open_board(self):
        tk = self.tk
        if getattr(self, "board", None) and self.board.winfo_exists():
            self.board.lift()
            return
        b = self.board = tk.Toplevel(self.root)
        b.title(APP_NAME)
        b.configure(bg=BG)
        b.attributes("-topmost", True)
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        bw = self.px(520)
        bh = min(self.px(720), self.root.winfo_screenheight() - self.px(80))
        b.geometry(f"{bw}x{bh}+{max(0, x - bw - self.px(10))}+{max(0, y)}")
        self._board_key = None
        cv = tk.Canvas(b, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(b, command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        self.board_body = tk.Frame(cv, bg=BG)
        win = cv.create_window((self.px(14), self.px(12)), window=self.board_body, anchor="nw")
        self.board_body.bind("<Configure>", lambda e: cv.configure(scrollregion=(0, 0, e.width, e.height + self.px(24))))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width - self.px(28)))
        b.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        b.bind("<Button-4>", lambda e: cv.yview_scroll(-1, "units"))
        b.bind("<Button-5>", lambda e: cv.yview_scroll(1, "units"))
        self.refresh_board()

    def refresh_board(self):
        b = getattr(self, "board", None)
        if not b or not b.winfo_exists():
            return
        total, off, editable, started = self.board_state()
        key = (total, tuple(sorted(off)), editable, started)
        if key != self._board_key:
            self._board_key = key
            self.draw_board(total, off, editable, started)
        self.root.after(800, self.refresh_board)

    def draw_board(self, total, off, editable, started):
        tk = self.tk
        fr = self.board_body
        for w in fr.winfo_children():
            w.destroy()
        roles = core.role_plan(total, off)
        real = None
        if started and self.view and self.view.get("roles"):
            real = {}
            for part in self.view["roles"].split(" · "):
                m_ = re.match(r"(.+?)(\d*)$", part)
                real[m_.group(1)] = int(m_.group(2) or 1)
        on = lambda r: r not in off and total >= core.OPTIONAL.get(r, 0)   # noqa: E731
        hpool = [r for r in core.HELPERS if on(r)]
        hn = sum(r in core.HELPERS for r in roles)
        team = sum(r in core.MAFIA_TEAM for r in roles)
        tk.Label(fr, text=f"📋 직업판  ·  총 {total}명", bg=BG, fg=TXT, font=self.f(14, True), anchor="w").pack(fill="x")
        sub = ("이번 판 직업이에요." if started else
               "방장이 추가 직업을 켜고 끌 수 있어요. 꺼진 자리는 시민(마피아 팀은 마피아)으로 채워져요." if editable
               else "방장이 정한 이번 판 직업이에요.")
        tk.Label(fr, text=f"이번 판: {self.view['roles']}" if real else f"구성: {core.plan_text(total, off)}",
                 bg=BG, fg=TXT, font=self.f(9, True), anchor="w", justify="left",
                 wraplength=self.px(480)).pack(fill="x")
        tk.Label(fr, text=f"마피아 팀 {team}명 · 시민 팀 {total - team}명   {sub}", bg=BG, fg=SUB, font=self.f(9),
                 anchor="w", justify="left", wraplength=self.px(480)).pack(fill="x", pady=(0, self.px(8)))
        for role in core.BOARD_ORDER:
            cnt = roles.count(role)
            rand = ""
            if real is not None:
                cnt = real.get(role, 0)
            elif role in core.HELPERS and on(role) and len(hpool) > hn:
                rand, cnt = "랜덤 후보", 0
            elif role in core.RAND_TOWN and on(role):
                rand, cnt = "🎲 랜덤 후보", 0
            need = core.OPTIONAL.get(role)
            is_mafia = core.ROLE_INFO[role][0] == "mafia"
            is_j = core.ROLE_INFO[role][0] == "jester"
            row = tk.Frame(fr, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
            row.pack(fill="x", pady=self.px(2))
            dim = cnt == 0 and not rand
            head = tk.Frame(row, bg=PANEL)
            head.pack(fill="x", padx=self.px(10), pady=(self.px(5), 0))
            tk.Label(head, text=f"{core.ROLE_ICON.get(role, '')} {role}", bg=PANEL,
                     fg=("#a0a6b4" if dim else (RED if is_mafia else TXT)), font=self.f(11, True)).pack(side="left")
            tk.Label(head, text=" 마피아 팀 " if is_mafia else (" 중립 " if is_j else " 시민 팀 "),
                     bg="#fde2e4" if is_mafia else ("#efe3fa" if is_j else "#e2ecfd"),
                     fg=RED if is_mafia else ("#8e44ad" if is_j else ACCENT), font=self.f(8, True)).pack(
                side="left", padx=self.px(6))
            if rand:
                tk.Label(head, text=rand, bg=PANEL, fg="#8e44ad", font=self.f(9, True)).pack(side="right")
            elif cnt:
                tk.Label(head, text=f"× {cnt}", bg=PANEL, fg=TXT, font=self.f(11, True)).pack(side="right")
            elif need and role in off:
                tk.Label(head, text="꺼짐", bg=PANEL, fg="#a0a6b4", font=self.f(9, True)).pack(side="right")
            elif need:
                tk.Label(head, text=f"{need}인부터", bg=PANEL, fg="#a0a6b4", font=self.f(9, True)).pack(side="right")
            if editable and need:
                var = tk.BooleanVar(value=role not in off)
                tk.Checkbutton(head, text="사용", variable=var, bg=PANEL, fg=SUB, activebackground=PANEL,
                               selectcolor=PANEL, font=self.f(9), cursor="hand2",
                               command=lambda r_=role, v_=var: self.toggle_role(r_, v_.get())).pack(side="right",
                                                                                                padx=self.px(8))
            tk.Label(row, text=core.ROLE_INFO[role][1], bg=PANEL, fg="#a0a6b4" if dim else SUB, font=self.f(9),
                     anchor="w", justify="left", wraplength=self.px(470)).pack(fill="x", padx=self.px(10),
                                                                              pady=(0, self.px(2)))
            tags = tk.Frame(row, bg=PANEL)
            tags.pack(fill="x", padx=self.px(10), pady=(0, self.px(6)))
            for t in core.ROLE_TRAITS.get(role, []):
                tk.Label(tags, text=t, bg="#f1f3f8", fg="#a0a6b4" if dim else "#4b5163", font=self.f(8),
                         padx=self.px(5), pady=self.px(1)).pack(side="left", padx=(0, self.px(4)))

    def toggle_role(self, role, on):
        h = self.host
        if not h or h.game:
            return
        (h.off.discard if on else h.off.add)(role)
        self.st["roles_off"] = sorted(h.off)
        write_json(SETTINGS, self.st)
        h.last_lobby = 0
        self._board_key = None
        self._act_key = None

    # ------------------------------------------------ 방장 조작
    def toggle_bomb(self):
        h = self.host
        if not h or h.game:
            return
        h.bomb = not h.bomb
        self.st["bomb"] = h.bomb
        write_json(SETTINGS, self.st)
        h.last_lobby = 0
        self._act_key = None

    def toggle_banmal(self):
        h = self.host
        if not h or h.game:
            return
        h.banmal = not h.banmal
        self.st["banmal"] = h.banmal
        write_json(SETTINGS, self.st)
        h.last_lobby = 0
        self._act_key = None

    def set_total(self, d):
        h = self.host
        hs = len(h.humans())
        h.total = max(core.MIN_PLAYERS, hs, min(core.MAX_PLAYERS, max(h.total, hs) + d))
        h.last_lobby = 0
        self._act_key = None

    def host_start(self):
        if not self.host.start():
            self.add_line("priv", "아직 준비 안 한 사람이 있어요.")
        self._act_key = None

    def host_lobby(self):
        self.host.back_to_lobby()
        self.view, self.gid = None, ""
        self.add_line("sys", "— 대기실로 돌아왔어요 —")
        self._act_key = None

    # ------------------------------------------------ 종료
    def save_pos(self):
        try:
            self.st["x"], self.st["y"] = self.root.winfo_x(), self.root.winfo_y()
            write_json(SETTINGS, self.st)
        except Exception:
            pass

    def leave(self):
        if self.net:
            self.net.send(dict(t="bye", id=self.me))
            self.net.close()
        self.net = self.host = None
        self.lobby = self.view = None
        self.desk.clear()
        self._desk_key = None
        if self.mini and getattr(self, "_geo_full", None):     # 시작 화면은 원래 크기로 (몰래모드 설정은 유지)
            self.root.geometry(f"{self._geo_full[0]}x{self._geo_full[1]}")
        self.save_pos()
        self.build_start()

    def quit(self):
        if self.net:
            self.net.send(dict(t="bye", id=self.me))
            self.net.close()
        self.save_pos()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def ime_busy():
    """한글 조합 중인가 (Windows)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        u, imm, vp = ctypes.windll.user32, ctypes.windll.imm32, ctypes.c_void_p
        u.GetFocus.restype = vp
        imm.ImmGetContext.restype, imm.ImmGetContext.argtypes = vp, [vp]
        imm.ImmGetCompositionStringW.argtypes = [vp, ctypes.c_uint32, vp, ctypes.c_uint32]
        imm.ImmReleaseContext.argtypes = [vp, vp]
        h = u.GetFocus()
        c = imm.ImmGetContext(h)
        if not c:
            return False
        n = imm.ImmGetCompositionStringW(c, 0x8, None, 0)
        imm.ImmReleaseContext(h, c)
        return n > 0
    except Exception:
        return False


def dpi_aware():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


if __name__ == "__main__":
    dpi_aware()
    App().run()
