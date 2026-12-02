# -*- coding: utf-8 -*-
"""마피아 게임 엔진 + AI 플레이어 (화면·네트워크와 분리. 방장 PC에서만 돈다).

- Game: 직업 배분, 밤/아침/토론/투표/처형 진행, 승리 판정, 플레이어별 화면 정보(view)
- Brain: AI 한 명의 머리. '무엇을 할지'는 규칙(휴리스틱)으로 정하고,
         '어떻게 말할지'는 페르소나 문장 틀 또는 (설정 시) Claude API 가 다듬는다.
"""
import json
import math
import os
import queue
import time
import random
import re

# ---------------------------------------------------------------- 직업

ROLE_INFO = {
    "마피아": ("mafia", "밤마다 동료와 함께 한 명을 제거합니다. 마피아끼리는 서로를 알고, 밤에 마피아 채팅을 씁니다."),
    "스파이": ("mafia", "마피아 편. 밤마다 한 명의 직업을 알아냅니다. 마피아를 찾으면 접선해 마피아 채팅에 들어갑니다."),
    "경찰": ("town", "밤마다 한 명을 조사해 마피아인지 아닌지 알아냅니다. (스파이는 '마피아 아님'으로 나와요)"),
    "의사": ("town", "밤마다 한 명을 골라 마피아의 공격에서 살립니다. 자신도 고를 수 있어요."),
    "기자": ("town", "게임 중 딱 한 번, 둘째 밤부터 한 명을 취재해 다음 날 아침 그 사람의 직업을 모두에게 공개합니다."),
    "군인": ("town", "마피아의 공격을 한 번 버텨 냅니다. 버티면 군인임이 모두에게 공개돼요."),
    "정치인": ("town", "투표할 때 2표로 계산되고, 투표로는 처형되지 않습니다. (처형될 상황이면 정치인임이 공개돼요)"),
    "영매": ("town", "밤마다 유령 채팅을 보고 죽은 사람들과 대화할 수 있습니다. (낮에는 유령 채팅을 읽기만)"),
    "마담": ("mafia", "마피아 편. 낮에 한 명을 유혹하면 그 사람은 그날 밤 능력을 못 씁니다. 처음부터 마피아와 서로 알아요."),
    "시민": ("town", "능력은 없지만 토론과 투표로 마피아를 찾아냅니다."),
    "사기꾼": ("mafia", "마피아 편. 경찰이 조사하면 '마피아 아님'으로 나옵니다. 처음부터 마피아와 서로 알아요. 가짜 경찰 행세로 판을 흔드세요."),
    "인사팀": ("mafia", "마피아 편. 게임 중 딱 한 번, 둘째 밤부터 한 명을 골라 다음 날 아침 '인사발령' 공지로 그 사람의 직업을 모두에게 공개합니다. 처음부터 마피아와 서로 알아요."),
    "연인": ("town", "시민 편. 다른 연인 한 명이 누군지 알고 시작합니다. 둘 중 한 명이 밤에 마피아에게 공격받으면 다른 한 명이 대신 희생해요. (한 번)"),
    "성직자": ("town", "시민 편. 게임 중 딱 한 번, 둘째 밤부터 죽은 사람 한 명을 골라 다음 날 아침 부활시킵니다."),
    "월급루팡": ("jester", "중립. 투표로 처형되면 혼자 승리(퇴사 성공)! 일부러 수상하게 굴어 처형당하세요. 경찰 조사엔 '마피아 아님'으로 나와요."),
}
ROLE_ICON = {"마피아": "🔪", "스파이": "🕶", "마담": "💋", "경찰": "🚓", "의사": "💉", "기자": "📰",
             "군인": "💂", "정치인": "🏛", "영매": "🔮", "시민": "🙂",
             "사기꾼": "🎭", "인사팀": "📢", "연인": "💕", "성직자": "⛪", "월급루팡": "🃏"}
MAFIA_TEAM = ("마피아", "스파이", "마담", "사기꾼", "인사팀")
MAFIA_KNOWN = ("마피아", "마담", "사기꾼", "인사팀")      # 처음부터 서로 알고 마피아 채팅을 함께 씀 (스파이는 접선해야)
# 함께하면 좋은 직업 (카드 뽑기 화면)
ROLE_PAIR = {
    "마피아": (["스파이", "사기꾼"], "동료와 접선해 경찰부터 노려 보세요"),
    "스파이": (["마피아"], "마피아를 먼저 찾아 접선하면 판이 기울어요"),
    "마담": (["마피아"], "경찰·의사를 유혹해 밤 능력을 묶어 주세요"),
    "사기꾼": (["마피아", "인사팀"], "가짜 경찰로 시민을 흔들어 마피아를 지켜 주세요"),
    "인사팀": (["마피아", "사기꾼"], "인사발령으로 경찰을 드러내면 마피아가 처리해요"),
    "경찰": (["의사", "기자"], "의사와 협력해 조사 결과를 끝까지 지켜 내세요"),
    "의사": (["경찰", "군인"], "경찰이라 밝힌 사람을 지켜 주세요"),
    "기자": (["경찰", "영매"], "특종 한 방으로 토론의 흐름을 바꿔 보세요"),
    "군인": (["의사", "경찰"], "일부러 눈에 띄어 마피아의 공격을 받아 내세요"),
    "정치인": (["경찰", "시민"], "2표로 투표 흐름을 이끌어 주세요"),
    "영매": (["기자", "성직자"], "죽은 사람들의 이야기를 산 사람에게 전해 주세요"),
    "성직자": (["경찰", "의사"], "중요한 사람이 쓰러지면 기적으로 되살리세요"),
    "연인": (["연인", "의사"], "서로 믿을 수 있는 짝과 함께 마피아를 몰아가세요"),
    "시민": (["경찰", "정치인"], "근거를 모아 투표로 마피아를 잡아내세요"),
    "월급루팡": (["시민"], "적당히 수상하게 굴어 처형당하면 혼자 승리!"),
}

# 🧤 장갑 티어 (승률 기준). (키, 이름, 색, 최소 승률, 최소 판수)
TIERS = [
    ("white", "하얀 장갑", (236, 236, 240), None, 0),      # 배치 중 (5판 미만)
    ("red", "빨간 장갑", (232, 84, 76), 0.0, 5),
    ("yellow", "노란 장갑", (246, 196, 48), .40, 5),
    ("green", "초록 장갑", (78, 186, 106), .48, 5),
    ("blue", "파란 장갑", (74, 143, 231), .55, 10),
    ("purple", "보라 장갑", (155, 107, 227), .62, 15),
    ("star", "별 장갑", (255, 180, 0), .70, 20),
]
TIER = {k: dict(key=k, name=n, color=c, rate=r, games=g) for k, n, c, r, g in TIERS}
PLACEMENT = 5
DIFFS = (1, 2, 3, 4, 5, 6, 7)                               # 난이도 1(쉬움) ~ 7(어려움)
DIFF_DESC = {1: "아주 순한 AI · 감으로 막 찍어요", 2: "순한 AI 위주 · 추리형은 많아야 1명",
             3: "보통보다 살짝 느슨 · 가끔 기권", 4: "추리형 AI 2명 이상 + 근거 있는 말",
             5: "추리형 더 많이 · 덜 흔들림", 6: "전원 추리형 · 뾰족한 AI, 전부 Sonnet",
             7: "최강: 전원 추리형 · 감 거의 없이 근거로만 · 기권 거의 없음"}
DIFF_OLD = {"하": 2, "중": 4, "상": 6}


def norm_diff(d):
    """옛 '하/중/상' 이나 문자열 숫자도 1~7 로."""
    if d in DIFF_OLD:
        return DIFF_OLD[d]
    try:
        return max(1, min(7, int(d)))
    except (TypeError, ValueError):
        return 4


def diff_band(d):
    d = norm_diff(d)
    return "하" if d <= 2 else ("상" if d >= 6 else "중")


def tier_of(games, wins):
    """승률로 장갑 티어. 판수가 적으면 배치 중(하얀 장갑), 높은 티어는 판수 조건도 있음."""
    if games < PLACEMENT:
        return "white"
    wr = wins / games
    best = "red"
    for k, _, _, r, g in TIERS[1:]:
        if wr >= r and games >= g:
            best = k
    return best


def next_tier_hint(games, wins):
    """다음 티어까지 남은 것 (한 줄)."""
    if games < PLACEMENT:
        return f"배치까지 {PLACEMENT - games}판"
    cur = tier_of(games, wins)
    keys = [t[0] for t in TIERS]
    i = keys.index(cur)
    if i + 1 >= len(keys):
        return "최고 티어"
    k, n, _, r, g = TIERS[i + 1]
    need = []
    if wins / games < r:
        w = 0
        while (wins + w) / (games + w) < r:
            w += 1
        need.append(f"연속 {w}승")
    if games < g:
        need.append(f"{g - games}판 더")
    return f"{n}까지 " + (" · ".join(need) or "조금만 더")


def ai_tier(skill, diff="중"):
    """AI 는 추리 실력대로 장갑 색."""
    if skill >= 4:
        return "star" if diff == "상" else "purple"
    return {1: "yellow", 2: "green", 3: "blue"}.get(skill, "green")
MIN_PLAYERS, MAX_PLAYERS = 4, 12
# 직업 특성 태그 (직업판 · 팝업에 표시)
ROLE_TRAITS = {
    "마피아": ["🌙 밤마다 1명 제거", "🤝 동료 마피아·마담을 앎", "💬 밤에 마피아 채팅"],
    "스파이": ["🌙 밤마다 직업 1명 확인", "🤝 마피아를 찾으면 접선", "🚓 경찰 조사엔 '마피아 아님'"],
    "마담": ["🌞 낮에 1명 유혹 (하루 1번)", "🔒 유혹당한 사람은 그날 밤 능력 못 씀", "🤝 처음부터 마피아와 서로 앎"],
    "경찰": ["🌙 밤마다 1명 조사", "결과: 마피아 / 마피아 아님", "🚨 밝히면 마피아의 표적"],
    "의사": ["🌙 밤마다 1명 보호", "🙋 자기 자신도 가능", "💉 살리면 그 사람 이름 공개"],
    "기자": ["📰 게임 중 1번", "🌙 둘째 밤부터", "📢 다음 날 아침 직업 전체 공개"],
    "군인": ["🛡 마피아 공격 1번 버팀", "📢 버티면 군인 공개", "능력 사용 없음 (자동)"],
    "정치인": ["🗳 투표 2표", "🔨 투표로 처형 안 됨", "📢 처형될 상황이면 공개"],
    "영매": ["🌙 밤에 유령 채팅 대화", "👻 낮엔 유령 채팅 읽기만", "죽은 사람 정보를 들을 수 있음"],
    "시민": ["능력 없음", "🗣 토론과 투표로 추리", "다수가 힘"],
    "사기꾼": ["🚓 경찰 조사엔 '마피아 아님'", "🤝 처음부터 마피아와 서로 앎", "🎭 가짜 경찰 행세"],
    "인사팀": ["📢 게임 중 1번 인사발령", "🌙 둘째 밤부터", "직업을 모두에게 강제 공개"],
    "연인": ["💕 짝을 알고 시작", "🛡 짝이 공격받으면 대신 희생 (1번)", "서로 믿을 수 있는 확정 아군"],
    "성직자": ["⛪ 게임 중 1번 부활", "🌙 둘째 밤부터", "죽은 사람 1명을 아침에 되살림"],
    "월급루팡": ["🃏 중립", "🔨 투표로 처형되면 혼자 승리", "🚓 경찰 조사엔 '마피아 아님'"],
}
WIN_TEXT = {"mafia": "마피아 팀 수가 나머지 이상이 되면 승리", "town": "마피아를 모두 처형하면 승리",
            "jester": "투표로 처형되면 혼자 승리 (게임은 계속)"}

# 켜고 끌 수 있는 직업 → 들어가는 최소 인원 (넣는 순서대로)
OPTIONAL = {"기자": 5, "스파이": 7, "사기꾼": 7, "군인": 6, "연인": 6, "인사팀": 8, "성직자": 8, "월급루팡": 7,
            "마담": 9, "정치인": 8, "영매": 9}
# 🎲 시민 편 특수 직업은 판마다 랜덤: 몇 자리인지는 인원으로 정하고(밸런스), 어떤 직업인지는 아래에서 무게대로 뽑음
RAND_TOWN = {"기자": 1.0, "군인": 1.0, "연인": .9, "월급루팡": .8, "정치인": .8, "영매": .7, "성직자": .55}
SPECIAL_SLOTS = {4: 0, 5: 0, 6: 1, 7: 2, 8: 2, 9: 3, 10: 3, 11: 4, 12: 4}   # 경찰·의사 말고 특수 직업 자리 수
BOARD_ORDER = ["마피아", "스파이", "사기꾼", "인사팀", "마담", "경찰", "의사", "기자", "군인", "성직자", "정치인", "영매",
               "연인", "시민", "월급루팡"]
HELPERS = ("스파이", "사기꾼", "인사팀", "마담")            # 마피아 편 도우미 자리 (판마다 랜덤)


def team_size(n):
    """마피아 팀 인원 (마피아 + 스파이 + 마담)."""
    return 1 if n <= 6 else (2 if n <= 9 else (3 if n <= 11 else 4))


def role_plan(n, off=(), rng=None):
    """인원수 → 직업 목록. off: 끈 직업. rng 가 있으면 랜덤 자리(도우미·시민 특수 직업)를 실제로 뽑음.
    rng 가 없으면 '대표 구성' (직업판 표시용: 무게 높은 순)."""
    n = max(MIN_PLAYERS, min(MAX_PLAYERS, int(n)))
    on = lambda r: r not in off and n >= OPTIONAL.get(r, 0)   # noqa: E731
    T = team_size(n)
    mafia = 2 if n >= 12 else 1
    pool = [r for r in HELPERS if on(r)]
    hn = max(0, T - mafia)
    if rng:
        rng.shuffle(pool)
    team = pool[:hn]
    mafia += hn - len(team)
    roles = ["마피아"] * mafia + team + ["경찰", "의사"]
    free = n - len(roles)                                     # 시민 편 남은 자리
    slots = min(SPECIAL_SLOTS.get(n, 2), max(0, free - 1))   # 시민 1명은 남겨 둠
    cand = {r: w for r, w in RAND_TOWN.items() if on(r)}
    picked = []
    while slots > 0 and cand:
        if rng:
            tot = sum(cand.values())
            x, acc = rng.random() * tot, 0.0
            r = next(iter(cand))
            for r_, w in cand.items():
                acc += w
                if x <= acc:
                    r = r_
                    break
        else:
            r = max(cand, key=cand.get)
        cand.pop(r)
        need = 2 if r == "연인" else 1
        if need > free - 1 - (len(picked) + picked.count("연인")):
            continue
        picked.append(r)
        slots -= 1
    extra = []
    for r in picked:
        extra += ["연인", "연인"] if r == "연인" else [r]
    cit = n - len(roles) - len(extra)
    return roles + extra + ["시민"] * cit


def roles_text(roles):
    out = []
    for r in BOARD_ORDER:
        c = roles.count(r)
        if c:
            out.append(r if c == 1 else f"{r}{c}")
    return " · ".join(out)


def plan_text(n, off=()):
    """대기실·직업판 안내: 랜덤 자리는 후보로 표시."""
    n = max(MIN_PLAYERS, min(MAX_PLAYERS, int(n)))
    on = lambda r: r not in off and n >= OPTIONAL.get(r, 0)   # noqa: E731
    roles = role_plan(n, off)
    pool = [r for r in HELPERS if on(r)]
    hn = sum(1 for r in roles if r in HELPERS)
    out = []
    mc = roles.count("마피아")
    out.append("마피아" if mc == 1 else f"마피아{mc}")
    if hn:
        out.append(("/".join(pool) + (" 중 " + str(hn) if hn < len(pool) else "")) if len(pool) > hn else " · ".join(pool[:hn]))
    out.append("경찰 · 의사")
    sp = sum(1 for r in roles if r in RAND_TOWN) - (1 if "연인" in roles else 0)
    cand = [r for r in RAND_TOWN if on(r)]
    if sp and cand:
        out.append(f"🎲 특수 직업 {sp}개 랜덤 ({'/'.join(cand)})")
    c = roles.count("시민")
    if c:
        out.append(f"나머지 시민")
    return " · ".join(out)


# ---------------------------------------------------------------- 페르소나

GENERIC = {
    "open": ["첫날이라 감이 없네요", "다들 한마디씩 해봐요", "누구부터 얘기할까요"],
    "accuse": ["{x}님이 좀 걸려요", "{x}님 아까 말이 애매했어요", "{x}님 쪽이 신경 쓰여요"],
    "agree": ["저도 {x}님", "{x}님 얘기 일리 있어요", "ㅇㅇ {x}님 좀"],
    "ask": ["{x}님은 누구 의심해요?", "{x}님 생각은요?", "{x}님 아까 그건 왜요?"],
    "short_ask": ["{x}님은요?", "{x}님?", "{x}님 생각은요?", "{x}님 의견도요"],
    "why": ["왜요?", "근거는요?", "진짜요?", "누구요?", "헐 왜요?"],
    "react": ["헐", "음", "흠..", "?", "오", "아하", "그쵸", "그러게요"],
    "defend": ["저 아니에요", "왜 저요? 근거 있어요?", "저 시민이에요 진짜", "제가요? 어제 제 투표 보세요", "아니 저 진짜 억울해요", "저 말고 다른 사람 봐주세요"],
    "claim_mafia": ["저 경찰이에요. {x}님 마피아 나왔어요", "경찰입니다. {x}님 마피아예요"],
    "claim_clear": ["저 경찰인데 {x}님은 마피아 아니에요"],
    "counter": ["제가 진짜 경찰이에요. {x}님 거짓말이에요"],
    "dead": ["{d}님 당했네요..", "아 {d}님 ㅠ", "{d}님 왜 죽었지"],
    "quiet": ["아직 모르겠네요", "좀 더 들어볼게요", "음 잘 모르겠어요"],
    "vote": ["저는 {x}님이요", "{x}님으로 갈게요"],
    "self_intro": ["안녕하세요 잘 부탁드려요", "반가워요 재밌게 해봐요"],
    "intro_react": ["{x}님 반가워요 ㅎㅎ", "{x}님 기억해 둘게요"],
    "night_mafia": ["오늘은 {x} 어때요?", "{x} 가죠"],
    "spy_contact": ["저 스파이예요. 같이 가요"],
    "last_defense": ["저 진짜 아니에요. 어제 투표 보시면 알아요. 반대 눌러 주세요", "저 시민이에요. 저 죽으면 시민만 손해예요. 한 번만 믿어 주세요",
                     "억울해요 진짜. 마피아는 따로 있어요. 저 살려 주시면 내일 꼭 찾을게요"],
    "judge_yes": ["찬성할게요", "아쉽지만 찬성"],
    "judge_no": ["저는 반대요", "아직 애매해서 반대"],
    "reply": ["음 아직 잘 모르겠어요", "글쎄요 좀 더 볼게요"],
    "accept": ["아 그럼 이해돼요", "그건 말 되네요", "오케이 일단 빼볼게요"],
    "press": ["그건 좀 약한데요?", "그럼 어제 투표는요?", "근거가 그거 하나예요?"],
    "doubt": ["다들 {x}님만 보는데 근거 있어요?", "{x}님 몰이 좀 급한 것 같은데요"],
    "change_mind": ["어제는 {y}님 봤는데 지금은 {x}님이요", "{y}님보다 {x}님이 더 걸려요"],
    "nudge": ["{x}님 답 좀 해주세요", "{x}님 아까 질문 답은요?"],
    "end_react": ["와 {x}님 마피아였어요?", "아 {x}님이었구나", "수고하셨어요 ㅋㅋ", "한 판 더 해요"],
    "ghost": ["어서 와요 ㅠ", "저도 당했어요 ㅋㅋ", "누가 마피아 같아요?", "이제 구경이나 해요"],
    "accuse_reason": ["{x}님 어제 투표가 이상했어요", "{x}님 어제 왜 그 사람 찍었어요?"],
}

GENERIC_B = {
    "open": ["첫날이라 감 없다", "다들 한마디씩 해봐", "누구부터 얘기할래"],
    "accuse": ["{x} 좀 걸려", "{x} 아까 말 애매했어", "{x} 쪽이 신경 쓰여"],
    "agree": ["나도 {x}", "{x} 얘기 일리 있어", "ㅇㅇ {x} 좀"],
    "ask": ["{x}는 누구 의심해?", "{x} 생각은?", "{x} 아까 그건 왜?"],
    "short_ask": ["{x}는?", "{x}?", "{x} 생각은?", "{x} 의견도"],
    "why": ["왜?", "근거는?", "ㄹㅇ?", "누구?", "헐 왜?"],
    "react": ["헐", "ㅇㅇ", "ㄹㅇ?", "?", "ㅋㅋㅋ", "오", "그치", "음.."],
    "defend": ["나 아닌데?", "왜 나야? 근거 있어?", "나 시민이야 진짜", "내가? 어제 내 투표 봐", "아니 나 진짜 억울해", "나 말고 딴 사람 봐줘"],
    "claim_mafia": ["나 경찰임. {x} 마피아 나왔어", "경찰이야. {x} 마피아야"],
    "claim_clear": ["나 경찰인데 {x}는 마피아 아니야"],
    "counter": ["내가 진짜 경찰이야. {x} 거짓말이야"],
    "dead": ["{d} 당했네..", "아 {d} ㅠ", "{d} 왜 죽었지"],
    "quiet": ["아직 모르겠다", "좀 더 들어볼게", "음 잘 모르겠어"],
    "vote": ["난 {x}", "{x}로 갈게"],
    "self_intro": ["잘 부탁해~", "반가워 재밌게 하자"],
    "intro_react": ["{x} 반가워 ㅎㅎ", "{x} 기억해 둘게"],
    "night_mafia": ["오늘 {x} 어때?", "{x} 가자"],
    "spy_contact": ["나 스파이야. 같이 가자"],
    "last_defense": ["나 진짜 아니야. 어제 투표 보면 알아. 반대 눌러줘", "나 시민이야. 나 죽으면 시민만 손해야. 한 번만 믿어줘",
                     "억울해 진짜. 마피아 따로 있어. 살려주면 내일 꼭 찾을게"],
    "judge_yes": ["찬성", "아쉽지만 찬성"],
    "judge_no": ["난 반대", "아직 애매해서 반대"],
    "reply": ["음 아직 잘 모르겠어", "글쎄 좀 더 볼게"],
    "accept": ["아 그럼 이해돼", "그건 말 되네", "ㅇㅋ 일단 빼볼게"],
    "press": ["그건 좀 약한데?", "그럼 어제 투표는?", "근거가 그거 하나야?"],
    "doubt": ["다들 {x}만 보는데 근거 있어?", "{x} 몰이 좀 급한 듯"],
    "change_mind": ["어제는 {y} 봤는데 지금은 {x}", "{y}보다 {x}가 더 걸려"],
    "nudge": ["{x} 답 좀 해줘", "{x} 아까 질문 답은?"],
    "end_react": ["와 {x} 마피아였어?", "아 {x}였구나", "수고 ㅋㅋ", "한 판 더 하자"],
    "ghost": ["어서 와 ㅠ", "나도 당했어 ㅋㅋ", "누가 마피아 같아?", "이제 구경이나 하자"],
    "accuse_reason": ["{x} 어제 투표 이상했어", "{x} 어제 왜 그 사람 찍었어?"],
}

# 평범한 회사 동료들. 성격은 살짝만 (과장된 캐릭터 연기 X)
# speech: jon(존댓말) / ban(반말) / mix(존댓말로 시작, 상대가 반말하면 따라서 말 놓음)
# t: 자기 기본 말투 대사, tj: 반말 캐릭터가 '반말 끄기'일 때 쓰는 존댓말, tb: mix 가 말 놓았을 때 반말
# talk: 하루 잡담 수, bold: 대담함(경찰 공개·가짜 경찰), trust: 남의 주장을 믿는 정도
PERSONAS = {
    "준호": dict(desc="기록을 다 기억하는 추리광. 차분한 존댓말", speech="jon", talk=3, bold=.7, trust=.4, t={
        "self_intro": ["준호입니다. 투표 기록 다 적어 둘게요", "준호예요. 기록 보면서 갑시다"],
        "accuse": ["{x}님 기록이 제일 안 맞아요", "{x}님, 어제랑 오늘 말이 달라요"],
        "agree": ["기록상으로도 {x}님이 맞아요", "저도 {x}님이요. 순서가 안 맞아요"],
        "ask": ["{x}님 어제 투표 이유 다시 말해 줄래요?", "{x}님 그때 왜 그렇게 했어요?"],
        "defend": ["제 투표 기록 보세요. 저 아니에요", "기록 보면 저 아닌 거 나와요"],
        "quiet": ["기록 좀 더 볼게요", "아직 판단 이르네요"], "react": ["흠", "기록해 둘게요", "그건 좀 걸리네요"],
        "vote": ["{x}님이요. 기록상"], "dead": ["{d}님 죽은 거, 어제 흐름 보면 이유가 있어요"]}),
    "다은": dict(desc="남들 다 미는 의견에 일단 반론부터 하는 편. 또박또박한 존댓말", speech="jon", talk=2, bold=.9, trust=.3, t={
        "self_intro": ["다은이에요. 근거 없는 몰이는 제가 막을게요", "다은입니다. 다들 근거 대고 말해요"],
        "accuse": ["{x}님 남 몰 때만 말이 많아요", "{x}님 근거 없이 따라가기만 하잖아요"],
        "agree": ["그건 근거가 있네요. 인정", "{x}님 쪽은 저도 동의해요"],
        "ask": ["{x}님 그거 근거 있어요?", "{x}님 왜 그렇게 확신해요?"],
        "defend": ["저 몰기 전에 근거부터 대 보세요", "그건 근거가 안 돼요"],
        "quiet": ["다들 너무 빨리 정하는데요", "아직 근거가 부족해요"], "react": ["글쎄요", "그건 아니죠", "흠 근거는요?"],
        "vote": ["{x}님이요"], "dead": ["{d}님이 죽은 건 누가 이득이에요?"]}),
    "승민": dict(desc="판 전체를 계산하는 전략가. 담담한 반말", speech="ban", talk=2, bold=.6, trust=.5, t={
        "self_intro": ["승민. 머릿수 계산은 내가 할게", "승민이에요. 확률로 갑시다"],
        "accuse": ["{x} 쪽이 확률상 제일 높아", "남은 사람 중엔 {x}가 제일 걸려"],
        "agree": ["계산상 {x} 맞아", "{x}면 손해 없는 선택이야"],
        "ask": ["{x}는 누구 찍을 거야? 표 갈리면 안 돼", "{x} 생각은?"],
        "defend": ["나 처형하면 시민 한 명 날리는 거야", "계산해 봐. 나 아니야"],
        "quiet": ["아직 계산이 안 서", "표 갈리는 게 제일 위험해"], "react": ["오케이", "그럼 계산이 바뀌지", "흠"],
        "vote": ["{x}"], "dead": ["{d} 죽었으면 이제 남은 수 다시 세 보자"]}),
    "지훈": dict(desc="말이 짧고 직설적인 편. 담백한 존댓말", speech="jon", talk=2, bold=.8, trust=.5, t={
        "self_intro": ["지훈입니다", "지훈이요. 빨리 잡아봅시다"],
        "intro_react": ["{x}님 소개 짧네요 ㅋㅋ"],
        "accuse": ["{x}님 좀 이상한데요", "전 {x}님이요. 말이 걸려요", "{x}님 말 바꿨죠?", "{x}님 투표가 좀 그래요"],
        "agree": ["저도 {x}님", "{x}님 쪽 동의요", "ㅇㅇ {x}님"],
        "ask": ["{x}님은 누구요?", "{x}님 근거는요?", "{x}님 생각은?"],
        "defend": ["저 아닌데요?", "왜 저요? 근거 있어요?", "저 시민이에요. 어제 투표 보세요"],
        "quiet": ["아직 모르겠네요", "더 봐야겠어요"],
        "react": ["음", "흠", "그렇네요", "?"],
        "vote": ["{x}님 찍어요"], "dead": ["{d}님 갔네요.."]}),
    "서연": dict(desc="차분하고 근거를 따지는 편. 부드러운 존댓말", speech="jon", talk=2, bold=.5, trust=.6, t={
        "self_intro": ["서연이에요. 차분하게 해봐요", "안녕하세요 서연입니다"],
        "intro_react": ["{x}님 반가워요"],
        "accuse": ["{x}님이 아까 말 바꾼 게 걸려요", "{x}님 쪽이 좀 신경 쓰여요", "{x}님 투표 이유가 궁금해요"],
        "agree": ["{x}님 얘기 일리 있어요", "저도 그렇게 봤어요"],
        "ask": ["{x}님 생각은 어때요?", "{x}님은 왜 그렇게 보세요?", "근거가 뭐예요?"],
        "defend": ["저 시민이에요. 뭐가 걸리셨어요?", "그건 오해예요", "저 아니에요. 어제 제 투표 보시면 알아요"],
        "quiet": ["판단 보류할게요", "좀 더 들어볼게요"],
        "react": ["아..", "그렇군요", "음 일리 있네요"],
        "vote": ["저는 {x}님이요"], "dead": ["{d}님을 왜 노렸을까요"]}),
    "민재": dict(desc="장난기 있고 ㅋㅋ를 자주 씀. 반말", speech="ban", talk=2, bold=.6, trust=.4, t={
        "self_intro": ["민재 ㅎㅇ", "민재임 ㅋㅋ 잘 부탁"],
        "intro_react": ["{x} 소개 무난하네 ㅋㅋ", "{x} 너무 짧은데?ㅋㅋ"],
        "accuse": ["{x} 왜케 조용함 ㅋㅋ", "{x} 좀 수상한데", "{x} 아까 말 이상했어"],
        "agree": ["ㅋㅋ 나도 {x}", "{x} ㅇㅈ"],
        "ask": ["{x} 누구 찍을 거?", "{x}는 어케 봄?", "{x} 왜?"],
        "defend": ["나? ㅋㅋ 아닌데", "에이 나 아님", "아니 왜 나야 ㅋㅋ"],
        "quiet": ["흠 모르겠다", "아직 감 없음"],
        "react": ["ㅋㅋㅋ", "ㄹㅇ?", "헐", "오"],
        "vote": ["{x} 간다"], "dead": ["헐 {d} ㅠ"]}, tj={
        "self_intro": ["민재요 ㅋㅋ 잘 부탁드려요"], "intro_react": ["{x}님 소개 무난하네요 ㅋㅋ"],
        "accuse": ["{x}님 왜케 조용하세요 ㅋㅋ", "{x}님 좀 수상한데요"], "agree": ["ㅋㅋ 저도 {x}님"],
        "ask": ["{x}님 누구 찍을 거예요?"], "defend": ["저요?ㅋㅋ 아니에요", "에이 저 아님"],
        "quiet": ["흠 모르겠네요"], "vote": ["{x}님 갑니다"], "dead": ["헐 {d}님 ㅠ"]}),
    "수빈": dict(desc="조심스럽고 말수가 적은 편", speech="jon", talk=1, bold=.2, trust=.8, t={
        "self_intro": ["수빈이에요.. 잘 부탁드려요"],
        "intro_react": ["{x}님 반가워요"],
        "accuse": ["음.. {x}님이 좀 걸려요", "{x}님이 조금 이상해요"],
        "agree": ["저도 {x}님 생각했어요"],
        "ask": ["{x}님은 어떻게 보세요?", "{x}님은요?"],
        "defend": ["저 진짜 아니에요..", "저 시민이에요"],
        "quiet": ["잘 모르겠어요..", "음.."],
        "react": ["아..", "헉", "그렇구나.."],
        "vote": ["{x}님으로 할게요"], "dead": ["{d}님 ㅠㅠ"]}),
    "현우": dict(desc="의견을 정리하고 이끄는 편", speech="mix", talk=2, bold=.7, trust=.5, t={
        "self_intro": ["현우입니다. 의견 모아서 해봐요"],
        "intro_react": ["{x}님 잘 부탁해요"],
        "accuse": ["정리하면 {x}님이 제일 애매해요", "{x}님 쪽으로 모아볼까요"],
        "agree": ["{x}님으로 모아볼까요?"],
        "ask": ["{x}님 의견은요?", "{x}님은 누가 제일 수상해요?"],
        "defend": ["저 아니에요. 다른 분은요?"],
        "quiet": ["다들 한마디씩 해봐요", "일단 정리해보죠"],
        "react": ["오케이", "그렇네요", "음"],
        "vote": ["{x}님으로 갈게요"], "dead": ["{d}님 죽어서 누가 이득일까요"]}, tb={
        "accuse": ["정리하면 {x}가 제일 애매해", "{x} 쪽으로 모아볼까"], "agree": ["{x}로 모으자"],
        "ask": ["{x}는 어떻게 봐?", "{x} 의견은?"], "defend": ["나 아니야. 다른 사람은?"],
        "quiet": ["다들 한마디씩 해봐", "일단 정리하자"], "react": ["오케이", "그치", "음"],
        "vote": ["{x}로 갈게"], "dead": ["{d} 죽어서 누가 이득이지"]}),
    "지은": dict(desc="친근하고 리액션이 큰 편", speech="mix", talk=2, bold=.4, trust=.7, t={
        "self_intro": ["지은이에요~ 재밌게 해요!"],
        "intro_react": ["{x}님 반가워요~"],
        "accuse": ["{x}님 좀 수상해요ㅠ", "{x}님 왜 말이 없어요?"],
        "agree": ["맞아요 {x}님 좀..", "헐 저도요"],
        "ask": ["{x}님 진짜 시민이에요?", "{x}님 어떻게 생각해요?"],
        "defend": ["저 아니라구요ㅠ", "헐 저요?"],
        "quiet": ["다 착해 보여서 모르겠어요", "모르겠어요ㅠ"],
        "react": ["헐", "헐 대박", "ㅠㅠ", "오오"],
        "vote": ["{x}님.. 미안해요"], "dead": ["아 {d}님 ㅠㅠ"]}, tb={
        "accuse": ["{x} 좀 수상해ㅠ", "{x} 왜 말이 없어?"], "agree": ["맞아 {x} 좀..", "헐 나도"],
        "ask": ["{x} 진짜 시민이야?", "{x}는 어떻게 생각해?"], "defend": ["나 아니라구ㅠ", "헐 나?"],
        "quiet": ["다 착해 보여ㅠ", "모르겠어ㅠ"], "react": ["헐", "헐 대박", "ㅠㅠ", "오오"],
        "vote": ["{x}.. 미안"], "dead": ["아 {d} ㅠㅠ"]}),
    "도윤": dict(desc="말이 아주 짧고 과묵한 편", speech="jon", talk=1, bold=.5, trust=.6, t={
        "self_intro": ["도윤입니다"],
        "intro_react": ["반가워요"],
        "accuse": ["{x}님 수상해요", "{x}님"],
        "agree": ["동의요", "ㅇㅇ"],
        "ask": ["{x}님 근거는요?", "왜요?"],
        "defend": ["아니에요", "저 아님"],
        "quiet": ["좀 더 볼게요", "..."],
        "react": ["음", "ㅇㅇ", "?"],
        "vote": ["{x}님"], "dead": ["{d}님.."]}),
    "하린": dict(desc="눈치가 빠르고 의심이 많은 편. 반말", speech="ban", talk=2, bold=.6, trust=.3, t={
        "self_intro": ["하린. 다 의심할 거야 ㅎㅎ"],
        "intro_react": ["{x} 소개 너무 매끄러운데?"],
        "accuse": ["{x} 수상해", "{x} 아까부터 말 돌리던데", "{x} 투표 왜 그렇게 했어?"],
        "agree": ["그치 {x} 이상해", "나도 {x}"],
        "ask": ["{x} 근거 뭔데?", "{x} 왜 갑자기 조용해?"],
        "defend": ["나 아니거든?", "나 의심할 시간에 {x}나 봐"],
        "quiet": ["다 수상해 ㅋㅋ", "아직 몰라"],
        "react": ["흠", "그래?", "?", "의심스럽다"],
        "vote": ["{x}"], "dead": ["{d} 죽은 거 좀 이상하네"]}, tj={
        "self_intro": ["하린이요. 다 의심할 거예요 ㅎㅎ"], "intro_react": ["{x}님 소개 너무 매끄러운데요?"],
        "accuse": ["{x}님 수상해요", "{x}님 아까부터 말 돌려요"], "agree": ["저도 {x}님"],
        "ask": ["{x}님 근거가 뭐예요?"], "defend": ["저 아니거든요?"], "quiet": ["다 수상해요 ㅋㅋ"],
        "vote": ["{x}님이요"], "dead": ["{d}님 죽은 게 좀 이상하네요"]}),
    "태호": dict(desc="넉살 좋고 분위기를 푸는 편. 반말", speech="ban", talk=2, bold=.6, trust=.5, t={
        "self_intro": ["태호~ 살살 해줘"],
        "intro_react": ["{x} 반가워 ㅎㅎ"],
        "accuse": ["{x} 좀 흔들리는 것 같은데?", "{x} 땀 흘리는 거 보여 ㅋㅋ"],
        "agree": ["{x}에 한 표", "ㅇㅋ {x}"],
        "ask": ["{x} 한마디 해봐", "{x}는 누구 같아?"],
        "defend": ["아이고 나 아니야", "나 억울해 ㅋㅋ"],
        "quiet": ["다 비슷해 보이는데", "몰라 ㅋㅋ"],
        "react": ["ㅋㅋㅋ", "오~", "아이고", "ㅇㅋ"],
        "vote": ["{x} 간다~"], "dead": ["{d} 잘 가.."]}, tj={
        "self_intro": ["태호입니다~ 살살 해주세요"], "intro_react": ["{x}님 반가워요 ㅎㅎ"],
        "accuse": ["{x}님 좀 흔들리는 것 같은데요?"], "agree": ["{x}님 쪽에 한 표"],
        "ask": ["{x}님 한마디 해보세요"], "defend": ["아이고 저 아니에요"], "quiet": ["다 비슷해 보여요"],
        "vote": ["{x}님 갑니다"], "dead": ["{d}님 잘 가요.."]}),
    "유나": dict(desc="밝은 신입. 줄임말(ㅇㅈ, ㄹㅇ) 씀. 반말", speech="ban", talk=2, bold=.5, trust=.6, t={
        "self_intro": ["유나! 잘 부탁해ㅎㅎ"],
        "intro_react": ["{x} 반가워ㅎㅎ"],
        "accuse": ["{x} 좀 수상한데?", "{x} 말투 바뀜"],
        "agree": ["{x} ㅇㅈ", "ㄹㅇ {x}"],
        "ask": ["{x}는 누구 의심해?", "{x} ㄹㅇ 시민?"],
        "defend": ["나? 나 시민이야ㅠ", "ㄴㄴ 나 아님"],
        "quiet": ["감이 안 와ㅠ", "ㅁㄹ겠다"],
        "react": ["ㄹㅇ?", "ㅇㅈ", "헐", "ㅋㅋㅋ"],
        "vote": ["{x} 할게"], "dead": ["{d} ㅠ"]}, tj={
        "self_intro": ["유나예요! 잘 부탁드립니다ㅎㅎ"], "intro_react": ["{x}님 반가워요ㅎㅎ"],
        "accuse": ["{x}님 좀 수상하신데요?"], "agree": ["{x}님 ㅇㅈ"], "ask": ["{x}님 누구 의심하세요?"],
        "defend": ["저요? 저 시민이에요ㅠ"], "quiet": ["감이 안 와요ㅠ"], "vote": ["{x}님 할게요"], "dead": ["{d}님 ㅠ"]}),
}

# ---------------------------------------------------------------- 대화 방식 (꼬리 물기)
# 사람마다 대화를 끌고 가는 방식이 다름: 얼마나 파고드는지(depth), 답을 듣고 뭘 하는지(moves),
# 질문받으면 어떻게 답하는지(answer), 어떤 질문을 잘 하는지(ask), 남의 대화에 끼어드는지(chime),
# 추리 수준(skill: 1 느낌 / 2 행동·말투 / 3 투표·주장 같은 기록)
# moves: dig 이유 캐묻기 / narrow 둘 중 고르게 / challenge 답이 수상하다고 따짐 / share 내 생각 말하기
#        bridge 제3자 끌어들이기 / pivot 다른 사람에게 다른 질문 / ack 알았다 하고 끝 / drop 그냥 넘어감
STYLES = {
    "준호": dict(stubborn=.6, how="추리광. 누가 언제 누구를 찍고 몰았는지 시간 순서로 맞춰 보고 안 맞는 걸 짚음", skill=4, depth=4, follow=.9,
                moves={"dig": 5, "narrow": 3, "challenge": 2, "share": 1}, answer={"reason": 8, "plain": 1, "askback": 1},
                ask={"vote": 5, "about": 2, "claim": 3, "who": 1}, chime=.5),
    "다은": dict(stubborn=.7, how="반론가. 다수가 미는 의견의 허점과 근거 없는 몰이를 짚고, 몰리는 사람 편에서 반대 근거를 댐", skill=4, depth=4, follow=.85,
                moves={"challenge": 5, "dig": 3, "narrow": 2, "share": 1}, answer={"reason": 7, "plain": 1, "askback": 2},
                ask={"about": 4, "vote": 3, "claim": 2, "who": 1}, chime=.6),
    "승민": dict(stubborn=.5, how="전략가. 남은 인원과 직업 수를 계산해서 오늘 누굴 처형해야 이득인지, 표가 갈리지 않게 정리함", skill=4, depth=3, follow=.8,
                moves={"narrow": 5, "bridge": 3, "dig": 2, "share": 1}, answer={"reason": 7, "plain": 2, "askback": 1},
                ask={"vote": 3, "who": 3, "about": 2, "claim": 2}, chime=.4),

    "지훈": dict(stubborn=.7, how="짧고 직설적. 답이 시원찮으면 바로 따지고, 두어 번 묻고 끝냄", skill=2, depth=2, follow=.6,
               moves=dict(dig=3, challenge=4, ack=1, drop=2), answer=dict(plain=6, reason=2, vague=1, deflect=1),
               ask=dict(who=3, vote=3, about=2, silent=2), chime=.2),
    "서연": dict(stubborn=.5, how="논리적. 답을 들으면 근거를 캐묻고 선택지를 좁혀 가며 끝까지 따라감", skill=3, depth=4, follow=.85,
               moves=dict(dig=4, narrow=3, bridge=2, share=1), answer=dict(reason=6, plain=2, askback=2),
               ask=dict(vote=4, about=3, claim=3, who=2), chime=.4),
    "민재": dict(how="장난스럽게 받아치고 금방 딴 데로 튐. 진지하게 오래 파진 않음", skill=1, depth=2, follow=.5,
               moves=dict(challenge=3, pivot=3, ack=2, drop=2, dig=1), answer=dict(plain=3, vague=3, deflect=2, askback=2),
               ask=dict(who=4, silent=3, about=2), chime=.5),
    "수빈": dict(how="조심스러움. 묻는 건 잘 안 하고, 답을 들으면 자기 생각을 살짝 보태거나 넘어감", skill=2, depth=1, follow=.3,
               moves=dict(share=3, ack=3, drop=4), answer=dict(vague=5, plain=3, reason=2),
               ask=dict(who=3, about=2), chime=.1),
    "현우": dict(how="사회자처럼 정리. 답을 들으면 다른 사람 의견을 끌어와 대화를 넓힘", skill=3, depth=3, follow=.75,
               moves=dict(bridge=5, narrow=3, dig=2, share=1), answer=dict(reason=4, plain=3, askback=3),
               ask=dict(about=4, who=3, claim=3, vote=2), chime=.5),
    "지은": dict(how="공감과 리액션 위주. 맞장구치며 자기 느낌을 말하고 옆 사람한테도 물어봄", skill=1, depth=2, follow=.6,
               moves=dict(share=4, bridge=3, dig=2, ack=2), answer=dict(plain=4, vague=3, askback=3),
               ask=dict(who=3, silent=3, about=2), chime=.6),
    "도윤": dict(stubborn=.6, how="과묵. 꼭 필요한 것만 한 번 짧게 묻고, 질문엔 이름만 툭 답함", skill=3, depth=1, follow=.25,
               moves=dict(dig=5, drop=5), answer=dict(plain=7, vague=3), ask=dict(vote=4, who=3), chime=.1),
    "하린": dict(stubborn=.85, how="의심 많음. 답이 애매하면 집요하게 따지고, 질문을 받으면 되묻거나 역으로 의심함", skill=2, depth=4, follow=.85,
               moves=dict(challenge=5, dig=4, pivot=1), answer=dict(reason=4, deflect=3, askback=3),
               ask=dict(vote=3, silent=3, who=2, about=2), chime=.4),
    "태호": dict(how="넉살 좋게 분위기 풀기. 깊게 안 파고 다른 사람한테 공을 넘김", skill=1, depth=2, follow=.5,
               moves=dict(pivot=3, share=3, bridge=2, ack=2), answer=dict(plain=4, vague=3, askback=3),
               ask=dict(who=4, silent=3, about=2), chime=.5),
    "유나": dict(how="신입이라 궁금한 게 많음. 왜 그렇게 생각하는지 자주 묻고 배우려 함", skill=1, depth=2, follow=.6,
               moves=dict(dig=4, share=3, bridge=2), answer=dict(vague=4, plain=4, askback=2),
               ask=dict(who=4, about=3, claim=2), chime=.4),
}
DEFAULT_STYLE = dict(how="평범하게 대화", skill=2, depth=2, follow=.5, moves=dict(dig=3, share=2, ack=2, drop=2),
                     answer=dict(plain=4, reason=2, vague=2, askback=2), ask=dict(who=3, about=2, silent=2), chime=.3)

TALK_J = {
    "ask_who": ["{x}님은 누구 의심해요?", "{x}님 지금 제일 수상한 사람 누구예요?", "{x}님 한 명 고르면 누구요?"],
    "ask_vote": ["{x}님 어제 왜 {y}님 찍었어요?", "{x}님 어제 {y}님한테 표 준 이유가 뭐예요?"],
    "ask_about": ["{x}님은 {y}님 어떻게 봐요?", "{x}님 {y}님 쪽은 어때요?", "{x}님 {y}님 얘기 믿어요?"],
    "ask_silent": ["{x}님 오늘 왜 이렇게 조용해요?", "{x}님도 한마디 해줘요", "{x}님 생각 좀 들려줘요"],
    "ask_claim": ["{x}님 {y}님 경찰 주장 믿어요?", "{x}님은 {y}님 진짜 경찰 같아요?"],
    "ans_plain": ["{t}님이요", "전 {t}님", "{t}님 보고 있어요", "음 {t}님?"],
    "ans_reason": ["{t}님이요. {r}", "전 {t}님. {r}"],
    "ans_vague": ["음 잘 모르겠어요", "아직 감이 없어요", "글쎄요.. 다 비슷해 보여요", "고민 중이에요"],
    "ans_askback": ["글쎄요 {x}님은요?", "저도 고민 중인데 {x}님은 누구요?", "{x}님 먼저 말해봐요 ㅋㅋ"],
    "ans_deflect": ["그것보다 {z}님이 더 궁금한데요", "저보다 {z}님한테 물어봐요", "저 말고 {z}님 얘기 좀 해봐요"],
    "fu_dig": ["{y}님은 왜요?", "왜 {y}님이에요?", "{y}님 어떤 게 걸렸어요?"],
    "fu_dig_v": ["그래도 한 명 고르면요?", "느낌이라도 있잖아요", "아예 감이 없어요?"],
    "fu_narrow": ["그럼 {y}님이랑 {z}님 중엔요?", "{y}님 {z}님 둘 중 하나면요?"],
    "fu_challenge": ["그건 좀 약하지 않아요?", "그걸로 {y}님이라기엔 좀..", "그건 좀 억지 같은데요"],
    "fu_challenge_v": ["계속 모른다고만 하시네요", "모르겠다는 게 제일 수상한데요 ㅋㅋ", "그건 대답이 아니잖아요"],
    "fu_press": ["질문 피하시네요?", "대답은 안 하시네요 ㅋㅋ", "아니 그래서 누구요?"],
    "fu_share": ["전 {t}님 같은데", "저는 {t}님이 더 걸려요", "전 개인적으로 {t}님"],
    "fu_bridge": ["{z}님은 어떻게 봐요?", "{z}님 생각도 들어봐요", "{z}님은 {y}님 어때요?"],
    "fu_agree": ["오 저도 {y}님 봤어요", "{y}님 저도 좀 그래요", "ㅇㅇ {y}님 저도"],
    "fu_disagree": ["{y}님은 아닌 것 같은데요", "{y}님은 좀 아니지 않아요?", "음 {y}님은 글쎄요"],
    "fu_ack": ["아 ㅇㅋ", "그렇구나", "음 알겠어요", "오케이"],
    "chime_q": ["저도 그거 궁금했어요", "오 저도 듣고 싶어요"],
}
TALK_B = {
    "ask_who": ["{x}는 누구 의심해?", "{x} 지금 제일 수상한 사람 누구야?", "{x} 한 명 고르면 누구?"],
    "ask_vote": ["{x} 어제 왜 {y} 찍었어?", "{x} 어제 {y}한테 표 준 이유 뭐야?"],
    "ask_about": ["{x}는 {y} 어떻게 봐?", "{x} {y} 쪽은 어때?", "{x} {y} 얘기 믿어?"],
    "ask_silent": ["{x} 오늘 왜 이렇게 조용해?", "{x}도 한마디 해", "{x} 생각 좀 말해봐"],
    "ask_claim": ["{x} {y} 경찰 주장 믿어?", "{x}는 {y} 진짜 경찰 같아?"],
    "ans_plain": ["{t}", "난 {t}", "{t} 보고 있어", "음 {t}?"],
    "ans_reason": ["{t}. {r}", "난 {t}. {r}"],
    "ans_vague": ["음 잘 모르겠어", "아직 감 없어", "글쎄.. 다 비슷해 보여", "고민 중"],
    "ans_askback": ["글쎄 {x}는?", "나도 고민 중인데 {x}는 누구?", "{x} 먼저 말해봐 ㅋㅋ"],
    "ans_deflect": ["그것보다 {z}가 더 궁금한데", "나보다 {z}한테 물어봐", "나 말고 {z} 얘기 좀 해봐"],
    "fu_dig": ["{y}는 왜?", "왜 {y}야?", "{y} 뭐가 걸렸는데?"],
    "fu_dig_v": ["그래도 한 명 고르면?", "느낌이라도 있잖아", "아예 감이 없어?"],
    "fu_narrow": ["그럼 {y}랑 {z} 중엔?", "{y} {z} 둘 중 하나면?"],
    "fu_challenge": ["그건 좀 약하지 않아?", "그걸로 {y}라기엔 좀..", "그건 좀 억지 같은데"],
    "fu_challenge_v": ["계속 모른다고만 하네", "모르겠다는 게 제일 수상한데 ㅋㅋ", "그건 대답이 아니잖아"],
    "fu_press": ["질문 피하네?", "대답은 안 하네 ㅋㅋ", "아니 그래서 누구?"],
    "fu_share": ["난 {t} 같은데", "난 {t}가 더 걸려", "난 개인적으로 {t}"],
    "fu_bridge": ["{z}는 어떻게 봐?", "{z} 생각도 들어보자", "{z}는 {y} 어때?"],
    "fu_agree": ["오 나도 {y} 봤어", "{y} 나도 좀 그래", "ㅇㅇ {y} 나도"],
    "fu_disagree": ["{y}는 아닌 것 같은데", "{y}는 좀 아니지 않아?", "음 {y}는 글쎄"],
    "fu_ack": ["아 ㅇㅋ", "그렇구나", "음 알겠어", "오케이"],
    "chime_q": ["나도 그거 궁금했어", "오 나도 듣고 싶어"],
}
TALK_J.update({
    "fu_dig_c": ["{y}님은 왜 아니라고 봐요?", "왜 {y}님은 믿어요?"],
    "fu_counter_c": ["전 {y}님 좀 걸리는데요", "{y}님은 전 좀 애매해요"],
    "fu_agree_c": ["ㅇㅇ {y}님은 저도 괜찮아 보여요", "{y}님은 저도 시민 같아요"],
    "ans_clear": ["{y}님은 말이 자연스러워서요", "{y}님은 계속 의견 내잖아요", "그냥 {y}님은 시민 느낌이에요"],
    "ans_hold": ["그래도 전 좀 걸려요", "아니 진짜 이상했어요", "전 그렇게 봤어요"],
    "ans_concede": ["그런가요..", "음 그럴 수도 있겠네요", "하긴 좀 약하긴 해요"],
    "ans_stuck": ["진짜 몰라서 그래요 ㅠ", "아직은 진짜 모르겠어요", "찍으라면 찍는데 감이 없어요"],
    "ans_about_yes": ["{y}님 좀 수상해요", "{y}님 저도 좀 걸려요", "{y}님은 반반인데 좀 애매해요"],
    "ans_about_no": ["{y}님은 괜찮아 보여요", "{y}님은 아닌 것 같아요", "{y}님은 시민 같은데요"],
    "ans_vote": ["그냥 {y}님이 제일 애매했어요", "{y}님이 말을 너무 안 해서요", "그때는 {y}님이 제일 수상했어요"],
    "ans_claim_yes": ["전 믿어요", "반반인데 일단 믿어볼래요", "맞는 것 같아요"],
    "ans_claim_no": ["전 좀 의심돼요", "타이밍이 좀 이상해요", "아직 못 믿겠어요"],
})
TALK_B.update({
    "fu_dig_c": ["{y}는 왜 아니라고 봐?", "왜 {y}는 믿어?"],
    "fu_counter_c": ["난 {y} 좀 걸리는데", "{y}는 난 좀 애매해"],
    "fu_agree_c": ["ㅇㅇ {y}는 나도 괜찮아 보여", "{y}는 나도 시민 같아"],
    "ans_clear": ["{y}는 말이 자연스러워서", "{y}는 계속 의견 내잖아", "그냥 {y}는 시민 느낌이야"],
    "ans_hold": ["그래도 난 좀 걸려", "아니 진짜 이상했어", "난 그렇게 봤어"],
    "ans_concede": ["그런가..", "음 그럴 수도", "하긴 좀 약하긴 해"],
    "ans_stuck": ["진짜 몰라서 그래 ㅠ", "아직은 진짜 모르겠어", "찍으라면 찍는데 감이 없어"],
    "ans_about_yes": ["{y} 좀 수상해", "{y} 나도 좀 걸려", "{y}는 반반인데 좀 애매해"],
    "ans_about_no": ["{y}는 괜찮아 보여", "{y}는 아닌 거 같아", "{y}는 시민 같은데"],
    "ans_vote": ["그냥 {y}가 제일 애매했어", "{y}가 말을 너무 안 해서", "그땐 {y}가 제일 수상했어"],
    "ans_claim_yes": ["난 믿어", "반반인데 일단 믿어볼래", "맞는 거 같아"],
    "ans_claim_no": ["난 좀 의심돼", "타이밍이 좀 이상해", "아직 못 믿겠어"],
})
GENERIC.update(TALK_J)
GENERIC_B.update(TALK_B)

# 근거 한 마디 (추리 수준별)
REASON_J = dict(vote="어제 {v}님 찍은 게 걸려요", claim="경찰 주장이 좀 이상해요", push="자꾸 남을 몰아가서요",
                quiet="너무 조용해서요", shift="말이 좀 바뀌는 것 같아서요", feel="그냥 느낌이 쎄해요",
                feel2="말투가 좀 어색해요")
REASON_B = dict(vote="어제 {v} 찍은 거 걸려", claim="경찰 주장이 좀 이상해", push="자꾸 남을 몰아가서",
                quiet="너무 조용해서", shift="말이 좀 바뀌는 거 같아서", feel="그냥 느낌이 쎄해",
                feel2="말투가 좀 어색해")

# 근거(코드가 공개 기록에서 뽑음 → Claude 가 지어내지 않게). {v}=관련 인물 {r}=그 사람 직업 {w}=언제
EVID_J = dict(voted_town="{w} {v}님한테 투표했는데 {v}님 {r}였잖아요", accused_town="{v}님 몰았는데 {v}님 {r}였고요",
              judged_town="{v}님 처형 찬성했는데 {v}님 {r}였어요", saved_mafia="마피아였던 {v}님 처형에 반대했었어요",
              abstain="어제 투표도 기권했고요", victim_acc="어젯밤 죽은 {v}님이 이 사람 의심하던 중이었어요",
              push="오늘 이 사람 저 사람 다 찍고 다니고요", quiet="오늘 말도 거의 없고요", claim="경찰 주장도 겹쳐요",
              bandwagon="남이 몰면 따라가기만 하고요", voted_mafia="마피아였던 {v}님한테 투표했었어요",
              accused_mafia="마피아였던 {v}님 제일 먼저 의심했었고요")
EVID_B = dict(voted_town="{w} {v}한테 투표했는데 {v} {r}였잖아", accused_town="{v} 몰았는데 {v} {r}였고",
              judged_town="{v} 처형 찬성했는데 {v} {r}였어", saved_mafia="마피아였던 {v} 처형에 반대했었어",
              abstain="어제 투표도 기권했고", victim_acc="어젯밤 죽은 {v}가 얘 의심하던 중이었어",
              push="오늘 이 사람 저 사람 다 찍고 다니고", quiet="오늘 말도 거의 없고", claim="경찰 주장도 겹치고",
              bandwagon="남이 몰면 따라가기만 하고", voted_mafia="마피아였던 {v}한테 투표했었어",
              accused_mafia="마피아였던 {v} 제일 먼저 의심했었고")
EVID_J["exposed"] = "공지로 {r} 확정 났잖아요"
EVID_J["info_acc"] = "{r}였던 {v}님이 죽기 전에 이 사람 의심하고 있었어요"
EVID_B["info_acc"] = "{r}였던 {v}가 죽기 전에 얘 의심하고 있었어"
EVID_J["police_said"] = "진짜 경찰이었던 {v}님이 이 사람 마피아라고 했잖아요"
EVID_B["police_said"] = "진짜 경찰이었던 {v}가 얘 마피아라고 했잖아"
EVID_B["exposed"] = "공지로 {r} 확정 떴잖아"
TOWNISH = ("voted_mafia", "accused_mafia")
# 사람이 말을 끊어 보낼 때 '아직 안 끝난 말' 같은 끝
UNFINISHED_RE = re.compile(r"(은|는|이|가|을|를|고|데|서|면|랑|하고|근데|그리고|그러니까|아니|아니\s*근데|그게|있잖아|,|…|\.\.)\s*$")
CHALLENGE_RE = re.compile(r"아까|근거|달라|말이\s*돼|말이\s*안|모순|바뀌|왜\s|이상한데|아닌데|거짓말|핑계|수상")
SPLIT_OK = ("chat", "accuse", "accuse_reason", "fu_challenge", "fu_disagree", "doubt", "change_mind", "ans_reason",
            "reply", "propose_vote", "press", "ans_about_yes", "ans_about_no", "fu_press", "expose_pile")


def split_clause(t):
    """사람처럼 두 번에 끊어 보내기: '아니 근데 아까 말한 근거는' / '지금이랑 아예 달라'."""
    t = t.strip()
    if len(t) < 18:
        return [t]
    cuts = [m.end() for m in re.finditer(r"[.!?~…]+\s|ㅋ+\s|(는데|은데|인데|거든|니까|잖아|근데|그리고|는|고|데),?\s", t)
            if .3 * len(t) <= m.end() <= .75 * len(t)]
    if not cuts:
        return [t]
    c = min(cuts, key=lambda i: abs(i - len(t) * .5))
    a, b = t[:c].strip().rstrip(","), t[c:].strip()
    return [a, b] if len(a) >= 5 and len(b) >= 5 else [t]
          # 이 사람이 시민 같아 보이는 근거 (반박용)

GENERIC_CASE = {
    "reason_case": ["{x}님 의심돼요. {r}", "전 {x}님 봐요. {r}", "{x}님 쪽이 계속 걸려요. {r}"],
    "summarize": ["정리 한번 할게요. {r}", "지금까지 보면요, {r}", "한번 정리하면 {r}"],
    "propose_vote": ["시간 얼마 없으니 {x}님으로 모아요. {r}", "이번엔 {x}님 찍어 보죠. {r}", "표 갈리면 안 되니까 {x}님으로 가요. {r}"],
    "rebut": ["{y}님은 아닌 것 같아요. {r}", "그건 좀 아니에요. {r}", "{y}님 몰기엔 근거가 약해요. {r}"],
    "hypo": ["{d}님 죽은 거 보면요, {r}", "어젯밤 {d}님이 당한 게 걸려요. {r}"],
    "fact_check": ["{y}님 {r} 확정인데요?", "{y}님은 {r}로 공개됐잖아요", "아니 {y}님 {r}인 거 다 봤잖아요"],
}
GENERIC_CASE_B = {
    "reason_case": ["{x} 의심돼. {r}", "난 {x} 봐. {r}", "{x} 쪽이 계속 걸려. {r}"],
    "summarize": ["정리 한번 하자. {r}", "지금까지 보면, {r}", "한번 정리하면 {r}"],
    "propose_vote": ["시간 없으니까 {x}로 모으자. {r}", "이번엔 {x} 찍어 보자. {r}", "표 갈리면 안 돼, {x}로 가자. {r}"],
    "rebut": ["{y}는 아닌 거 같아. {r}", "그건 좀 아니지. {r}", "{y} 몰기엔 근거 약해. {r}"],
    "hypo": ["{d} 죽은 거 보면, {r}", "어젯밤 {d} 당한 게 걸려. {r}"],
    "fact_check": ["{y} {r} 확정인데?", "{y}는 {r}로 공개됐잖아", "아니 {y} {r}인 거 다 봤잖아"],
}
GENERIC_CASE.update({
    "expose_pile": ["{x}님 {r} 확정이잖아요. 오늘은 {x}님으로 가죠", "특종 떴네요. {x}님 {r} 확정, 고민할 것도 없어요",
                    "와 {x}님이었구나… 오늘 투표는 정해졌네요", "{x}님 {r} 공개됐으니까 다들 {x}님 찍어요"],
    "exposed_self": ["아 들켰네요 ㅋㅋ", "기자님 누구세요 진짜…", "네 뭐… 할 말이 없네요", "하… 여기까진가 봐요",
                     "혼자는 안 가요. {t}님도 한번 보세요"],
    "dismiss": ["{x}님 말은 이제 안 들을게요", "마피아가 찍는 사람이면 오히려 시민이겠죠", "{x}님은 물귀신 작전이네요 ㅋㅋ"],
})
GENERIC_CASE_B.update({
    "expose_pile": ["{x} {r} 확정이잖아. 오늘은 {x}로 가자", "특종 떴네. {x} {r} 확정, 고민할 것도 없어",
                    "와 {x}였구나… 오늘 투표는 정해졌네", "{x} {r} 공개됐으니까 다들 {x} 찍어"],
    "exposed_self": ["아 들켰네 ㅋㅋ", "기자 누구야 진짜…", "뭐… 할 말이 없네", "하… 여기까진가 보다",
                     "혼자는 안 가. {t}도 한번 봐봐"],
    "dismiss": ["{x} 말은 이제 안 들을래", "마피아가 찍는 사람이면 오히려 시민이겠지", "{x} 물귀신 작전이네 ㅋㅋ"],
})
GENERIC_CASE["jester_bait"] = ["저 좀 수상하죠? ㅋㅋ 찍든가요", "솔직히 제가 마피아면 어쩔 건데요", "아 저 그냥 처형해 주세요 귀찮아요",
                               "어제 제가 누구 찍었는지 기억 안 나요 ㅋㅋ", "{x}님 말고 저 의심해 봐요"]
GENERIC_CASE_B["jester_bait"] = ["나 좀 수상하지? ㅋㅋ 찍든가", "솔직히 내가 마피아면 어쩔 건데", "아 나 그냥 처형해 줘 귀찮아",
                                 "어제 누구 찍었는지 기억 안 나 ㅋㅋ", "{x} 말고 나 의심해 봐"]
GENERIC_CASE["lover_guard"] = ["{x}님은 아니에요. 제가 보증할게요", "{x}님 몰기 전에 다른 사람 먼저 봐요"]
GENERIC_CASE_B["lover_guard"] = ["{x}는 아니야. 내가 보증해", "{x} 몰기 전에 딴 사람 먼저 보자"]
GENERIC_CASE["guard_claim"] = ["{x}님 말은 믿어 봐도 될 것 같아요", "{x}님은 좀 지켜 봐요"]
GENERIC_CASE_B["guard_claim"] = ["{x} 말은 믿어 봐도 될 듯", "{x}는 좀 지켜 보자"]
GENERIC_CASE["jester_doubt"] = ["근데 {x}님 저렇게 대놓고 수상하면 루팡일 수도 있어요", "{x}님 일부러 찍히려는 거 아니에요?"]
GENERIC_CASE_B["jester_doubt"] = ["근데 {x} 저렇게 대놓고 수상하면 루팡일 수도 있어", "{x} 일부러 찍히려는 거 아냐?"]
GENERIC_CASE["vote_say"] = ["{x}님 찍을게요. {r}", "저는 {x}님이요. {r}", "{x}님으로 갑니다. {r}"]
GENERIC_CASE_B["vote_say"] = ["{x} 찍는다. {r}", "난 {x}. {r}", "{x}로 간다. {r}"]
GENERIC_CASE["vote_say_x"] = ["전 기권할게요. 아직 확신이 없어서요", "이번엔 기권이요"]
GENERIC_CASE_B["vote_say_x"] = ["난 기권. 아직 확신이 없어", "이번엔 기권할래"]
GENERIC_CASE["lean_change"] = ["{z}님 말 듣고 보니 맞네요. {x}님으로 바꿀게요. {r}", "생각 바꿨어요. {x}님 쪽이에요. {r}"]
GENERIC_CASE_B["lean_change"] = ["{z} 말 듣고 보니 맞네. {x}로 바꿀게. {r}", "생각 바꿨어. {x} 쪽이야. {r}"]
GENERIC_CASE["ans_case"] = ["{x}님이요. {r}", "전 {x}님이라고 봐요. {r}"]
GENERIC_CASE_B["ans_case"] = ["{x}. {r}", "난 {x}라고 봐. {r}"]
GENERIC_CASE["demand"] = ["{x}님, 이거 해명해 보세요. {r}", "{x}님 할 말 있어요? {r}"]
GENERIC_CASE_B["demand"] = ["{x}, 이거 해명해 봐. {r}", "{x} 할 말 있어? {r}"]
GENERIC_CASE["news"] = ["{r}"]
GENERIC_CASE_B["news"] = ["{r}"]
GENERIC_CASE["endgame"] = ["이제 진짜 정해야 돼요. 전 {x}님 찍을게요. {r}", "마피아는 {x}님이에요. {r}", "{x}님이에요. 확실해요. {r}"]
GENERIC_CASE_B["endgame"] = ["이제 진짜 정해야 돼. 난 {x} 찍는다. {r}", "마피아는 {x}야. {r}", "{x}야. 확실해. {r}"]
GENERIC_CASE["count_case"] = ["머릿수 한번 세 볼게요. {r}", "계산해 보면요, {r}"]
GENERIC_CASE_B["count_case"] = ["머릿수 한번 세 보자. {r}", "계산해 보면, {r}"]
GENERIC.update(GENERIC_CASE)
GENERIC_B.update(GENERIC_CASE_B)

SKILL_DESC_4 = "모든 기록(투표·찬반·누가 누굴 몰았는지·사망자 직업·경찰 주장)을 기억하고 사실끼리 맞춰 모순을 찾아냄. 의심할 땐 '누가 언제 뭘 했다'를 꼭 짚음"
SKILL_DESC = {1: "기록보다 느낌·분위기로 판단하는 편 (\"느낌이 쎄해\" 수준)",
              2: "말투·행동(조용함, 몰아가기, 말 바꿈)을 근거로 판단",
              3: "투표 기록·경찰 주장 같은 사실을 맞춰 보며 논리적으로 판단"}
SKILL_DESC[4] = SKILL_DESC_4
# 사람마다 보는 지점(관점) → 근거 고를 때 가중치 + 프롬프트. 다 같은 얘기 안 하게
LENS = {
    "지훈": ("직감으로 한 명 찍고 짧게 밀어붙임", {}),
    "서연": ("말 바꿈·앞뒤 안 맞는 말", {"accused_town": 1.2, "flip": 1.2}),
    "민재": ("장난 속에 툭 던지는 한마디", {"quiet": .6}),
    "수빈": ("다수 의견을 조심스럽게 따라감", {"push": .6}),
    "현우": ("흐름 정리와 표 모으기", {"saved_mafia": .6}),
    "지은": ("말투·분위기 변화", {"quiet": 1.0}),
    "도윤": ("결정적인 한 방만 짚음", {"saved_mafia": 1.0, "judged_town": .8}),
    "하린": ("투표 기록과 기권", {"voted_town": 1.2, "abstain": 1.2}),
    "태호": ("분위기 띄우며 가볍게", {}),
    "유나": ("궁금한 걸 바로 물어봄", {}),
    "준호": ("타임라인: 누가 언제 누구를 찍고 몰았는지 시간 순서", {"voted_town": 1.5, "judged_town": 1.5, "victim_acc": 1.5}),
    "다은": ("반론: 다수가 미는 의견의 허점, 근거 약한 몰이", {"accused_town": 1.5, "push": 1.2}),
    "승민": ("계산: 남은 인원·직업 수, 오늘 누구를 처형해야 이득인지", {"saved_mafia": 1.0, "claim": 1.5}),
}

FOLLOW_INTENTS = ("fu_dig_c", "fu_counter_c", "fu_agree_c", "fu_dig", "fu_dig_v", "fu_narrow", "fu_challenge", "fu_challenge_v", "fu_press", "fu_share",
                  "fu_bridge", "fu_agree", "fu_disagree", "fu_ack", "chime_q")
ANSWER_INTENTS = ("ans_plain", "ans_reason", "ans_vague", "ans_askback", "ans_deflect")
ASK_INTENTS = ("ask_who", "ask_vote", "ask_about", "ask_silent", "ask_claim")


def classify_answer(text, names_in, asker_name):
    """답의 종류: vague 모름 / askback 되물음 / deflect 딴 데로 돌림 / named 누군가 지목 / other."""
    if re.search(r"(그것보다|나보다|저보다|나 말고|저 말고|물어봐)", text):
        return "deflect"
    if not names_in and (re.search(r"(먼저 말해|너는|넌|님은요|는\?|은\?|님은\?)", text)
                         or ("?" in text and asker_name and name_re(asker_name).search(text))):
        return "askback"
    if names_in and re.search(r"(아닌 것|아닌 거|아니지 않|시민 같|괜찮아|믿어요|믿어$|믿을 만)", text):
        return "cleared"                                   # 누군가를 '아닌 것 같다'고 감싸는 답
    if names_in:
        return "named"
    if re.search(r"(모르|글쎄|아직|감이 없|감 없|비슷해|고민)", text):
        return "vague"
    return "other"


COLORS = ["#ff7a7a", "#ffb35c", "#ffd84d", "#8fd96b", "#5cd6c0", "#5cb8ff", "#8f8cff", "#d78cff",
          "#ff8cc6", "#c9a37a", "#9aa7b8", "#6fd1ff"]

WHO_Q = re.compile(r"누구|누가|어떻게\s*(봐|생각)|어때|고르면|중엔|둘 중|생각은|의견|믿어")


def opinion_question(text):
    """'누가 수상해?' '○○ 어떻게 봐?' 같은 의견 묻기 — 의심이 아님."""
    return "?" in text and bool(WHO_Q.search(text))


ACCUSE_W = ("마피아", "수상", "범인", "의심", "찍", "투표", "이상", "가짜", "거짓", "처형", "죽이")
DEFEND_W = ("아니", "시민", "믿", "억울", "확실", "결백")
CLAIM_RE = re.compile(r"(?:^|[\s.,!~ㅋ])(저|제가|나|내가|난|전)\s*(는|가|은)?\s*(진짜\s*|사실\s*)?경찰\s*(이|입|임|예|인데|이고|이거든)"
                      r"|^\s*경찰\s*(입니다|이에요|예요|임|이야)")

INTENT_DESC = {
    "open": "첫날 인사 겸 분위기 잡는 한마디",
    "accuse": "{x}을(를) 마피아로 의심한다고 말하기",
    "agree": "다른 사람이 {x}을(를) 의심한 것에 동조하기",
    "defend": "나를 의심하는 사람에게 해명하기",
    "claim_mafia": "내가 경찰이라고 밝히고 {x}이(가) 마피아라고 말하기",
    "claim_clear": "내가 경찰이라고 밝히고 {x}은(는) 마피아가 아니라고 말하기",
    "counter": "진짜 경찰은 나라며 {x}이(가) 가짜 경찰이라고 반박하기",
    "dead": "밤사이 죽은 {d}에 대한 반응",
    "quiet": "아직 판단이 안 선다는 한마디",
    "vote": "{x}에게 투표하겠다고 말하기",
    "night_mafia": "마피아 동료에게 오늘 밤 {x}을(를) 제거하자고 말하기",
    "spy_contact": "마피아에게 내가 스파이라며 접선 인사하기",
    "last_defense": "처형 직전 최후 변론: 내가 왜 처형되면 안 되는지 간절하게 호소하기 (진짜 직업을 밝힐지는 전략적으로 판단)",
    "judge_yes": "{x}의 처형에 찬성한다고 짧게 말하기",
    "judge_no": "{x}의 처형에 반대한다고 짧게 말하기",
    "reply": "방금 {x}이(가) 나한테 한 말에 대답하기: \"{q}\"",
    "chat": "지금 대화 흐름에 자연스럽게 한마디 (질문에 답하기 / 누군가의 말에 동의·반박 / 근거를 대고 의심 / 궁금한 걸 질문)",
    "ask": "{x}에게 의견이나 근거를 물어보기",
    "self_intro": "사회자가 부른 내 자기소개 차례: 내 캐릭터답게 가볍게 한 줄 자기소개 (직업은 절대 밝히지 말 것, 마피아면 시민인 척)",
    "intro_react": "방금 {x}이(가) 한 자기소개를 장난스럽게 살짝 의심하거나 놀리는 한마디",
    "accept": "{x}의 해명을 듣고 납득했다는 짧은 한마디",
    "ask_who": "{x}에게 지금 누가 제일 수상한지 물어보기",
    "ask_vote": "{x}에게 어제 왜 {y}에게 투표했는지 물어보기",
    "ask_about": "{x}에게 {y}을(를) 어떻게 보는지 물어보기",
    "ask_silent": "말이 없는 {x}에게 한마디 해 보라고 하기",
    "ask_claim": "{x}에게 {y}의 경찰 주장을 믿는지 물어보기",
    "ans_plain": "{x}의 질문(\"{q}\")에 의심 가는 사람 이름({t})만 짧게 답하기",
    "ans_reason": "{x}의 질문(\"{q}\")에 {t}이(가) 수상하다고 답하고 이유를 하나 대기: {r}",
    "ans_vague": "{x}의 질문(\"{q}\")에 아직 잘 모르겠다고 솔직하게 답하기",
    "ans_askback": "{x}의 질문(\"{q}\")에 바로 답하지 않고 {x}는 어떻게 생각하는지 되묻기",
    "ans_deflect": "{x}의 질문(\"{q}\")을 슬쩍 피하고 {z} 쪽으로 화제를 돌리기",
    "vote_decide": "투표 시간. 지금까지 대화와 내 속마음 기록을 보고 처형할 사람을 정하기 (후보: {q}). 기권은 정말 아무 근거가 없을 때만 — 웬만하면 한 명 고르기",
    "judge_decide": "{x}의 처형 찬반 투표. 지금까지 대화와 {x}의 최후 변론을 보고 찬성/반대 정하기",
    "night_decide": "밤. 내 능력을 쓸 대상을 후보 중에서 고르기 (후보: {q})",
    "fu_dig_c": "{x}가 {y}은(는) 아닌 것 같다고 함(\"{q}\"). 왜 {y}을(를) 믿는지 묻기",
    "fu_counter_c": "{x}는 {y}을(를) 감쌌지만(\"{q}\") 나는 {y}이(가) 좀 걸린다고 말하기",
    "fu_agree_c": "{x}가 {y}은(는) 아닌 것 같다고 함(\"{q}\"). 나도 {y}은(는) 괜찮아 보인다고 맞장구",
    "ans_clear": "{x}가 왜 {y}을(를) 믿냐고 물음(\"{q}\"). {y}이(가) 괜찮아 보이는 이유 하나 대기",
    "ans_hold": "{x}가 내 근거가 약하다고 함(\"{q}\"). 그래도 내 생각을 굽히지 않기",
    "ans_concede": "{x}가 내 근거가 약하다고 함(\"{q}\"). 그럴 수도 있다고 한발 물러서기",
    "ans_stuck": "{x}가 계속 누군지 말하라고 함(\"{q}\"). 진짜 감이 없다고 솔직하게 말하기",
    "ans_about_yes": "{x}가 {y}을(를) 어떻게 보냐고 물음(\"{q}\"). {y}이(가) 좀 수상하다고 답하기",
    "ans_about_no": "{x}가 {y}을(를) 어떻게 보냐고 물음(\"{q}\"). {y}은(는) 괜찮아 보인다고 답하기",
    "ans_vote": "{x}가 어제 왜 {y}에게 투표했냐고 물음(\"{q}\"). 그때의 이유를 짧게 답하기",
    "ans_claim_yes": "{x}가 {y}의 경찰 주장을 믿냐고 물음(\"{q}\"). 믿는 쪽으로 답하기",
    "ans_claim_no": "{x}가 {y}의 경찰 주장을 믿냐고 물음(\"{q}\"). 의심된다고 답하기",
    "fu_dig": "{x}가 방금 {y}을(를) 지목했음(\"{q}\"). 왜 {y}인지 이유를 캐묻기",
    "fu_dig_v": "{x}가 방금 모르겠다고 함(\"{q}\"). 그래도 한 명 고른다면 누군지 다시 묻기",
    "fu_narrow": "{x}의 답(\"{q}\")을 듣고 {y}와 {z} 둘 중에 고르라고 좁혀서 묻기",
    "fu_challenge": "{x}의 답(\"{q}\")이 근거가 약하다고 짚기",
    "fu_challenge_v": "{x}가 계속 모르겠다고만 하는 게(\"{q}\") 오히려 수상하다고 짚기",
    "fu_press": "{x}가 질문을 피함(\"{q}\"). 대답하라고 다시 찌르기",
    "fu_share": "{x}의 답(\"{q}\")을 듣고 내 생각은 {t}이(가) 수상하다고 말하기",
    "fu_bridge": "{x}의 답(\"{q}\")을 듣고 {z}에게도 의견을 물어 대화에 끌어들이기 (주제: {y})",
    "fu_agree": "{x}가 {y}을(를) 지목한 것(\"{q}\")에 동의하기",
    "fu_disagree": "{x}가 {y}을(를) 지목한 것(\"{q}\")에 동의하지 않는다고 말하기",
    "press": "{x}의 해명이 약하다며 구체적인 허점을 짧게 물어보기",
    "doubt": "다들 {x}만 몰아가는데 근거가 약하다며 제동 걸기",
    "change_mind": "어제는 {y}을(를) 의심했지만 지금은 {x}이(가) 더 수상하다고 생각이 바뀐 걸 말하기",
    "accuse_reason": "{x}의 투표나 말 바꿈을 근거로 짧게 의심하기",
    "ghost": "죽은 사람끼리만 보는 유령 채팅에서 {x}의 말에 편하게 대답하기: \"{q}\" (이제 죽었으니 내 직업을 말해도 됨)",
}

# ---------------------------------------------------------------- 감정 (긁혔을 때)
# 욕·비아냥·깐족·같은 사람의 반복 몰이에 화가 쌓이고(성격별 민감도), 시간이 지나면 식음.
# 단계 1 살짝 / 2 기분 나쁨 / 3 흥분. 흥분하면 말이 길어지고 두세 마디로 몰아침.
# 반응: snap 날카롭게 / calm 차분히 선 긋기 / laugh 웃어넘김 / hurt 상처 / cold 무시·차갑게
#       counter 역공·비꼼 / fluster 당황.  흥분(3단계)에서는 heat 쪽으로 바뀜(차분한 사람도 결국 터짐)
# cap: 같은 사람에게 하루 몇 번까지 대꾸 (넘으면 무시), sorry: 식은 뒤 사과할 확률, sulk: 상처받으면 한동안 조용
# side: 남이 싸울 때 — mediate 말림 / defend 당한 사람 편 / fuel 부추김 / none
TEMPER = {
    "지훈": dict(sens=.7, low="snap", high="snap", cap=3, sorry=.15, sulk=False, side="none"),
    "서연": dict(sens=.3, low="calm", high="snap", cap=4, sorry=.6, sulk=False, side="mediate"),
    "준호": dict(sens=.25, low="calm", high="counter", cap=3, sorry=.5, sulk=False, side="mediate"),
    "다은": dict(sens=.45, low="counter", high="snap", cap=4, sorry=.3, sulk=False, side="defend"),
    "승민": dict(sens=.2, low="calm", high="cold", cap=3, sorry=.4, sulk=False, side="mediate"),
    "민재": dict(sens=.3, low="laugh", high="snap", cap=3, sorry=.3, sulk=False, side="fuel"),
    "수빈": dict(sens=.85, low="hurt", high="hurt", cap=1, sorry=0, sulk=True, side="none"),
    "현우": dict(sens=.4, low="calm", high="snap", cap=2, sorry=.5, sulk=False, side="mediate"),
    "지은": dict(sens=.7, low="hurt", high="snap", cap=3, sorry=.5, sulk=False, side="defend"),
    "도윤": dict(sens=.4, low="cold", high="cold", cap=1, sorry=0, sulk=False, side="none"),
    "하린": dict(sens=.6, low="counter", high="counter", cap=5, sorry=.1, sulk=False, side="fuel"),
    "태호": dict(sens=.2, low="laugh", high="calm", cap=2, sorry=.3, sulk=False, side="mediate"),
    "유나": dict(sens=.6, low="fluster", high="hurt", cap=2, sorry=.2, sulk=True, side="defend"),
}
DEFAULT_TEMPER = dict(sens=.5, low="calm", high="snap", cap=2, sorry=.3, sulk=False, side="none")

QUIRK = {                                                   # 캐릭터별 말버릇 (기본 대사에 가끔 섞임)
    "민재": dict(pre=["ㅋㅋ ", "아 "], post=[" ㅋㅋㅋ", " ㅋㅋ", " 개웃기네"]),
    "지은": dict(pre=["헐 ", "어머 "], post=[" ㅠㅠ", " ㅎㅎ", "!!"]),
    "도윤": dict(pre=["... "], post=["..", "."]),
    "유나": dict(pre=["어 ", "음 "], post=["?!", " ㅎㅎ"]),
    "태호": dict(pre=["자자 ", "에이 "], post=[" ㅋㅋ", " 하하"]),
    "하린": dict(pre=["흠 ", "잠깐 "], post=["?", " 수상해"]),
    "지훈": dict(pre=["아니 ", "딱 봐도 "], post=["", "."]),
    "서연": dict(pre=["정리하면 ", "일단 "], post=["."]),
    "현우": dict(pre=["자 ", "그러니까 "], post=[""]),
    "수빈": dict(pre=["저.. ", "음 "], post=["..", " ㅠ"]),
}

SWEAR_LV = {"민재": 2, "하린": 2, "태호": 2, "지훈": 2,      # 2: 흥분하면 급발진하듯 자주 / 1: 가끔
            "현우": 1, "서연": 1, "지은": 1, "승민": 1, "다은": 1}
HOT_PRE = {"ban": ["아 씨 ", "아오 ", "젠장, ", "아 놔 ", "에라이 ", "이씨 "],
           "jon": ["아 씨 ", "아오 ", "아 진짜 ", "젠장, ", "아 놔 "]}
HOT_POST = {"ban": [" 아오 빡쳐", " 개오바네", " 미치겠네 진짜", " 열받네"],
            "jon": [" 아 열받네요", " 개오바예요", " 미치겠네요 진짜"]}
HOT_INTENTS = ("defend", "accuse", "accuse_reason", "counter", "why", "doubt", "press", "demand", "last_defense",
               "fu_challenge", "ans_case", "claim_mafia", "lean_change")
STRONG_SWEAR_RE = re.compile(r"(시발|씨발|씨빨|ㅅㅂ|ㅆㅂ|ㅅ\s?ㅂ|병신|ㅂㅅ|븅신|좆|ㅈ같|존나|ㅈㄴ|개새|새끼|꺼져|닥쳐|닥치|"
                             r"지랄|ㅈㄹ|등신|또라이|미친놈|미친년|ㄲㅈ|ㄷㅊ|엿 ?먹)")
LIGHT_J = {
    "react": ["아 씨..", "미쳤네요 ㅋㅋ", "헐 개웃겨", "아오 진짜", "와 이건 개오바"],
    "accuse": ["{x}님 개수상한데요", "아 씨 {x}님 좀 이상해요", "아오 {x}님 진짜 수상해요"],
    "defend": ["아 씨 저 아니라고요", "개억울하네요 진짜", "아오 미치겠네 저 아니에요"],
    "why": ["뭔 소리예요 ㅋㅋ", "아 씨 왜요?"],
    "fu_challenge": ["그건 좀 개억지 아니에요?"],
    "tp_snap2": ["아 씨 말 좀 가려서 하세요", "아 빡치네 진짜"],
    "tp_snap3": ["아 진짜 빡치네요! 근거나 대세요", "아 씨 왜 자꾸 저만 갖고 그래요"],
    "tp_counter2": ["개찔리나 보네요 ㅋㅋ"],
}
LIGHT_B = {
    "react": ["아 씨 ㅋㅋ", "미쳤다 ㅋㅋ", "헐 개웃겨", "아 놔", "아오 열받아", "에라이"],
    "accuse": ["{x} 개수상한데", "아 씨 {x} 좀 이상해", "아오 {x} 딱 봐도 수상하잖아"],
    "defend": ["아 씨 나 아니라고", "개억울하네 진짜", "아오 미치겠네 나 아니라니까"],
    "why": ["뭔 소리야 ㅋㅋ", "아 씨 왜?"],
    "fu_challenge": ["그건 좀 개억지 아님?"],
    "tp_snap2": ["아 씨 말 좀 가려서 해", "아 빡치네 진짜"],
    "tp_snap3": ["아 진짜 빡치네! 근거나 대", "젠장 왜 자꾸 나만 갖고 그래"],
    "tp_counter2": ["개찔리나 보네 ㅋㅋ"],
    "tp_laugh2": ["아 놔 ㅋㅋ 왜 그래"],
}
SWEAR_RE = re.compile(r"(시발|씨발|씨빨|ㅅㅂ|ㅆㅂ|ㅅ\s?ㅂ|병신|ㅂㅅ|븅신|좆|ㅈ같|존나|ㅈㄴ|개새|새끼|꺼져|닥쳐|닥치|미친|ㅁㅊ|"
                      r"또라이|지랄|ㅈㄹ|멍청|등신|ㄲㅈ|ㄷㅊ)")
INSULT_RE = re.compile(r"(노답|한심|어이없|헛소리|개소리|입 ?다물|조용히 ?해|그만 ?좀|됐고|관심 ?없|짜증|답답|무식|바보)")
TEASE_RE = re.compile(r"(ㅉㅉ|찔리|긁혔|긁힘|발끈|쫄았|쫄리|들켰|어휴|퉤|웃기네|티 ?나|ㅗ|ㅋㅋ+\s*(마피아|범인)\s*(확정|맞네))")


def provocation(text):
    """(세기, 종류) — 욕 1.6 / 비아냥 1.1 / 깐족 .7 / 없음 0."""
    if SWEAR_RE.search(text):
        return 1.6, "swear"
    if INSULT_RE.search(text):
        return 1.1, "insult"
    if TEASE_RE.search(text):
        return .7, "tease"
    if re.search(r"(아 씨|개수상|개억지|빡치|젠장)", text):
        return .4, "light"
    return 0, None


TEMPER_J = {
    "tp_snap1": ["말이 좀 심하시네요", "왜 그렇게 말해요?", "아 좀 그렇네요"],
    "tp_snap2": ["아니 말 좀 가려서 하세요", "뭐라고요? 저한테요?", "왜 저한테 시비예요?"],
    "tp_snap3": ["아니 진짜 어이없네요! 근거나 대고 말하세요", "계속 그러시면 저도 {x}님 찍어요 ㅡㅡ", "아니 왜 자꾸 저만 갖고 그래요? 진짜 짜증나네"],
    "tp_calm1": ["그렇게 말씀하실 것까진 없잖아요", "흥분하지 말고 근거로 얘기해요"],
    "tp_calm2": ["말씀이 좀 지나치신 것 같아요", "저 계속 근거 말했는데요", "감정적으로 가지 마시죠"],
    "tp_calm3": ["아니 제가 아까부터 근거 말했잖아요. 이건 좀 아니죠", "이렇게 몰아가는 게 오히려 더 수상해요. 다들 {x}님 보세요"],
    "tp_laugh1": ["ㅋㅋㅋ 왜 긁혀", "ㅋㅋ 진정하세요", "ㅋㅋㅋㅋ 아 웃기네"],
    "tp_laugh2": ["ㅋㅋ 아 왜 그래요", "에이 너무하시네 ㅋㅋ", "ㅋㅋ 저 상처받아요~"],
    "tp_laugh3": ["아 이건 좀 기분 나쁘네요 ㅋㅋ.. 진짜로요", "웃자고 하는 말 아니죠? 저 진짜 시민이에요"],
    "tp_hurt1": ["아.. 왜 그렇게 말해요ㅠ", "헐 너무해요ㅠ"],
    "tp_hurt2": ["저 진짜 상처받았어요..", "말을 꼭 그렇게 해야 돼요?ㅠ"],
    "tp_hurt3": ["아 진짜 너무하시네요ㅠㅠ 저 그냥 말 안 할게요", "다들 저만 몰아가고.. 진짜 속상하네요ㅠ"],
    "tp_cold2": ["...그만하시죠", "대꾸 안 할게요"],
    "tp_cold3": ["그만하세요", "{x}님 말에는 더 대답 안 합니다"],
    "tp_counter1": ["찔려서 그래요? ㅋㅋ", "왜 이렇게 예민해요"],
    "tp_counter2": ["저한테 화내는 거 보니 더 수상한데요", "말 돌리지 말고 대답이나 해요"],
    "tp_counter3": ["{x}님 진짜 수상하네요. 다들 {x}님 보세요", "발끈하는 거 보니 확실하네요 ㅋㅋ 다들 봤죠?"],
    "tp_fluster1": ["헉 저한테 왜요ㅠ", "네? 갑자기요?"],
    "tp_fluster2": ["아니 저 진짜 아니에요ㅠ", "왜 저한테만 그래요ㅠ"],
    "tp_fluster3": ["아 진짜 왜 그러세요ㅠㅠ 저 아무것도 안 했는데", "저한테 자꾸 왜 그래요ㅠ 속상해요"],
    "tp_mediate": ["다들 진정하고 근거로 얘기해요", "싸우지 말고 투표 얘기해요", "워워 진정해요"],
    "tp_defend": ["{v}님한테 말이 좀 심하신데요", "그렇게까지 할 필요는 없잖아요", "{v}님 괜찮아요?"],
    "tp_fuel": ["오 싸운다 ㅋㅋ", "ㅋㅋㅋ 분위기 무엇", "ㅋㅋ 둘 중 하나는 마피아네"],
    "tp_sorry": ["아까는 제가 좀 흥분했네요", "아까 말 심했으면 미안해요", "아까는 좀 예민했어요 ㅎㅎ"],
}
TEMPER_B = {
    "tp_snap1": ["말이 좀 심한데?", "왜 그렇게 말해?", "아 좀 그렇네"],
    "tp_snap2": ["아니 말 좀 가려서 해", "뭐? 나한테?", "왜 나한테 시비야?"],
    "tp_snap3": ["아니 진짜 어이없네! 근거나 대고 말해", "계속 그러면 나도 {x} 찍는다 ㅡㅡ", "아니 왜 자꾸 나만 갖고 그래? 진짜 짜증나네"],
    "tp_calm1": ["그렇게까지 말할 건 없잖아", "흥분하지 말고 근거로 얘기하자"],
    "tp_calm2": ["말이 좀 지나친 거 같아", "나 계속 근거 말했는데", "감정적으로 가지 말자"],
    "tp_calm3": ["아니 내가 아까부터 근거 말했잖아. 이건 좀 아니지", "이렇게 몰아가는 게 오히려 더 수상해. 다들 {x} 봐봐"],
    "tp_laugh1": ["ㅋㅋㅋ 왜 긁혀", "ㅋㅋ 진정해", "ㅋㅋㅋㅋ 아 웃기네"],
    "tp_laugh2": ["ㅋㅋ 아 왜 그래", "에이 너무하네 ㅋㅋ", "ㅋㅋ 나 상처받아~"],
    "tp_laugh3": ["아 이건 좀 기분 나쁘다 ㅋㅋ.. 진짜로", "웃자고 하는 말 아니지? 나 진짜 시민이야"],
    "tp_hurt1": ["아.. 왜 그렇게 말해ㅠ", "헐 너무해ㅠ"],
    "tp_hurt2": ["나 진짜 상처받았어..", "말을 꼭 그렇게 해야 돼?ㅠ"],
    "tp_hurt3": ["아 진짜 너무하네ㅠㅠ 나 그냥 말 안 할래", "다들 나만 몰아가고.. 진짜 속상해ㅠ"],
    "tp_cold2": ["...그만해", "대꾸 안 할게"],
    "tp_cold3": ["그만해", "{x} 말엔 더 대답 안 해"],
    "tp_counter1": ["찔려서 그래? ㅋㅋ", "왜 이렇게 예민해"],
    "tp_counter2": ["나한테 화내는 거 보니 더 수상한데", "말 돌리지 말고 대답이나 해"],
    "tp_counter3": ["{x} 진짜 수상하네. 다들 {x} 봐", "발끈하는 거 보니 확실하네 ㅋㅋ 다들 봤지?"],
    "tp_fluster1": ["헉 나한테 왜ㅠ", "응? 갑자기?"],
    "tp_fluster2": ["아니 나 진짜 아니야ㅠ", "왜 나한테만 그래ㅠ"],
    "tp_fluster3": ["아 진짜 왜 그래ㅠㅠ 나 아무것도 안 했는데", "나한테 자꾸 왜 그래ㅠ 속상해"],
    "tp_mediate": ["다들 진정하고 근거로 얘기하자", "싸우지 말고 투표 얘기하자", "워워 진정"],
    "tp_defend": ["{v}한테 말이 좀 심한데", "그렇게까지 할 필요는 없잖아", "{v} 괜찮아?"],
    "tp_fuel": ["오 싸운다 ㅋㅋ", "ㅋㅋㅋ 분위기 무엇", "ㅋㅋ 둘 중 하나는 마피아네"],
    "tp_sorry": ["아까는 내가 좀 흥분했네", "아까 말 심했으면 미안", "아까는 좀 예민했어 ㅎㅎ"],
}
GENERIC.update(TEMPER_J)
GENERIC_B.update(TEMPER_B)
TEMPER_DESC = dict(snap="날카롭게 받아치기", calm="차분하게 선을 긋기", laugh="웃어넘기기", hurt="상처받은 티 내기",
                   cold="차갑고 짧게 끊기", counter="비꼬며 역으로 의심하기", fluster="당황해서 억울해하기")
LEVEL_DESC = {1: "살짝 기분 나쁜 정도, 짧게", 2: "기분 나쁨이 드러나게", 3: "흥분해서 감정적으로, 두세 문장으로 몰아치듯 (욕은 절대 금지)"}
for _k in list(TEMPER_J):
    if _k[:-1] in ("tp_snap", "tp_calm", "tp_laugh", "tp_hurt", "tp_cold", "tp_counter", "tp_fluster"):
        _t, _lv = _k[3:-1], int(_k[-1])
        INTENT_DESC[_k] = "{x}이(가) 나를 긁음(\"{q}\"). " + TEMPER_DESC[_t] + " — " + LEVEL_DESC[_lv]
INTENT_DESC.update({
    "jester_bait": "월급루팡답게 일부러 의심받을 만한 수상한 말 (앞뒤 안 맞거나 과하게 도발). 정체(루팡)는 절대 말하지 않기",
    "lover_guard": "의심받는 {x}을(를) 감싸기 (연인이라고 직접 밝히진 않음)",
    "guard_claim": "{x}의 말을 믿어 보자고, {x}을(를) 지켜 주자고 은근히 말하기",
    "jester_doubt": "{x}이(가) 너무 대놓고 수상하게 굴어서 처형당하고 싶은 월급루팡일 수도 있다고 짚기",
    "vote_say": "방금 {x}에게 투표함. 왜 찍었는지 한 마디 (근거: {r})",
    "vote_say_x": "이번 투표는 기권함. 짧게 이유",
    "lean_change": "투표 의향을 {y}에서 {x}(으)로 바꿈. {z}이(가) 있으면 그 사람 말에 설득됐다고 인정. 근거: {r}",
    "ans_case": "방금 받은 질문에 대답하면서 결론을 분명히: {x}이(가) 마피아라고, 근거와 함께. 근거: {r}",
    "demand": "결정적 순간. 가장 의심되는 {x}에게 근거를 들이밀며 해명을 요구하기. 근거: {r}",
    "news": "방금 사회자 공지({q})에 바로 반응해서, 그 공지로 알게 된 사실로 마피아 후보를 좁히기. 다른 얘기 말고 공지 내용에 집중. 추리(이 사실만 근거로): {r}",
    "endgame": "결정적 순간(오늘 틀리면 짐). {x}이(가) 마피아라고 결론 내리고 근거와 함께 '오늘 {x} 찍는다'고 분명히 말하기. 근거: {r}",
    "count_case": "남은 인원과 마피아 편 수를 계산해서 오늘 투표가 얼마나 중요한지 말하기. 계산(이 숫자만): {r}",
    "expose_pile": "방금 공지로 {x}의 직업이 {r}(마피아 편)로 공개됨. 오늘은 {x}에게 투표하자고 확실하게 말하기",
    "exposed_self": "내 직업(마피아 편)이 방금 공지로 모두에게 공개됨. 더 우길 수 없으니 체념하거나 허탈하게 한마디 (남 탓 우기기 금지)",
    "dismiss": "직업이 마피아로 공개된 {x}이(가) 남을 의심함. 마피아 말이니 걸러 듣자고 한마디",
    "reason_case": "{x}이(가) 마피아 같다고 근거를 들어 추리하기. 근거(이 사실만 쓸 것): {r}",
    "summarize": "지금까지 나온 걸 정리하고 내 결론 말하기. 정리할 내용(이 사실만): {r}",
    "propose_vote": "투표 시간이 다가오니 {x}에게 표를 모으자고 제안하기. 근거: {r}",
    "rebut": "{x}이(가) {y}을(를) 의심한 것에 근거를 들어 반박하기. 반박 근거: {r}",
    "hypo": "어젯밤 {d}이(가) 죽은 걸 보고 추리하기: {r}",
    "fact_check": "{x}이(가) {y}을(를) 의심했는데 {y}은(는) 이미 {r}로 공개 확정된 사람이라고 짚기 (몰아가는 {x}이(가) 이상하다는 뉘앙스 가능)",

    "tp_mediate": "{x}와 {v}이(가) 싸우는 중. 진정하라고 말리기",
    "tp_defend": "{x}가 {v}에게 심하게 말함(\"{q}\"). {v} 편을 들어 주기",
    "tp_fuel": "{x}와 {v}이(가) 싸우는 걸 보고 재밌다는 듯 한마디",
    "tp_sorry": "아까 {x}한테 흥분해서 말한 걸 살짝 사과하거나 머쓱해하기",
})
TEMPER_INTENTS = tuple(INTENT_DESC_k for INTENT_DESC_k in INTENT_DESC if INTENT_DESC_k.startswith("tp_"))


def heated(intent):
    return intent.startswith("tp_") and intent.endswith("3")

# ---------------------------------------------------------------- 💣 폭탄 이벤트
PENALTY_W = (("jail", 25), ("novote", 30), ("noability", 25), ("roulette", 20))
ROULETTE = (("pass", "🆗 통과", 40), ("novote", "🗳 투표권 없음", 20), ("noability", "🚫 능력 사용 불가", 20),
            ("jail", "🔒 감옥", 12), ("lost", "💀 능력 소멸", 8))
PEN_SHORT = {"jail": "감옥", "novote": "투표X", "noability": "능력X", "roulette": "룰렛", "lost": "소멸", "pass": "통과"}
PEN_LABEL = {"jail": "🔒 감옥행 (내일 아침 석방)", "novote": "🗳 오늘 투표권 없음", "noability": "🚫 오늘 밤 능력 사용 불가",
             "roulette": "🎰 룰렛!", "lost": "💀 능력 소멸 (게임 끝까지)", "pass": "🆗 통과"}
# 폭탄이 가까이 오면: flee 도망 / stay 버팀 / approach 일부러 다가감
BOMB_MOVE = {"지훈": "stay", "서연": "stay", "민재": "flee", "수빈": "flee", "현우": "stay", "지은": "flee",
             "도윤": "stay", "하린": "approach", "태호": "approach", "유나": "flee"}

BOMB_J = {   # 존댓말 기본 (캐릭터 대사가 없을 때)
    "ev_got": ["아 왜 저예요!!", "잠깐잠깐", "헉 폭탄이다"],
    "ev_passed": ["잘 받으세요~", "휴 살았다", "ㅋㅋ 이제 제 거 아니에요"],
    "ev_flee": ["오지 마세요!!", "저 말고요!!", "으악 저리 가요"],
    "ev_jail": ["아니 감옥이라뇨!", "이건 너무하잖아요", "억울해요 진짜"],
    "ev_novote": ["투표도 못 하네요..", "아 투표권이..", "에이 하필"],
    "ev_noability": ["아 짜증나네요", "하필 오늘..", "에이 참"],
    "ev_roulette": ["제발 통과..", "아 떨려요", "제발제발"],
    "ev_rpass": ["살았다!!", "예스!!", "휴 통과!"],
    "ev_rlost": ["망했다..", "아 이건 진짜 아니다", "끝났네요.."],
    "ev_rother": ["하..", "에휴", "그래도 이 정도면.."],
    "ev_see_laugh": ["ㅋㅋㅋㅋ", "아 웃겨 ㅋㅋ", "펑 ㅋㅋㅋ"],
    "ev_see_comfort": ["{x}님 괜찮아요?", "아이고 {x}님..", "{x}님 힘내요"],
    "ev_see_tease": ["그럴 줄 알았어요 ㅋㅋ", "{x}님 운 없네요 ㅋㅋ", "역시 {x}님"],
}
BOMB_B = {
    "ev_got": ["아 왜 나야!!", "잠깐잠깐", "헉 폭탄이다"],
    "ev_passed": ["잘 받아~", "휴 살았다", "ㅋㅋ 이제 내 거 아님"],
    "ev_flee": ["오지 마!!", "나 말고!!", "으악 저리 가"],
    "ev_jail": ["아니 감옥이라니!", "이건 너무하잖아", "억울해 진짜"],
    "ev_novote": ["투표도 못 하네..", "아 투표권이..", "에이 하필"],
    "ev_noability": ["아 짜증나", "하필 오늘..", "에이 참"],
    "ev_roulette": ["제발 통과..", "아 떨려", "제발제발"],
    "ev_rpass": ["살았다!!", "예스!!", "휴 통과!"],
    "ev_rlost": ["망했다..", "아 이건 진짜 아니다", "끝났네.."],
    "ev_rother": ["하..", "에휴", "그래도 이 정도면.."],
    "ev_see_laugh": ["ㅋㅋㅋㅋ", "아 웃겨 ㅋㅋ", "펑 ㅋㅋㅋ"],
    "ev_see_comfort": ["{x} 괜찮아?", "아이고 {x}..", "{x} 힘내"],
    "ev_see_tease": ["그럴 줄 알았다 ㅋㅋ", "{x} 운 없네 ㅋㅋ", "역시 {x}"],
}
# 캐릭터별 (자기 말투로) — 성격이 묻어나게
BOMB_P = {
    "지훈": {"ev_got": ["아 뭐예요 이거", "왜 저한테 와요", "바로 넘깁니다"], "ev_passed": ["가져가세요", "끝", "넘겼어요"],
            "ev_jail": ["말도 안 돼요", "아니 감옥은 좀..", "어이없네요"], "ev_noability": ["짜증나네요", "하..", "에이"],
            "ev_rpass": ["됐다", "통과요", "오케이"], "ev_rlost": ["하 진짜..", "최악이네요", "망했네"]},
    "서연": {"ev_got": ["어머 저요?", "침착하게.. 넘길게요", "어디로 넘기죠"], "ev_passed": ["죄송해요 ㅎㅎ", "휴..", "부탁드려요~"],
            "ev_jail": ["이건 좀 억울하네요", "감옥이라니..", "하필 지금"], "ev_novote": ["투표 못 하는 건 아쉽네요", "아쉽네요..", "오늘은 지켜볼게요"],
            "ev_rpass": ["다행이다", "휴 살았네요", "통과했어요!"], "ev_rlost": ["아.. 이건 아니죠", "어떡해요", "속상하네요"]},
    "민재": {"ev_got": ["아 씨 왜 나야 ㅋㅋ", "으악 폭탄 ㅋㅋㅋ", "잠깐만 잠깐만"], "ev_passed": ["잘 받아~ ㅋㅋ", "ㅋㅋㅋ 바이바이", "선물이야~"],
            "ev_flee": ["ㅋㅋ 오지 마!!", "도망간다~", "못 잡지롱"], "ev_jail": ["아 감옥 ㅋㅋㅋ 실화냐", "억울하다 진짜 ㅋㅋ", "나 무죄야!!"],
            "ev_rpass": ["ㅋㅋㅋ 살았다!!", "예스!!!", "럭키 ㅋㅋ"], "ev_rlost": ["아 망했다 ㅋㅋ..", "이게 되네..", "ㅋㅋ 끝났다"]},
    "수빈": {"ev_got": ["어.. 어떡해요ㅠ", "저요?ㅠㅠ", "무서워요"], "ev_passed": ["죄송해요ㅠ", "휴..", "미안해요.."],
            "ev_flee": ["오지 마세요ㅠ", "저 말고요ㅠㅠ", "으.."], "ev_jail": ["흑.. 감옥이요?", "너무해요ㅠ", "저 아무것도 안 했는데.."],
            "ev_rpass": ["다행이다ㅠ", "휴..", "살았어요ㅠ"], "ev_rlost": ["ㅠㅠㅠ", "어떡해..", "망했어요ㅠ"]},
    "현우": {"ev_got": ["자 침착하게", "아 제가 받았네요", "누구한테 줄까"], "ev_passed": ["부탁해요", "넘깁니다~", "잘 받으셨죠?"],
            "ev_jail": ["감옥이면 할 수 없죠..", "아 정리해야 하는데", "하필.."], "ev_novote": ["투표 못 하는 건 아쉽네요", "다들 잘 판단해 주세요", "아쉽네요"],
            "ev_rpass": ["다행이네요", "통과!", "휴"], "ev_rlost": ["아.. 이건 크네요", "하..", "어쩔 수 없죠"]},
    "지은": {"ev_got": ["꺄 왜 저예요ㅠㅠ", "헐 폭탄!!", "어떡해어떡해"], "ev_passed": ["미안해요~ㅎㅎ", "휴 살았다", "잘 받아요~"],
            "ev_flee": ["꺄 오지 마요!!", "저 말고요ㅠ", "도망!!"], "ev_jail": ["헐 감옥이요?ㅠㅠ", "너무해요ㅠ", "억울해ㅠㅠ"],
            "ev_rpass": ["꺄 살았다!!", "대박 통과!!", "다행이다ㅠㅠ"], "ev_rlost": ["헐ㅠㅠ 어떡해", "망했어요ㅠ", "이건 너무해ㅠ"]},
    "도윤": {"ev_got": ["...", "음", "넘깁니다"], "ev_passed": ["...", "끝", "받으세요"], "ev_jail": ["...알겠습니다", "흠", "그렇군요"],
            "ev_rpass": ["다행", "음", "통과"], "ev_rlost": ["...", "흠", "아쉽네요"]},
    "하린": {"ev_got": ["흥 누구 줄까", "아 씨 나야?", "딱 의심 가는 사람 있지"], "ev_passed": ["잘 받아 ㅋㅋ", "의심 가는 사람한테 줬어", "가져가~"],
            "ev_jail": ["이거 누가 꾸몄지?", "억울해 진짜", "나 가두면 손해야"], "ev_noability": ["아 빡치네", "하필", "에이"],
            "ev_rpass": ["역시 나야", "통과 ㅋㅋ", "봤지?"], "ev_rlost": ["아 진짜..", "말도 안 돼", "젠장"]},
    "태호": {"ev_got": ["아이고 나한테 왔네 ㅋㅋ", "하하 이거 뜨겁다", "자 누가 받을래~"], "ev_passed": ["선물이야~ ㅋㅋ", "잘 받아라~", "하하 살았다"],
            "ev_jail": ["아이고 감옥이라니 ㅋㅋ", "나 금방 나온다~", "억울하네 ㅋㅋ"], "ev_novote": ["투표는 너희가 해 ㅋㅋ", "아이고", "하하 쉬어야겠다"],
            "ev_rpass": ["하하 살았다!!", "운 좋네 ㅋㅋ", "오예~"], "ev_rlost": ["아이고 망했네 ㅋㅋ", "이건 좀 아프다", "하하.. 하"]},
    "유나": {"ev_got": ["헉 나?? 어떡해", "으아아", "누구 줘야 돼?"], "ev_passed": ["미안~ㅎㅎ", "휴 살았다", "잘 받아ㅎㅎ"],
            "ev_flee": ["오지 마ㅠ", "나 말고!!", "도망!!"], "ev_jail": ["헐 감옥?ㅠ", "나 신입인데ㅠ", "너무해ㅠㅠ"],
            "ev_rpass": ["살았다ㅠㅠ", "대박 통과!", "럭키ㅎㅎ"], "ev_rlost": ["망했다ㅠ", "헐..", "어떡해ㅠㅠ"]},
}
GENERIC.update(BOMB_J)
GENERIC_B.update(BOMB_B)
for _k in BOMB_J:
    INTENT_DESC.setdefault(_k, "💣 폭탄 이벤트 — {q}. 성격대로 아주 짧게 한마디 (공개된 정보만, 직업 티 내지 말 것)")



PHASE_KO = {"intro": "직업 확인", "selfintro": "자기소개", "night": "밤", "morning": "아침", "day": "낮 토론", "vote": "투표",
            "defense": "최후 변론", "judge": "찬반 투표", "verdict": "결과 발표", "end": "게임 끝"}


LEAK_PAT = re.compile(r"역할로|역할\s*:|에\s*(짧게\s*)?(반응|대답|답변)\s*[.:]|반응\.|\d+\s*[~∼-]\s*\d*\s*자|글자|출력|대사\s*:|"
                      r"의도\s*:|지시|프롬프트|PASS|\bAI\b|[→\[\]]|^\(|\)$|인 척|캐릭터")


# 상황별 길이 (글자 수 상한). 평소엔 짧게, 해명·변론 때만 길게.
LIMITS = dict(react=8, short_ask=12, why=8, nudge=16, quiet=16, agree=16, ask=18, vote=16, judge_yes=14, judge_no=14,
              accept=16, press=18, doubt=22, dead=18, open=18, chat=22, reply=24, accuse=24, accuse_reason=24,
              change_mind=26, intro_react=20, self_intro=24, ghost=22, end_react=20, night_mafia=20,
              spy_contact=24, ask_who=20, ask_vote=24, ask_about=22, ask_silent=20, ask_claim=24,
              ans_plain=12, ans_reason=30, ans_vague=16, ans_askback=18, ans_deflect=22,
              fu_dig=16, fu_dig_v=16, fu_narrow=22, fu_challenge=20, fu_challenge_v=20, fu_press=14, fu_share=18,
              fu_dig_c=18, fu_counter_c=18, fu_agree_c=20, ans_clear=20, ans_hold=18, ans_concede=16, ans_stuck=18, ans_about_yes=20, ans_about_no=20, ans_vote=24, ans_claim_yes=16, ans_claim_no=16,
              fu_bridge=20, fu_agree=18, fu_disagree=20, fu_ack=8, chime_q=16, claim_mafia=30, claim_clear=30, counter=30, defend=40, last_defense=96)
for _k in TEMPER_INTENTS:
    LIMITS[_k] = {"1": 18, "2": 26, "3": 52}.get(_k[-1], 20)
LIMITS.update(jester_bait=40, lover_guard=40, guard_claim=40, jester_doubt=50, vote_say=50, vote_say_x=26, lean_change=60, ans_case=70, demand=60, news=80, endgame=70, count_case=60, expose_pile=40, exposed_self=24, dismiss=26)
LIMITS.update(chat=32, accuse=34, accuse_reason=44, agree=24, doubt=32, change_mind=40, ans_plain=18, ans_reason=48,
              ans_vague=20, ans_deflect=28, ask_who=24, ask_vote=32, ask_about=30, ask_claim=30, fu_agree=30,
              fu_disagree=34, fu_share=26, fu_narrow=26, fu_challenge=28, ans_hold=30, ans_about_yes=30, ans_about_no=30,
              ans_vote=34, press=24, dead=26, reason_case=60, summarize=70, propose_vote=66, rebut=50, hypo=56,
              fact_check=34, accept=22)
FREE_OK = ("jester_bait", "lover_guard", "guard_claim", "jester_doubt", "lean_change", "vote_say", "ans_case", "demand", "news", "endgame", "chat", "accuse", "accuse_reason", "agree", "doubt", "change_mind", "press", "reply", "defend", "rebut",
           "reason_case", "summarize", "propose_vote", "hypo", "fact_check", "count_case", "ask", "ask_who", "ask_vote",
           "ask_about", "ask_claim", "dismiss", "expose_pile") + FOLLOW_INTENTS + ANSWER_INTENTS + (
           "ans_clear", "ans_hold", "ans_concede", "ans_stuck", "ans_about_yes", "ans_about_no", "ans_vote",
           "ans_claim_yes", "ans_claim_no")
MUST_SAY = ("reply", "defend", "rebut", "fact_check", "endgame", "news", "demand", "ans_case") + ANSWER_INTENTS
HALF_BIG = ("accuse", "accuse_reason", "doubt", "change_mind", "fu_challenge", "fu_challenge_v", "fu_press", "fu_narrow",
            "ask_claim", "reply", "endgame", "news", "demand", "ans_case") + ("reason_case", "summarize", "propose_vote", "rebut", "hypo", "fact_check", "count_case")
HAIKU_KEEP = ("react", "agree", "quiet", "nudge", "self_intro", "intro_react", "end_react", "ghost", "dead", "short_ask",
              "why", "fu_ack", "chime_q", "exposed_self", "dismiss", "expose_pile")
FACT_OK = ("news", "dead", "ghost", "hypo", "defend", "last_defense", "end_react")
LONG_INTENTS = ("defend", "last_defense", "reason_case", "summarize", "rebut", "hypo", "count_case", "endgame", "news", "ans_case")   # 길면 두 마디로 끊어 보냄
CASE_INTENTS = ("reason_case", "summarize", "propose_vote", "rebut", "hypo", "fact_check", "count_case")
ACCUSE_LIKE = ("accuse", "accuse_reason", "agree", "press", "reason_case", "propose_vote", "change_mind",
               "fu_agree", "fu_agree_c", "fu_press", "fu_challenge", "ask_about", "fu_narrow", "ans_about_yes", "ans_reason")
Y_TARGET = ("fu_agree", "fu_agree_c", "ask_about", "ans_about_yes", "ans_reason", "fu_narrow")
TEMPLATE_ONLY = ("react", "short_ask", "why", "fu_ack", "chime_q", "nudge", "end_react", "night_mafia", "spy_contact")   # Claude 없이 바로
BIG_INTENTS = ("defend", "last_defense", "counter", "claim_mafia", "claim_clear")             # 판을 바꾸는 말 → 큰 모델
LEN_HINT = {"react": "감탄이나 한두 단어", "short_ask": "몇 단어짜리 짧은 질문", "defend": "해명이니 한두 문장, 조금 길어도 됨",
            "last_defense": "최후 변론이니 두세 문장으로 절박하게", "claim_mafia": "한 문장", "claim_clear": "한 문장",
            "counter": "한 문장", "reason_case": "근거 두 개를 넣어 두 문장", "summarize": "지금까지를 정리하는 두세 문장",
            "propose_vote": "한두 문장", "rebut": "반박 근거를 넣어 두 문장", "hypo": "추리 두 문장", "fact_check": "한 문장",
            "ans_reason": "이름 + 이유 한 문장", "accuse_reason": "근거 넣어 한 문장", "chat": "한 문장 정도, 근거가 있으면 붙이기",
            "fu_disagree": "이유 붙여 한 문장", "fu_agree": "동의 + 내 근거 한 마디"}
ROLE_WORDS = "의사|경찰|기자|군인|정치인|영매|스파이|마담|마피아"
SELF_ROLE_RE = re.compile(rf"(저|나|제가|내가|난|전)\s*(는|가|은)?\s*(진짜|사실)?\s*({ROLE_WORDS})(이|예|입|임|야|라|인데|이야|이에)")
BANMAL_END = re.compile(r"(야|냐|니|해|어|지|자|라|래|네|걸|거|임|음|함|됨|듯|ㅋ|ㅎ|ㅠ|\?|!|\.|~)\s*[?!.~ㅋㅎㅠ]*\s*$")


_NAME_RE = {}
NAME_AFTER = (r"(?=$|[\s.,!?~…ㅋㅎㅠㅜ\"')\]:;/]|님|씨|아(?![가-힣])|야(?![가-힣])|이랑|이가|이는|이도|이요|은|는|이|가|을|를|의|도|만|"
              r"에게|한테|랑|과|와|요|쪽|네|도|도요|같|말|짱|형|누나|선배|으로|로)")


def name_re(name):
    """이름을 단어로 찾는 정규식 (조사·호칭은 붙어도 됨)."""
    r_ = _NAME_RE.get(name)
    if r_ is None:
        r_ = _NAME_RE[name] = re.compile(r"(?:^|(?<=[\s.,!?~…ㅋㅎㅠ\"'(\[@:/]))" + re.escape(name) + NAME_AFTER)
    return r_


def has_batchim(word):
    c = (word or " ")[-1]
    return '가' <= c <= '힣' and (ord(c) - 0xAC00) % 28 != 0


def fix_josa(text, names):
    """'한욱는' → '한욱은' 처럼 이름 뒤 조사를 받침에 맞춤 (반말 호칭용)."""
    for n in sorted(set(names), key=len, reverse=True):
        if not n or n not in text:
            continue
        b = has_batchim(n)
        last_l = b and (ord(n[-1]) - 0xAC00) % 28 == 8          # ㄹ 받침
        pairs = [("는", "은"), ("가", "이"), ("를", "을"), ("야", "아"), ("랑", "이랑"), ("와", "과"), ("로", "으로"), ("나", "이나"), ("도", "도")]
        for nb, wb in pairs:
            want = wb if b else nb
            if (nb, wb) == ("로", "으로") and last_l:
                want = "로"
            for cur in (nb, wb):
                text = re.sub(re.escape(n) + cur + r"(?![가-힣])" if cur in ("야", "아") else re.escape(n) + cur + r"(?=[\s?!.~,ㅋㅎㅠ]|$)",
                              n + want, text)
    return text


def norm(t):
    return re.sub(r"[\s.,!?~…ㅋㅎㅠㅜ'\"]+", "", t or "")


def is_banmal(text):
    """존댓말 표지(요/니다/세요) 없이 끝나는 말이면 반말로 본다."""
    t = (text or "").strip()
    if len(norm(t)) < 2 or re.search(r"(요|니다|세요|죠|십시오|까요)\s*[?!.~ㅋㅎㅠ]*\s*$", t):
        return False
    return bool(BANMAL_END.search(t)) or not re.search(r"요", t)


def hangul_ok(t):
    letters = [c for c in t if c.isalpha()]
    if not letters:
        return True
    return sum('가' <= c <= '힣' or 'ㄱ' <= c <= 'ㅣ' for c in letters) / len(letters) >= .6


def split_many(t, n=3):
    """최후 변론처럼 긴 말: 문장 단위로 최대 n 마디."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?~…])\s+|(?<=[ㅋㅠ])\s+", t) if p.strip()]
    while len(parts) > n:
        i = min(range(len(parts) - 1), key=lambda k: len(parts[k]) + len(parts[k + 1]))
        parts[i:i + 2] = [parts[i] + " " + parts[i + 1]]
    return parts or [t]


def split_two(t, at=22):
    """긴 해명은 두 마디로: 문장 끝(. ! ? ~ ㅋ ㅠ)에서 나눔."""
    if len(t) <= at:
        return [t]
    cuts = [m.end() for m in re.finditer(r"[.!?~…]+|ㅋ+|ㅠ+", t) if 6 <= m.end() <= len(t) - 5]
    if not cuts:
        sp = [m.start() for m in re.finditer(" ", t) if 8 <= m.start() <= len(t) - 6]
        if not sp:
            return [t]
        c = min(sp, key=lambda i: abs(i - len(t) / 2))
        return [t[:c].strip(), t[c:].strip()]
    c = min(cuts, key=lambda i: abs(i - len(t) / 2))
    return [t[:c].strip(), t[c:].strip()]


def leaked(line, name=""):
    """Claude 가 대사 대신 지시문·메모를 내보냈는지 (예: '현우 역할로, ○○의 "…"에 짧게 반응. 15~')."""
    if not line:
        return False
    if LEAK_PAT.search(line):
        return True
    if line.lstrip().startswith("{") or re.search(r'"(say|memo|suspect|vote)"\s*:', line):
        return True                               # JSON 조각이 그대로 나옴
    if name and re.match(rf"^{re.escape(name)}\s*(역할|으로|로서|입장)", line):
        return True
    if re.search(r"[0-9]+\s*[~∼]\s*$", line):    # 끝이 '15~' 처럼 잘린 숫자
        return True
    return False


def parse_reply(text):
    """Claude 답: JSON {say, suspect, vote, memo, judge, target} → dict. JSON 이 아니면 {'say': 원문}."""
    if text is None:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    m = re.search(r"\{.*\}", t, re.S)
    if not m and (t.startswith("{") or '"say"' in t):     # 길어서 중간에 끊긴 JSON → 필드만 살림
        d = {}
        for k in ("say", "suspect", "vote", "memo", "judge", "target"):
            fm = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)("|$)' % k, t, re.S)
            if fm and (fm.group(2) == '"' or k == "say"):
                v_ = fm.group(1).replace('\\"', '"').strip()
                if k == "say" and fm.group(2) != '"' and " / " in v_:
                    v_ = v_.rsplit(" / ", 1)[0]               # 끊긴 마지막 마디는 버림
                d[k] = v_
        return d or {"say": ""}
    if m:
        try:
            d = json.loads(m.group(0))
            if isinstance(d, dict):
                return {k: (str(v).strip() if v is not None else "") for k, v in d.items()}
        except Exception:
            pass
        # 따옴표가 깨진 JSON: "say": "..." 만이라도
        sm = re.search(r'"say"\s*:\s*"([^"]*)"', t)
        if sm:
            return {"say": sm.group(1)}
        return {"say": ""}
    return {"say": t}


def clean_line(line, name, limit=None):
    """Claude 답에서 대사 한 줄만 깔끔하게. 'PASS'(할 말 없음)면 빈 문자열."""
    line = (line or "").strip().split("\n")[0].strip()
    if line.upper().strip(" .\"'") in ("PASS", "(PASS)", "패스"):
        clean_line.why = "pass"
        return ""
    for pre in (f"{name}:", f"{name} :", f"[{name}]"):
        if line.startswith(pre):
            line = line[len(pre):].strip()
    line = line.strip('"').strip("“”").strip()
    if leaked(line, name):                        # 지시문·메모가 그대로 나온 경우 → 기본 대사로
        clean_line.why = "leak"
        return ""
    if STRONG_SWEAR_RE.search(line):              # AI 는 센 욕은 안 함 (가벼운 '아 씨', '개-' 정도만)
        clean_line.why = "swear"
        return ""
    if not hangul_ok(line):
        clean_line.why = "hangul"
        return ""
    lim = limit or MAX_LEN
    if len(line) > lim:                           # 길면 문장 끝(. ! ? ~ …)이나 띄어쓰기에서 자름
        lo = max(2, lim // 3)
        cut = max((m.end() for m in re.finditer(r"[.!?~…ㅋㅠ]+|(요|다|죠|야|지|어|네)(?=\s)", line[:lim + 1])), default=0)
        if cut < lo:
            clean_line.why = "too-long"
            return ""                             # 자르면 어색해짐 → 기본 대사
        line = line[:cut].rstrip(" ,")
    return line

clean_line.why = ""

# 단계별 시간(초)
TIMES = dict(intro=8, selfintro=90, night=30, morning=7, day=100, vote=25, defense=20, judge=12, verdict=7)
FAST = dict(intro=3, selfintro=12, night=8, morning=4, day=20, vote=10, defense=6, judge=5, verdict=4)   # 살아있는 사람이 없을 때
MAX_LEN = 32          # AI 한 마디 최대 글자 수
DIRECT = ("reply", "defend", "last_defense", "counter", "claim_mafia", "claim_clear", "self_intro")   # 먼저 내보낼 말
DIRECT = DIRECT + ("news", "ans_case", "vote_say", "vote_say_x", "lean_change", "tp_snap1", "tp_snap2", "tp_snap3", "tp_calm1", "tp_calm2", "tp_calm3", "tp_laugh1", "tp_laugh2",
                   "tp_laugh3", "tp_hurt1", "tp_hurt2", "tp_hurt3", "tp_cold2", "tp_cold3", "tp_counter1",
                   "tp_counter2", "tp_counter3", "tp_fluster1", "tp_fluster2", "tp_fluster3", "rebut", "fact_check") + FOLLOW_INTENTS + ANSWER_INTENTS + ("ans_clear", "ans_hold", "ans_concede", "ans_stuck", "ans_about_yes", "ans_about_no", "ans_vote", "ans_claim_yes", "ans_claim_no")


def assign_roles(order, roles, humans, history, rng):
    """직업 배정. 사람은 시민이 덜 나오고, 지난 판과 같은 직업이 덜 나오게 가중치를 줌.
    history: pid → 최근 직업 목록(최신이 끝)."""
    pool = list(roles)
    out = {}
    hs = [p for p in order if p in humans]
    rng.shuffle(hs)
    for pid in hs:
        last = (history.get(pid) or [])[-3:]
        def w(r):
            x = 0.55 if r == "시민" else 1.0              # 사람은 시민 덜 나오게
            if last and r == last[-1]:
                x *= 0.35                                  # 지난 판과 같은 직업은 덜
            x *= 0.8 ** sum(1 for h in last[:-1] if h == r)
            if r == "시민" and last.count("시민") >= 2:
                x *= 0.5                                   # 최근 시민만 했으면 더 줄임
            return x
        kinds = sorted(set(pool))
        ws = [w(k) * pool.count(k) for k in kinds]
        pick = rng.choices(kinds, weights=ws)[0]
        pool.remove(pick)
        out[pid] = pick
    rest = [p for p in order if p not in out]
    rng.shuffle(pool)
    out.update(zip(rest, pool))
    return out


class Player:
    def __init__(self, pid, name, ai, persona, color, ch=None):
        self.id, self.name, self.ai, self.persona, self.color, self.ch = pid, name, ai, persona, color, ch
        self.role, self.alive, self.revealed = "시민", True, False
        self.tier = None


class Game:
    """방장 PC에서 도는 한 판. tick(now) 를 주기적으로 부르면 시간에 따라 진행된다."""

    def __init__(self, members, now=0.0, rng=None, times=None, reveal_on_death=True, stylist=None, off=(),
                 banmal=True, history=None, bomb=True, test=None, diff=4):
        """members: [{"id","name","ai":bool,"persona":이름 or None}]"""
        self.rng = rng or random.Random()
        self.diff = norm_diff(diff)
        self.times = dict(TIMES, **(times or {}))
        self.reveal_on_death = reveal_on_death
        self.stylist = stylist           # fn(request_dict, callback(text)) — 다른 스레드에서 callback 가능
        self.inbox = queue.Queue()       # stylist 결과
        self.players = {}
        for i, m in enumerate(members):
            self.players[m["id"]] = Player(m["id"], m["name"], m.get("ai", False), m.get("persona"),
                                           COLORS[i % len(COLORS)], m.get("ch"))
            self.players[m["id"]].tier = m.get("tier") if m.get("tier") in TIER else None
        self.order = [m["id"] for m in members]
        self.off = tuple(off)
        self.banmal = banmal                 # AI 반말 허용 (방장이 끌 수 있음)
        self.bomb_on = bomb                  # 💣 폭탄 이벤트 (꺼지면 감옥·패널티도 없음)
        self.test = test or {}               # 테스트 플래그: bomb_force / penalty / roulette
        self.bomb = None                     # 진행 중인 폭탄
        self.bomb_n = 0                      # 이번 판 폭탄 수 (최대 2)
        self.jailed = {}                     # pid → 갇힌 날
        self.no_vote = set()                 # (pid, day)
        self.no_ability = set()              # (pid, day) — 그날 밤
        self.lost = set()                    # 능력 소멸
        self.last_pen = {}                   # pid → 지난 패널티 (감옥 연속 방지)
        self.roulette = None
        self.ev, self.ev_seq = [], 0         # 화면 연출용 이벤트 (도착·건넴·펑·룰렛·석방)
        self.pos, self.reach = {}, 70.0      # 캐릭터 위치 (방장 화면 px) · 건넬 수 있는 거리
        self.ai_moves = {}                   # AI 이동 지시: pid → (종류, 대상, 기한)
        self.pen_today = {}                  # pid → 오늘 받은 패널티 표시 (이름표용)
        self.role_list = role_plan(len(members), self.off, rng=self.rng)
        for pid, r in assign_roles(self.order, self.role_list,
                                   {m["id"] for m in members if not m.get("ai")}, history or {}, self.rng).items():
            self.players[pid].role = r
        self.chat, self.seq, self.version = [], 0, 0
        self.phase, self.day, self.start, self.deadline = "intro", 0, now, now
        self.night, self.mafia_pick, self.votes, self.ready = {}, None, {}, set()
        self.ext_used = set()
        self.knowledge = {pid: {} for pid in self.order}   # 내가 아는 남의 정보 (pid → 표시 문자열)
        self.spy_contact, self.reporter_used, self.winner = False, False, None
        self.heat = {pid: 0.0 for pid in self.order}         # 공개적으로 받은 의심
        self.accused_today = {}                              # 오늘 누가 누구를 의심했나
        self.claims = []                                     # (day, 주장자, 대상, 'mafia'|'clear')
        self.pending = []                                    # (시각, 순번, fn)
        self.used = {}                                       # AI별 최근 쓴 문장 틀
        self.intro_order, self.intro_i, self.intro_tok, self.intro_cur = [], -1, 0, None   # 자기소개 순서
        self.accused, self.judge = None, {}                  # 최후 변론 대상 / 찬반 (pid → True/False)
        self.vote_log, self.ai_chain, self.day_seq = [], 0, 0
        self.shield = {p.id for p in self.players.values() if p.role == "군인"}   # 군인 방패 (1회)
        self.seduced, self.seduced_by = None, None                              # 마담이 오늘 유혹한 사람                 # 공개된 투표 기록 / AI 끼리 연달아 주고받은 횟수
        self.outq, self.next_ai_slot, self.ai_last, self.ai_post_t = [], 0.0, {}, 0.0   # AI 말 대기열 · 다음 말 가능 시각 · AI별 마지막 말
        self.llm_busy = 0
        self.dead_talk = {}                                  # 날짜별 죽음 반응 수
        self.recent_ai = []                                  # 최근 AI 말 (pid, 원문) — 비슷한 말 막기
        self.questions = []                                  # 열린 질문 dict(a=묻는 사람, t=받는 사람, q, at, done)
        self.talk_log = []                                   # (day, 'acc'|'def', 누가, 누구) — 의심·해명 기록
        self.judge_log = []                                  # (day, 누가, 대상, 찬성?)
        self.ev_said = []                                    # (시각, 대상, 근거 종류, 누가) — 같은 근거 되풀이 방지
        self.news = []                                       # 공지 기록 (day, kind, pid)
        self.lean_pub = {}                                   # AI → (의향 대상 or None, 확신 0~1, 바꾼 시각) — 모두에게 보임
        self.lean_t = 0
        self.lean_said = {}
        self.last_human = (None, -99, None)                  # (사람, 시각, 그 사람이 민 대상) — 설득 효과 표시용
        self.news_pending = []                               # 밤·아침에 생긴 공지 → 낮 시작하면 반응
        self.big_mode = "key"                                # key | half | all  (Sonnet 쓰는 범위)
        self.free_talk = True                                # Claude 가 흐름을 읽고 직접 말 만들기 (규칙은 제안만)
        self.kb, self.lesson_writer, self._kbw = None, None, None   # 📚 지식 베이스 (방장이 판 시작 때 넣어 줌)
        self.kb_note = []                                    # 교훈 정리 끝 알림 (스레드 → tick 에서 공지)
        self.usage = dict(sonnet=[0, 0, 0], haiku=[0, 0, 0], template=0, fallback=0)   # 횟수, 입력토큰, 출력토큰
        self.pair = {}                                       # 사람 → (최근에 주고받은 AI, 시각): 이름 없이 이어 말해도 그 AI 가 받음
        self.hbuf = {}                                       # 사람이 끊어 보내는 말 모으기
        self.exp_n = {}                                      # (day, 공개된 마피아) → 오늘 한 말 수
        self.dismissed = set()
        self.fact_t = {}                                     # 확정된 사람을 몰 때 지적한 시각 (대상별)
        self.agenda = {}                                     # (day, 'sum'|'prop') → 한 사람
        self.ai_streak = 0                                   # 사람 말 없이 AI 만 연달아 한 말 수
        self.ai_log = []                                     # 판 기록 (AI 말 출처 포함)
        self.end_lines = []                                  # 게임 끝 감상 (시각, pid, 문장)
        self.last_react = -99
        self.pester = {}                                     # (day, 사람) → 재촉·질문 받은 수
        self.next_depth = {}                                 # 다음 질문이 대화 줄기의 몇 번째 꼬리인지
        self.fight_t = -99
        self.decq = queue.Queue()                            # Claude 결정·속마음 결과 (스레드 → 메인)
        self._seq_t = {}                                   # 구경꾼 반응(말림·편들기·부추김) 마지막 시각
        self.ai_fights = {}                                  # day → AI 끼리 긁은 횟수 (끝없는 싸움 방지)
        self._pseq = 0
        self.now = now
        self.brains = {pid: Brain(self, pid) for pid in self.order if self.players[pid].ai}
        for b in self.brains.values():
            base = STYLES.get(b.p.persona, DEFAULT_STYLE)["skill"]
            b.p.tier = "star" if (self.diff >= 6 and base >= 4) else ai_tier(min(3, b.style["skill"]) if base < 4 else 4, "중")
        self.sys("🎲 게임 시작! 이번 판 직업: " + roles_text(self.role_list) + f" — 총 {len(members)}명")
        self.lovers = [p.id for p in self.players.values() if p.role == "연인"]
        self.lover_used = self.priest_used = self.hr_used = False
        self.bait = {}                                        # 일부러 수상하게 군 횟수 (월급루팡 의심용)
        self.jester_win = []                                  # 퇴사 성공한 월급루팡
        self.revived = []
        # 👻 유령 콘텐츠 · 🏅 보상
        self.gpred = {}                                       # 오늘 유령 예언: 유령 → 대상 or "none"
        self.gscore = {}                                      # 유령 예언 점수
        self.frags, self.fragn, self.frag_seq, self.frag_t = {}, {}, 0, {}
        self.whisper_ok = {}                                  # 속삭임 쓸 수 있는 횟수
        self.whispers = []                                    # (day, 유령, 대상, "sus"/"safe")
        self.ai_whisper_day = 0
        self.decisive, self._dec_cand = set(), []
        self.abil = {}                                        # 능력 MVP 점수
        self.awards = []
        for p in self.players.values():
            self.sys(f"당신의 직업은 [{p.role}] 입니다. {ROLE_INFO[p.role][1]}", to=p.id)
            if p.role == "연인":
                mate = [q for q in self.lovers if q != p.id]
                if mate:
                    self.knowledge[p.id][mate[0]] = "연인"
                    self.sys(f"💕 당신의 연인: {self.name(mate[0])}님 — 서로 시민 편인 걸 알아요", to=p.id)
            team = [q for q in self.players.values() if q.role in MAFIA_KNOWN and q.id != p.id]
            if p.role in MAFIA_KNOWN and team:
                self.sys("🔪 마피아 동료: " + ", ".join(f"{q.name}({q.role})" for q in team), to=p.id)
                for q in team:
                    self.knowledge[p.id][q.id] = q.role
        self._set_phase("intro", now)

    # ------------------------------------------------ 기본 도구
    def alive_list(self):
        return [self.players[i] for i in self.order if self.players[i].alive]

    # 모두가 아는 사실
    def vote_board(self):
        """투표판: 끝난 투표만 날짜별로 — 누가 누구를 찍었는지 · 찬반 · 결과."""
        days = sorted({d for d, v, t in self.vote_log} | {d for d, v, t, y in self.judge_log})
        out = []
        for d in days:
            vs = [(self.name(v), self.name(t) if t else None) for dd, v, t in self.vote_log if dd == d]
            js = [(self.name(v), y) for dd, v, t, y in self.judge_log if dd == d]
            jt = next((t for dd, v, t, y in self.judge_log if dd == d), None)
            res = ""
            if jt:
                p = self.players[jt]
                res = ("처형" + (f" · {p.role}" if p.revealed else "")) if (not p.alive and getattr(p, "_died", 0) == d
                                                                         and getattr(p, "_cause", "") == "vote") else "생존"
            out.append(dict(day=d, votes=vs, judge=js, target=self.name(jt) if jt else "", result=res))
        return out

    def _news(self, kind, pid):
        """공지(사망·처형·특종·군인·치료) → AI 2~3명이 바로 그 내용으로 추리. 밤에 생긴 일은 낮이 시작되자마자."""
        self.news.append(dict(day=self.day, kind=kind, pid=pid, t=self.now))
        if self.phase in ("night", "morning"):
            self.news_pending.append((kind, pid))
        elif self.phase in ("verdict", "day", "vote", "judge"):
            self._news_react(kind, pid, 1.5)

    def _news_react(self, kind, pid, delay):
        bs = [b for b in self._live_brains() if b.id != pid and b.id not in self.jailed and not self.public_mafia(b.id)]
        if not bs:
            return
        bs.sort(key=lambda b: -(b.style["skill"] + self.rng.uniform(0, 2)))
        n = 3 if kind in ("killed", "executed") and len(bs) >= 3 else 2
        ph = self.phase
        for i, b in enumerate(bs[:n]):
            self.schedule(delay + i * self.rng.uniform(2.2, 3.6),
                          lambda b=b, i=i: self.phase in (ph, "day") and b.p.alive and b.react_news(kind, pid, first=i))

    def open_cands(self, me=None):
        """아직 직업이 확정 안 된 살아 있는 사람 (= 마피아 후보)."""
        return [o.id for o in self.alive_list() if not o.revealed and o.id != me]

    def _update_leans(self):
        """🗳 AI 투표 의향: 토론 내내 계산해서 공개. 바뀌면(특히 사람 말 듣고) 한마디."""
        for b in self._live_brains():
            if b.id in self.jailed:
                continue
            t, sure = b.lean()
            old = self.lean_pub.get(b.id)
            if old is None:
                self.lean_pub[b.id] = (t, sure, self.now)
                continue
            ot, osure, at = old
            if t == ot:
                self.lean_pub[b.id] = (t, sure, at)
                continue
            if t is not None and sure < .3 and ot is None:
                continue
            cand = getattr(b, "_lean_cand", None)                 # 한 번 더 확인하고 바꿈 (왔다 갔다 방지)
            if cand != t:
                b._lean_cand = t
                continue
            self.lean_pub[b.id] = (t, sure, self.now)
            if self.phase != "day" or t is None or self.public_mafia(b.id) or ot is None:
                continue
            hp, ht, hx = self.last_human
            who_ = hp if (hp and self.now - ht < 12 and hx == t) else None
            r = b.case_text(t, 1, record=False) if b.style["skill"] >= 2 else ""
            k = (self.day, b.id)
            if not (who_ or (r and sure >= .45)) or self.lean_said.get(k, 0) >= (2 if who_ else 1) or self.now - at < 12:
                continue                                          # 근거 있거나 사람 말에 설득됐을 때만, 하루 1~2번
            self.lean_said[k] = self.lean_said.get(k, 0) + 1
            ban = self.speech(b.id) == "ban"
            self.ai_line(b.id, "lean_change", x=t, y=ot, z=who_,
                         r_=r or ("그 근거면 말 되지" if ban else "그 근거면 말이 되네요"))

    def lean_view(self, pid):
        """목록에 띄울 의향 글자: '→노예' / '고민 중'."""
        lp = self.lean_pub.get(pid)
        if not lp or pid not in self.brains or not self.players[pid].alive or self.phase not in ("day", "vote"):
            return ""
        if pid in self.votes and self.phase == "vote":
            return "투표 완료"
        t, sure, _ = lp
        if t is None or sure < .3:
            return "고민 중"
        return "→" + self.name(t)

    def critical(self):
        """결정적 순간: 남은 사람이 4명 이하이거나, 오늘 틀리면 마피아가 이길 수 있음."""
        alive = len(self.alive_list())
        if alive <= 4:
            return True
        m = sum(1 for o in self.players.values() if o.role in MAFIA_TEAM) - \
            sum(1 for o in self.players.values() if not o.alive and o.revealed and o.role in MAFIA_TEAM)
        return m > 0 and (alive - 1) - m <= m + 1

    def _plan_endgame(self):
        """결정적 순간이면 살아 있는 AI 가 모두 한 번씩 '누가 마피아인지 + 근거' 를 분명히 말함."""
        if not self.critical():
            return
        alive = len(self.alive_list())
        self.sys(f"🔥 운명의 시간 — {alive}명 남았습니다. 오늘 투표가 승부를 가릅니다!")
        bs = [b for b in self._live_brains() if b.id not in self.jailed]
        self.rng.shuffle(bs)
        for i, b in enumerate(bs):
            self.schedule(4 + i * self.rng.uniform(4, 7), lambda b=b: self.phase == "day" and b.p.alive and b.endgame())

    def public_role(self, pid):
        p = self.players.get(pid)
        return p.role if (p and p.revealed) else None

    def confirmed_town(self, pid):
        """직업이 공개돼서 시민 편으로 확정된 사람 (군인 버팀·기자 특종·정치인·사망 공개)."""
        r = self.public_role(pid)
        return bool(r) and r not in MAFIA_TEAM

    def public_mafia(self, pid):
        return self.public_role(pid) in MAFIA_TEAM

    def fair(self, pid):
        """의심·투표 대상이 될 수 있는 사람: 살아 있고 시민 확정이 아님."""
        p = self.players.get(pid)
        return bool(p) and p.alive and not self.confirmed_town(pid)

    def facts_text(self):
        out = []
        for o in self.players.values():
            if o.revealed and o.role not in MAFIA_TEAM:
                out.append(f"{o.name}: {o.role} 확정(시민 편)" + (" — 의심·투표 대상 아님" if o.alive else ", 사망"))
            elif o.revealed:
                out.append(f"{o.name}: {o.role} 확정(마피아 편)" + (", 사망" if not o.alive else ""))
            elif not o.alive:
                out.append(f"{o.name}: 사망")
        return out

    def humans_alive(self):
        return [p for p in self.alive_list() if not p.ai]

    def name(self, pid):
        return self.players[pid].name if pid in self.players else "?"

    def mafia_chat_ids(self):
        ids = {p.id for p in self.players.values() if p.role in MAFIA_KNOWN}
        if self.spy_contact:
            ids |= {p.id for p in self.players.values() if p.role == "스파이"}
        return ids

    def team_of(self, pid):
        return ROLE_INFO[self.players[pid].role][0]

    def post(self, kind, text, who=None, scope="all"):
        self.__dict__.setdefault("_seq_t", {})[self.seq + 1] = self.now
        """kind: sys|say|mafia|dead. scope: all|mafia|dead|to:<pid>"""
        self.seq += 1
        self.chat.append(dict(s=self.seq, k=kind, w=who, n=self.name(who) if who else "", x=text, sc=scope))
        pr_ = getattr(self, "_pending_re", None)
        if pr_ and who == pr_[0] and kind != "sys":
            self.chat[-1]["re"] = pr_[1]
            self._pending_re = None
        if kind == "say" and scope == "all":
            self._last_say = self.now
        if len(self.chat) > 400:
            self.chat = self.chat[-300:]
        self.version += 1

    def sys(self, text, to=None):
        self.post("sys", text, scope=f"to:{to}" if to else "all")

    def schedule(self, delay, fn):
        self._pseq += 1
        self.pending.append((self.now + delay, self._pseq, fn))

    def _dur(self, phase):
        d = self.times[phase]
        if phase == "defense" and self.accused and self.players[self.accused].ai:
            d = min(d, 14)
        if not self.humans_alive():
            d = min(d, FAST[phase])
        return d

    def _set_phase(self, phase, now):
        self.phase, self.start = phase, now
        self.deadline = now + self._dur(phase)
        self.version += 1

    # ------------------------------------------------ 진행
    def tick(self, now):
        self.now = now
        while self.kb_note:
            self.sys(self.kb_note.pop(0))
        while True:
            try:
                pid, text, scope, kind, ph, day, intent, *rest = self.inbox.get_nowait()
                to = rest[0] if rest else None
            except queue.Empty:
                break
            prio = 0 if (intent in DIRECT or intent.startswith("ev_")) else 1   # 폭탄 반응은 꼭 나오게
            if (scope == "all" and self.phase in ("day", "vote") and intent not in FACT_OK
                    and self.bad_accuse(text.replace("\n", " "), pid)):
                self.ai_log.append(dict(t=round(now, 1), day=day, ph=ph, who=self.name(pid), intent=intent,
                                        src="fact-drop", x=text.replace("\n", " / ")))
                continue                                         # 그새 확정·사망한 사람을 모는 말 → 버림
            at = now
            for i, part in enumerate(text.split("\n")):            # 긴 해명은 두 마디로 나눠 보냄
                at += min(2.0, 0.4 + len(part) * 0.04) if prio == 0 else min(3.0, 0.6 + len(part) * 0.06)  # 타자 시간
                if intent == "last_defense" and i:
                    at += 3.0                                   # 변론은 한 마디씩 끊어서
                self.outq.append(dict(pid=pid, text=part, scope=scope, kind=kind, ph=ph, day=day,
                                      prio=prio, ready=at, born=now, part=i, intent=intent, to=to))
        while True:
            try:
                kind, pid, data, day = self.decq.get_nowait()
            except queue.Empty:
                break
            if kind == "absorb" and pid in self.brains:
                self.brains[pid].absorb(data, day)
            elif kind == "decide":
                self._decided(pid, *data)
        if self.phase == "end":
            for x in [e for e in self.end_lines if e[0] <= now]:
                self.end_lines.remove(x)
                self.post("say", x[2], x[1], "all")
            return
        self._bomb_tick(now)
        if self.phase in ("day", "vote") and now - self.lean_t > 1.5:
            self.lean_t = now
            self._update_leans()
        self._pump_ai(now)
        self._dead_air(now)
        self._open_questions(now)
        due = sorted([x for x in self.pending if x[0] <= now])
        self.pending = [x for x in self.pending if x[0] > now]
        for _, _, fn in due:
            if self.phase != "end":
                fn()
        if self.phase != "end" and (now >= self.deadline or self._early(now)):
            self._advance(now)

    def _open_questions(self, now):
        """답이 없는 질문: AI 가 받은 건 10초 뒤 대답 시키고, 사람이 받은 건 15초 뒤 다른 AI 가 재촉."""
        if self.phase not in ("day", "vote"):
            return
        for q in self.questions:
            if q["done"] or q["day"] != self.day:
                continue
            t = q["t"]
            if not self.players[t].alive:
                q["done"] = True
            elif t in self.brains and now - q["at"] > 10:
                q["done"] = True
                b = self.brains[t]
                b.last_called = -99
                b.on_called(q["a"], q["q"], delay=0.3)
            elif t not in self.brains and now - q["at"] > 15:
                q["done"] = True
                bs = [b for b in self._live_brains() if b.id != q["a"]]
                if bs and self.pester_ok(t):
                    self.pester[(self.day, t)] = self.pester.get((self.day, t), 0) + 1
                    self.ai_line(self.rng.choice(bs).id, "nudge", x=t)

    def _direct(self, seq0, who, text):
        """규칙 감독 (추가 Claude 호출 없음): 방금 말에 반응할 만한 AI 를 고름.
        이름 불림·지목됨·화남·의심 대상·대화 상대 → 우선, 방금 말한 사람은 뒤로."""
        if self.phase != "day" or self.outq:
            return
        if any(m["s"] > seq0 and m["k"] == "say" for m in self.chat):
            return                                        # 이미 누가 받았음
        named = self.mentions(text, who)
        acc = any(w in text for w in ACCUSE_W) and not opinion_question(text)
        if "?" in text and not named:
            chance = .9
        elif CLAIM_RE.search(text) or (named and acc):
            chance = .8
        elif named:
            chance = .6
        elif len(norm(text)) <= 4:
            chance = .15
        else:
            chance = .45
        if self.players[who].ai and self.ai_streak >= 3:
            chance *= .5
        if self.rng.random() > chance:
            return
        best, score = None, -99
        for b in self._live_brains():
            if b.id == who or self.now < b.sulk_until:
                continue
            sc = b.talk * .4 + self.rng.uniform(0, 1)
            if b.id in named:
                sc += 3
            if acc and b.id in named:
                sc += 2
            sc += b.level(who) * 1.2
            if not b.mafia_side and b.conf(who) >= 1.5:
                sc += 1.5
            if any(n == b.top() for n in named):
                sc += 1
            if any({q["a"], q["t"]} == {b.id, who} for q in self.questions[-6:] if q["day"] == self.day):
                sc += 1
            last = self.ai_last.get(b.id, -99)
            sc -= 2 if self.now - last < 8 else (.8 if self.now - last < 20 else 0)
            if sc > score:
                best, score = b, sc
        if best:
            best.respond(who, text)

    # ================================================ 💣 폭탄 이벤트
    def _event(self, kind, **kw):
        self.ev_seq += 1
        self.ev.append(dict(id=self.ev_seq, k=kind, **kw))
        del self.ev[:-12]
        self.version += 1

    def _bomb_plan(self, now):
        """낮이 시작될 때: 둘째 날부터, 5인 이상, 하루 40%, 판당 최대 2번."""
        if not self.bomb_on or self.bomb_n >= 2:
            return
        force = self.test.get("bomb_force")
        if not force and (self.day < 2 or len(self.order) < 5 or self.rng.random() >= .4):
            return
        at = self.rng.uniform(6, 14) if force else self.rng.uniform(10, 35)
        self.schedule(at, self._bomb_arrive)

    def _bomb_arrive(self):
        if self.phase != "day" or self.bomb or self.roulette:
            return
        left = self.deadline - self.now - 5
        fuse = min(self.rng.uniform(20, 45), left)
        if fuse < 12:
            return
        cands = [p.id for p in self.alive_list() if p.id not in self.jailed]
        if len(cands) < 3:
            return
        holder = self.rng.choice(cands)
        self.bomb_n += 1
        self.bomb = dict(holder=holder, giver=None, t0=self.now, end=self.now + fuse, got=self.now, n=0)
        self.version += 1
        self._event("arrive", who=holder)
        self.sys(f"💣 폭탄 도착! {self.name(holder)}님이 폭탄을 들었어요. 터지기 전에 다른 사람에게 건네세요! "
                 "(← → 로 다가가서 ↓ 로 건네기)")
        self._bomb_got(holder, None)

    def _bomb_got(self, pid, giver):
        b = self.brains.get(pid)
        if b:
            b.on_bomb_got(giver)
        if giver and giver in self.brains:
            gb = self.brains[giver]
            self.schedule(self.rng.uniform(.6, 1.4), lambda: self.ai_line(giver, "ev_passed", x=pid, wait=1.5,
                                                                            q=f"방금 {self.name(pid)}에게 폭탄을 넘김"))
            self.ai_moves.pop(giver, None)

    def bomb_view(self, now):
        b = self.bomb
        if not b:
            return None
        prog = (now - b["t0"]) / max(1, b["end"] - b["t0"])      # 남은 시간 숫자는 안 보냄 — 불꽃 속도만
        return dict(holder=b["holder"], giver=b["giver"], fz=round(min(1, max(0, prog)), 2),
                    cool=round(max(0, b["got"] + 1.5 - now), 1))

    def update_pos(self, pos, reach=None):
        """방장 화면의 캐릭터 위치(px) — 건넬 수 있는 거리 판정에 씀."""
        self.pos = dict(pos)
        if reach:
            self.reach = reach

    def dist(self, a, b):
        if a not in self.pos or b not in self.pos:
            return 9e9
        return abs(self.pos[a] - self.pos[b])

    def bomb_targets(self, pid):
        b = self.bomb
        if not b or b["holder"] != pid:
            return []
        return [p.id for p in self.alive_list() if p.id != pid and p.id not in self.jailed and p.id != b["giver"]]

    def bomb_pass(self, pid, target=None, slack=1.35):
        """건네기: 방장이 최신 위치로 거리 확인. target 이 없으면 가장 가까운 사람."""
        b = self.bomb
        if self.phase != "day" or not b or b["holder"] != pid:
            return False
        if self.now - b["got"] < 1.5:
            return False                                         # 받은 직후 1.5초는 못 넘김
        cands = self.bomb_targets(pid)
        if target is None or target not in cands:
            near = sorted(cands, key=lambda c: self.dist(pid, c))
            target = near[0] if near else None
        if target is None or self.dist(pid, target) > self.reach * slack:
            return False
        b.update(holder=target, giver=pid, got=self.now, n=b["n"] + 1)
        self.version += 1
        self._event("pass", who=target, frm=pid)
        self.sys(f"💣 {self.name(pid)} → {self.name(target)}")
        self.ai_moves.pop(pid, None)
        self._bomb_got(target, pid)
        return True

    def bomb_drop(self, pid):
        """폭탄 든 사람 접속 끊김 → 가장 가까운 사람에게 자동으로."""
        b = self.bomb
        if b and b["holder"] == pid:
            cands = [p.id for p in self.alive_list() if p.id != pid and p.id not in self.jailed]
            if cands:
                t = min(cands, key=lambda c: self.dist(pid, c))
                b.update(holder=t, giver=None, got=self.now, n=b["n"] + 1)
                self._event("pass", who=t, frm=pid)
                self.sys(f"💣 {self.name(pid)}님 연결이 끊겨 {self.name(t)}님에게 폭탄이 넘어갔어요.")
                self._bomb_got(t, None)

    def _bomb_tick(self, now):
        b = self.bomb
        if b:
            if self.phase != "day" or not self.players[b["holder"]].alive:
                self.bomb = None
                self.ai_moves.clear()
            elif now >= b["end"]:
                self._explode(b["holder"])
            else:
                h = b["holder"]
                hb = self.brains.get(h)
                if hb:
                    hb.bomb_step(now)
                for o in self._live_brains():                    # 폭탄이 다가오면 성격대로
                    if o.id != h:
                        o.bomb_near(h, now)
        r_ = self.roulette
        if r_:
            if r_["t0"] is None and now >= r_["auto"]:
                self.spin(r_["who"])
            elif r_["t0"] is not None and now >= r_["t0"] + 4.4:
                self.roulette = None
                self._apply_pen(r_["who"], r_["res"], from_roulette=True)

    def _explode(self, pid):
        self.bomb = None
        self.ai_moves.clear()
        self.version += 1
        kind = self.test.get("penalty") or self.rng.choices([k for k, _ in PENALTY_W], [w for _, w in PENALTY_W])[0]
        if kind == "jail" and self.last_pen.get(pid) == "jail":
            kind = "novote"                                      # 연속 감옥은 투표권 없음으로
        self._event("boom", who=pid, pen=kind)
        self.sys(f"💥 펑! 폭탄이 {self.name(pid)}님에게서 터졌어요!")
        if kind == "roulette":
            self.sys(f"{self.name(pid)} — 🎰 룰렛!")
            self.pen_today[pid] = PEN_SHORT["roulette"]
            res = self.test.get("roulette") or self.rng.choices([k for k, _, _ in ROULETTE], [w for _, _, w in ROULETTE])[0]
            if res == "jail" and self.last_pen.get(pid) == "jail":
                res = "novote"
            human = not self.players[pid].ai
            self.roulette = dict(who=pid, res=res, t0=None, auto=self.now + (5 if human else self.rng.uniform(1.2, 2.2)))
            self.version += 1
            b = self.brains.get(pid)
            if b:
                self.ai_line(pid, "ev_roulette", wait=1.5, q="폭탄이 터져서 룰렛을 돌려야 함")
        else:
            self._apply_pen(pid, kind)
        self._bomb_react(pid, kind)

    def spin(self, pid):
        r_ = self.roulette
        if not r_ or r_["who"] != pid or r_["t0"] is not None:
            return False
        r_["t0"] = self.now
        self.version += 1
        self._event("spin", who=pid, res=r_["res"])
        return True

    def roul_view(self, now):
        r_ = self.roulette
        if not r_:
            return None
        idx = [k for k, _, _ in ROULETTE].index(r_["res"])
        return dict(who=r_["who"], slots=[[k, lab.split(" ", 1)[-1], w, PEN_SHORT[k]] for k, lab, w in ROULETTE],
                    res=idx if r_["t0"] is not None else None,
                    el=round(now - r_["t0"], 2) if r_["t0"] is not None else None,
                    wait=round(max(0, r_["auto"] - now), 1) if r_["t0"] is None else 0)

    def _apply_pen(self, pid, kind, from_roulette=False):
        p = self.players[pid]
        if not p.alive:
            return
        self.last_pen[pid] = kind
        if from_roulette:
            self._event("rres", who=pid, res=kind)
        if kind == "pass":
            self.sys(f"{p.name} — 🆗 통과!")
            self.pen_today[pid] = PEN_SHORT["pass"]
        else:
            self.sys(f"{p.name} — {PEN_LABEL[kind]}")             # 직업과 상관없이 같은 문구
            self.pen_today[pid] = PEN_SHORT[kind]
        if kind == "jail":
            if pid in self.brains:                               # 갇히기 직전 한마디 (그 뒤론 대사 생성 안 함)
                self.post("say", self.pick_text(pid, "ev_jail", dict(x="", d="", y="", z="", t="", r="", v="")), pid, "all")
            self.jailed[pid] = self.day
            self.ready.discard(pid)
            self.votes.pop(pid, None)
            self.ai_moves.pop(pid, None)
            self._event("jail", who=pid)
        elif kind == "novote":
            self.no_vote.add((pid, self.day))
        elif kind == "noability":
            self.no_ability.add((pid, self.day))
        elif kind == "lost":
            if p.role == "마피아":
                self.no_ability.add((pid, self.day))             # 마피아는 제거 능력을 잃지 않음 (오늘 밤만 봉인)
            else:
                self.lost.add(pid)
                self.shield.discard(pid)
        self.version += 1
        if from_roulette:
            self._roulette_react(pid, kind)

    def _bomb_react(self, pid, kind):
        """당사자 반응 + 구경꾼 1~2명 (웃음·위로·놀림)."""
        if kind not in ("roulette", "jail") and pid in self.brains:
            it = {"novote": "ev_novote", "noability": "ev_noability"}[kind]
            self.schedule(self.rng.uniform(.8, 1.6), lambda: self.ai_line(pid, it, wait=1.5,
                                                                            q=f"폭탄이 터져 '{PEN_LABEL[kind]}' 패널티를 받음"))
        self._see_react(pid, f"{self.name(pid)}에게서 폭탄이 터짐 ({PEN_LABEL[kind]})")

    def _roulette_react(self, pid, kind):
        if pid in self.brains:
            it = "ev_rpass" if kind == "pass" else ("ev_rlost" if kind == "lost" else "ev_rother")
            self.schedule(self.rng.uniform(.5, 1.2), lambda: self.ai_line(pid, it, wait=1.5,
                                                                            q=f"룰렛 결과 '{PEN_LABEL[kind]}'"))
        self._see_react(pid, f"{self.name(pid)}의 룰렛 결과: {PEN_LABEL[kind]}", n=1)

    def _see_react(self, pid, what, n=None):
        bs = [b for b in self._live_brains() if b.id != pid and b.id not in self.jailed]
        self.rng.shuffle(bs)
        n = n if n is not None else self.rng.choice([1, 2])
        for i, b in enumerate(bs[:n]):
            side = b.temper.get("side", "none")
            it = {"fuel": "ev_see_laugh", "defend": "ev_see_comfort", "mediate": "ev_see_comfort"}.get(
                side, self.rng.choice(["ev_see_laugh", "ev_see_tease", "ev_see_comfort"]))
            self.schedule(2.2 + i * 1.8 + self.rng.uniform(0, 1),
                          lambda b=b, it=it: self.ai_line(b.id, it, x=pid, wait=1.5, q=what))

    def _release_jail(self):
        for pid in list(self.jailed):
            del self.jailed[pid]
            if self.players[pid].alive:
                self.sys(f"🔓 {self.name(pid)}님이 감옥에서 풀려났어요.")
                self._event("free", who=pid)
        self.pen_today = {}

    def pester_ok(self, h):
        """조용한 사람을 하루 두 번 넘게 찌르지 않기 (자리 비웠을 수도)."""
        return self.pester.get((self.day, h), 0) < 2

    def _dead_air(self, now):
        """토론 중 12초 넘게 아무 말이 없으면 AI 한 명이 먼저 말을 꺼냄."""
        if self.phase != "day" or not self.humans_alive() or self.outq:
            return
        last = max([self.start] + [getattr(self, "_last_say", 0)])
        if now - last < 12 or now - getattr(self, "_last_nudge", 0) < 6:
            return
        bs = [b for b in self.brains.values() if self.players[b.id].alive and b.id not in self.jailed
              and now >= b.sulk_until]                     # 갇히거나 삐진 사람은 정적 깨기 안 함
        bs = [b for b in bs if now - self.ai_last.get(b.id, -99) > 9] or bs
        if bs:
            self._last_nudge = now
            random.choice(bs)._day_line(False)

    def _early(self, now):
        el = now - self.start
        if self.phase == "night":
            return False                       # 밤은 항상 정해진 시간만큼 (일찍 끝나면 누가 능력자인지 티 남)
        if self.phase == "day":
            if self.bomb or self.roulette:
                return False
            hs = [p for p in self.humans_alive() if p.id not in self.jailed]
            return el >= 10 and bool(hs) and all(p.id in self.ready for p in hs)
        if self.phase == "vote":
            return el >= 4 and all(p.id in self.votes for p in self.alive_list()
                                   if p.id not in self.jailed and (p.id, self.day) not in self.no_vote)
        if self.phase == "judge":
            return el >= 3 and all(p.id in self.judge for p in self.alive_list()
                                   if p.id != self.accused and p.id not in self.jailed and (p.id, self.day) not in self.no_vote)
        return False

    def _pump_ai(self, now):
        """AI 말을 사람 대화 속도로 하나씩 내보낸다."""
        q = [o for o in self.outq if o["ph"] == self.phase and o["day"] == self.day
             and now - o["born"] < (20 if o["prio"] == 0 else 14)]
        # 같은 AI 의 잡담이 쌓이면 최신 1개만, 전체 잡담은 3개까지만
        seen, keep = {}, []
        for o in reversed(q):                                   # 두 마디짜리 말은 마디를 같이 남김 (born 이 같음)
            if o["prio"] == 1 and o["pid"] in seen and seen[o["pid"]] != o["born"]:
                continue
            seen.setdefault(o["pid"], o["born"])
            keep.append(o)
        keep.reverse()
        groups = []
        for o in keep:
            if o["prio"] == 1 and (o["pid"], o["born"]) not in groups:
                groups.append((o["pid"], o["born"]))
        if len(groups) > 3:
            drop = set(groups[:-3])
            keep = [o for o in keep if (o["pid"], o["born"]) not in drop]
        self.outq = keep
        ready = [o for o in self.outq if o["ready"] <= now]
        if not ready:
            return
        # 사람에게 하는 대답이 제일 먼저, 그다음 해명·꼬리, 감정 반응, 잡담 순
        def rank(o):
            it = o.get("intent") or ""
            to = o.get("to")
            to_h = isinstance(to, tuple) and to[0] in self.players and not self.players[to[0]].ai
            first = it in ("reply",) or it.startswith("ans_") or to_h
            if o.get("part", 0) and o["pid"] == getattr(self, "_last_ai_pid", None):
                return (-1, 0, o["born"])                       # 방금 말한 사람의 둘째 마디는 끊기지 않게 바로
            return (o["prio"], 0 if first else (2 if it.startswith("tp_") else 1), o["born"])
        o = min(ready, key=rank)
        cont = o.get("part", 0) and o["pid"] == getattr(self, "_last_ai_pid", None)
        # 대답·해명은 1.2초만 띄우면 끼어들 수 있고, 잡담은 정해진 순번(2.5~4초 간격)을 기다림
        if now < (self.ai_post_t + 1.8 if (o["prio"] == 0 or cont) else self.next_ai_slot):
            return
        self.outq.remove(o)
        sib = lambda: setattr(self, "outq", [x for x in self.outq if not (x["pid"] == o["pid"] and x["born"] == o["born"])])
        silent = now - max(getattr(self, "_last_say", 0), self.start) > 9
        if o["prio"] == 1 and o.get("part", 0) == 0 and not silent:
            if now - self.ai_last.get(o["pid"], -99) < (9 if self.free_talk and self.stylist else 10):
                return sib()                                    # 같은 AI 잡담은 9초에 한 번 (둘째 마디도 같이 버림)
            if self.too_similar(o["text"], o["pid"]):
                return sib()                                    # 방금 나온 말과 비슷하면 버림
        it = o.get("intent") or ""
        if (it == "reply" or it.startswith("ans_")) and o.get("part", 0) == 0:
            la = getattr(self, "_last_ans", None)
            if la and la[0] == o["pid"] and now - la[1] < 5:
                return sib()                                    # 같은 질문에 두 번 대답하지 않게
            self._last_ans = (o["pid"], now)
        self.ai_last[o["pid"]] = now
        self.ai_post_t = now
        self._last_ai_pid = o["pid"]
        # 분위기: 첫날은 탐색이라 느긋하게, 사망 뒤엔 조금 빠르게, 짧은 리액션 뒤엔 바로 다음 말
        mood = 1.25 if self.day <= 1 else (0.9 if any(not p.alive for p in self.players.values()) else 1.0)
        gap = (2.8 + len(o["text"]) * 0.055 + self.rng.uniform(0, 1.6)) * mood   # 읽을 틈 (흥분해도 너무 빠르지 않게)
        if self.free_talk and self.stylist:
            gap *= .92                                          # Claude 응답 대기가 있어서 순번만 살짝 당김
        if len(o["text"]) <= 6:
            gap *= .8
        self.next_ai_slot = now + gap
        o["text"] = self._hot(o)
        self._part = o.get("part", 0)
        self._ai_post(o["pid"], o["text"], o["scope"], o["kind"], o.get("to"))
        self._part = 0

    def _advance(self, now):
        ph = self.phase
        if ph == "intro":
            self._begin_selfintro(now)
        elif ph == "selfintro":
            self.sys("🗣 자기소개 끝! 이제 소개를 곱씹으며 서로 의심해 보세요.")
            self._begin_day(now)
        elif ph == "night":
            self._resolve_night()
            self._release_jail()
            self._set_phase("morning", now)
        elif ph == "morning":
            if not self._check_win():
                self._begin_day(now)
        elif ph == "day":
            self._begin_vote(now)
        elif ph == "vote":
            if self._resolve_vote():
                self._begin_defense(now)
            else:
                self._set_phase("verdict", now)
        elif ph == "defense":
            self._begin_judge(now)
        elif ph == "judge":
            self._resolve_judge()
            self._set_phase("verdict", now)
        elif ph == "verdict":
            self._ghost_settle()
            if not self._check_win():
                self._begin_night(now)

    def _can_act(self, p):
        if not p.alive or p.id in self.jailed:
            return False
        if self.phase == "night" and p.id == self.seduced:
            return False
        if self.phase == "night" and (p.id, self.day) in self.no_ability:
            return False                                   # 💣 패널티: 오늘 밤 능력 사용 불가
        if p.id in self.lost and p.role in ("스파이", "마담"):
            return False                                   # 💀 능력 소멸
        if p.role == "기자":
            return not self.reporter_used and self.day >= 2
        if p.role == "성직자":
            return not self.priest_used and self.day >= 2 and any(not q.alive for q in self.players.values())
        if p.role == "인사팀":
            return not self.hr_used and self.day >= 2 and p.id not in self.lost
        return p.role in ("마피아", "의사", "경찰", "스파이")

    def _begin_night(self, now):
        self.night, self.mafia_pick = {}, None
        if self.seduced and self.players[self.seduced].alive:
            self.sys("💋 마담에게 유혹당해 오늘 밤은 능력을 쓸 수 없어요…", to=self.seduced)
        self._set_phase("night", now)
        self.sys(f"🌙 {self.day}번째 밤이 되었습니다. 능력이 있는 사람은 대상을 고르세요.")
        for b in self._live_brains():
            b.on_night()

    def seduce(self, pid, target):
        """마담: 낮(토론·투표)에 한 명 유혹 → 그날 밤 능력 봉인. 하루 한 번."""
        p = self.players.get(pid)
        if (self.phase not in ("day", "vote") or not p or not p.alive or p.role != "마담"
                or self.seduced_by == pid or target not in self.targets(pid)):
            return False
        self.seduced, self.seduced_by = target, pid
        self.version += 1
        self.post("sys", f"💋 {p.name}님이 {self.name(target)}님을 유혹했습니다. 오늘 밤 그 사람은 능력을 못 써요.",
                  scope="mafia")
        return True

    def _begin_day(self, now):
        self.day += 1                                         # 낮이 오면 하루가 시작 (밤 N = 낮 N 다음 밤)
        self.gpred = {}
        self._ghost_day_ai(now)
        self.seduced, self.seduced_by = None, None
        self.day_seq = self.seq
        self.ready, self.accused_today = set(), {}
        for k in self.heat:
            self.heat[k] *= 0.6
        self._set_phase("day", now)
        self.sys(f"🌞 {self.day}일째 낮. 토론 시간입니다. 다 말했으면 [토론 끝] 을 누르세요.")
        for b in self._live_brains():
            if b.id not in self.jailed:
                b.on_day()
        self._plan_agenda()
        self._plan_endgame()
        pend, self.news_pending = self.news_pending, []
        for i, (k, pid) in enumerate(pend):
            self._news_react(k, pid, 1.2 + i * 6)
        if pend:
            self.dead_talk[self.day] = 2                       # 공지 반응이 '어젯밤 누가 죽었네' 역할을 대신
        t = getattr(self, "_exposed_pending", None)
        if t is not None:
            self._exposed_pending = None
            if self.players[t].alive:
                self._exposed(t)
        self._bomb_plan(now)

    def _plan_agenda(self):
        """하루 흐름: 초반 = 어젯밤·어제 투표 돌아보기(각자), 중반 = 한 명이 정리, 후반 = 한 명이 투표 제안."""
        bs = [b for b in self._live_brains() if b.id not in self.jailed]
        if len(bs) < 2:
            return
        dur = self._dur("day")
        sm = max(bs, key=lambda b: b.style["skill"] + b.talk * .2 + self.rng.uniform(0, 1.6))
        pv = max([b for b in bs if b is not sm], key=lambda b: b.style["skill"] * .6 + b.bold + self.rng.uniform(0, 1.5))
        self.agenda[(self.day, "sum")], self.agenda[(self.day, "prop")] = sm.id, pv.id
        if self.day >= 2 or self.rng.random() < .6:
            self.schedule(dur * .45 + self.rng.uniform(-3, 3), lambda: self._agenda("sum", sm, self.day))
        calc = [b for b in bs if b.p.persona == "승민"] or [b for b in bs if b.style["skill"] >= 4 and b is not sm]
        if calc and self.day >= 2:
            cb_ = calc[0]
            self.schedule(dur * .28 + self.rng.uniform(-2, 2), lambda: self.phase == "day" and cb_.p.alive
                          and cb_.id not in self.jailed and cb_.count_case())
        self.schedule(max(dur * .6, dur - 25), lambda: self._agenda("prop", pv, self.day))

    def _agenda(self, kind, b, day):
        if self.phase != "day" or self.day != day or not b.p.alive or b.id in self.jailed:
            return
        left = self.deadline - self.now
        if kind == "prop" and left > 40:                     # 시간 연장됨 → 끝나기 25초 전으로 미룸
            self.schedule(left - 25, lambda: self._agenda("prop", b, day))
            return
        (b.summarize if kind == "sum" else b.propose)()

    def _begin_vote(self, now):
        self.votes = {}
        self._set_phase("vote", now)
        self.sys("🗳 투표 시간! 처형할 사람을 고르세요. (기권 가능)")
        for b in self._live_brains():
            if b.id not in self.jailed:
                b.on_vote()

    def _begin_selfintro(self, now):
        self.intro_order = [p.id for p in self.alive_list()]
        self.rng.shuffle(self.intro_order)
        self.intro_i = -1
        self._set_phase("selfintro", now)
        self.deadline = now + min(self._dur("selfintro"), 4 + 10 * len(self.intro_order))
        self.sys("🙋 사회자: 본격적으로 시작하기 전에, 한 명씩 돌아가며 자기소개 해 볼까요? 이름 불리면 한 줄로!")
        self.schedule(2.5, self._next_intro)

    def _next_intro(self):
        """사회자가 다음 사람을 부름."""
        if self.phase != "selfintro":
            return
        self.intro_i += 1
        self.intro_tok += 1
        tok = self.intro_tok
        if self.intro_i >= len(self.intro_order):
            self.intro_cur = None
            self.deadline = min(self.deadline, self.now + 2)
            return
        pid = self.intro_order[self.intro_i]
        self.intro_cur = pid
        p = self.players[pid]
        self.sys(f"👉 {p.name}님, 자기소개 부탁해요!")
        if p.ai:
            self.schedule(self.rng.uniform(1.2, 2.2), lambda: self.phase == "selfintro" and self.ai_line(pid, "self_intro"))
            self.schedule(6.5, lambda: self.intro_tok == tok and self._after_intro(pid))
        else:
            self.schedule(12, lambda: self.intro_tok == tok and self._intro_timeout(pid))
        self.version += 1

    def _intro_timeout(self, pid):
        if self.phase == "selfintro":
            self.sys(f"🕒 {self.name(pid)}님은 수줍음이 많으시네요~ 다음 분!")
            self._next_intro()

    def _after_intro(self, pid):
        """소개가 끝나면 가끔 AI 하나가 살짝 의심 → 다음 사람."""
        if self.phase != "selfintro":
            return
        p = self.players[pid]
        react = [b for b in self._live_brains() if b.id != pid]
        if react and self.rng.random() < (0.5 if not p.ai else 0.25):
            b = self.rng.choice(react)
            self.ai_line(b.id, "intro_react", x=pid)
            self.schedule(3.5, self._next_intro)
        else:
            self.schedule(0.8, self._next_intro)

    def _begin_defense(self, now):
        self._set_phase("defense", now)
        self.sys(f"🎤 {self.name(self.accused)}님의 최후 변론! ({int(self._dur('defense'))}초) — 이 시간엔 지목된 사람만 말할 수 있어요.")
        for b in self._live_brains():
            b.on_defense()

    def _begin_judge(self, now):
        self.judge = {}
        self._set_phase("judge", now)
        self.sys(f"👍👎 {self.name(self.accused)}님을 처형할까요? 찬성 / 반대를 눌러 주세요.")
        for b in self._live_brains():
            b.on_judge()

    def _resolve_judge(self):
        yes = sum(1 for v in self.judge.values() if v)
        no = sum(1 for v in self.judge.values() if v is False)
        t = self.accused
        for i, v in self.judge.items():
            if v is not None:
                self.judge_log.append((self.day, i, t, bool(v)))
        ys = ", ".join(self.name(i) for i, v in self.judge.items() if v)
        ns = ", ".join(self.name(i) for i, v in self.judge.items() if v is False)
        self.sys(f"📊 찬반 결과: 찬성 {yes}" + (f"({ys})" if ys else "") + f" · 반대 {no}" + (f"({ns})" if ns else ""))
        if yes > no and self.players[t].role == "정치인" and t not in self.lost:
            self.players[t].revealed = True
            self.sys(f"🏛 {self.name(t)}님은 정치인이라 투표로 처형되지 않습니다!")
            for b in self.brains.values():
                b.on_public_role(t)
        elif yes > no:
            self._kill(t, "vote")
        else:
            self.sys(f"🙏 {self.name(t)}님이 살아남았습니다!")
            for b in self.brains.values():
                b.on_spared(t)
        self.accused = None

    def _live_brains(self):
        return [self.brains[p.id] for p in self.alive_list() if p.id in self.brains]

    def _kill(self, pid, why):
        p = self.players[pid]
        p.alive = False
        p._died, p._cause = self.day, why
        if self.reveal_on_death:
            p.revealed = True
        role = f" (직업: {p.role})" if self.reveal_on_death else ""
        if why == "mafia":
            self.sys(f"💀 밤사이 {p.name}님이 마피아에게 당했습니다.{role}")
        else:
            self.sys(f"🔨 {p.name}님이 투표로 처형되었습니다.{role}")
        if not p.ai:
            self.sys("당신은 죽었습니다. 이제 👻 유령이에요! 방향키로 바탕화면을 떠다니며 🌟 기억 조각 3개를 모으면 "
                     "산 사람들에게 속삭임(힌트)을 보낼 수 있고, 낮마다 🔮 오늘 처형될 사람을 예언해 점수를 모아요.", to=pid)
        for b in self.brains.values():
            b.on_death(pid, why)
        if p.revealed:
            for b in self.brains.values():
                b.on_public_role(pid)                          # 죽어서 직업 공개 → 경찰 주장 진위 확인
        if why == "vote" and p.role in MAFIA_TEAM:
            self.decisive |= set(self._dec_cand)
        if why == "mafia":
            for i, t in self.night.items():
                if t == pid and self.players[i].role == "마피아":
                    self._ab(i, 1)
        if why == "vote" and p.role == "월급루팡":
            self.jester_win.append(pid)
            self.sys(f"💼 {p.name}님 퇴사 성공! 월급루팡이 혼자 승리했습니다. (게임은 계속돼요)")
        self._news("killed" if why == "mafia" else "executed", pid)

    # ------------------------------------------------ 🗣 기본 대사도 사람처럼 (Claude 없을 때·늦을 때)
    def humanize(self, pid, text, intent="", scope="all"):
        """정해진 문장에 사람 같은 군말·말끝을 조금씩 섞어 매번 다르게."""
        p = self.players.get(pid)
        if not p or not text or scope not in ("all", "dead", "mafia") or intent.startswith(("ev_", "self_intro")) \
                or len(text) > 40 or "\n" in text:
            return text
        r = self.rng.random()
        if r > .45:
            return text
        ban = self.speech(pid) == "ban"
        q = QUIRK.get(p.persona, {})
        pre = q.get("pre", []) + (["아니 근데 ", "음 ", "근데 ", "솔직히 ", "아 ", "잠깐만 "] if ban else
                                  ["아니 근데 ", "음.. ", "근데 ", "솔직히 ", "아 ", "잠깐만요 "])
        post = q.get("post", []) + [" ㅋㅋ", "..", " ㄹㅇ" if ban else "", "~"]
        t = text
        if r < .2 and not re.match(r"^(아니|음|근데|솔직히|아 |잠깐|헐|ㅋ)", t):
            t = self.rng.choice(pre) + t
        elif r < .38 and not re.search(r"(ㅋ|ㅠ|ㅎ|\.\.|~)$", t):
            t = t.rstrip(".") + self.rng.choice([x for x in post if x] or [".."])
        elif r < .45 and len(t) > 8 and "?" in t:
            t = t.replace("?", "??", 1)
        return t

    # ------------------------------------------------ 📚 지식 베이스
    def kb_weights(self):
        if not self.kb:
            return {}
        if self._kbw is None:
            self._kbw = self.kb.ev_mult()
        return self._kbw

    def kb_lines(self):
        if not self.kb:
            return []
        if not hasattr(self, "_kbl"):
            self._kbl = self.kb.stat_lines() + self.kb.lesson_lines()
        return self._kbl

    def _kb_finish(self):
        """판 끝(직업 공개 전): 통계 쌓고, Claude 가 있으면 교훈 정리."""
        kb = self.kb
        if not kb:
            return
        summ = kb.update_from(self)
        if not self.lesson_writer:
            kb.save()
            return
        existing = [x["t"] for x in kb.d.get("lessons", [])]

        def done(r):
            if r:
                kb.add_lessons(r.get("new", []), r.get("good", []), r.get("bad", []))
                if r.get("new"):
                    self.kb_note.append("📚 이번 판에서 배운 것: " + " / ".join(r["new"][:3]))
            kb.save()
        self.lesson_writer(summ, existing, done)

    # ------------------------------------------------ 🏅 보상 · 👻 유령
    def _ab(self, pid, pts):
        if pid in self.players and pts:
            self.abil[pid] = self.abil.get(pid, 0) + pts

    def vote_acc(self, pid):
        """(마피아 팀을 찍은 표, 누군가를 찍은 표)."""
        vs = [t for d, v, t in self.vote_log if v == pid and t]
        return sum(self.players[t].role in MAFIA_TEAM for t in vs), len(vs)

    def _make_awards(self):
        aw = []
        pick = lambda ids: sorted(ids, key=lambda i: (self.players[i].ai, self.rng.random()))   # noqa: E731  사람 먼저
        acc = {i: self.vote_acc(i) for i in self.players}
        good = [i for i, (h, n) in acc.items() if n >= 2 and h >= 1 and self.players[i].role not in MAFIA_TEAM]
        if good:
            best = max(good, key=lambda i: (acc[i][0] / acc[i][1], acc[i][0], not self.players[i].ai))
            h, n = acc[best]
            aw.append(dict(id=best, icon="🎯", title="추리왕", why=f"투표 {n}번 중 {h}번 마피아 팀을 찍음"))
        if self.decisive:
            d = pick(list(self.decisive))[0]
            aw.append(dict(id=d, icon="🔨", title="결정적 한 표", why="한 표 차이로 마피아 팀을 처형"))
        if self.abil:
            m = max(self.abil, key=lambda i: (self.abil[i], not self.players[i].ai))
            if self.abil[m] >= 2:
                aw.append(dict(id=m, icon="🦸", title="능력 MVP", why=f"{self.players[m].role} 능력으로 판을 흔듦"))
        if self.gscore:
            m = max(self.gscore, key=lambda i: (self.gscore[i], not self.players[i].ai))
            if self.gscore[m] >= 2:
                aw.append(dict(id=m, icon="🔮", title="예언왕 유령", why=f"유령 예언 {self.gscore[m]}점"))
        self.awards = aw
        if aw:
            self.sys("🏅 이번 판 MVP: " + " · ".join(f"{a['icon']} {a['title']} {self.name(a['id'])}" for a in aw))

    def ghost_predict(self, pid, target):
        """🔮 유령 예언: 오늘 투표로 누가 처형될지 (없으면 "none"). 투표 마감 전까지 바꿀 수 있음."""
        p = self.players.get(pid)
        if not p or p.alive or self.phase not in ("day", "vote"):
            return False
        if target != "none" and (target not in self.players or not self.players[target].alive):
            return False
        first = pid not in self.gpred
        self.gpred[pid] = target
        self.version += 1
        if first and not p.ai:
            self.post("sys", f"🔮 {p.name}님이 오늘의 예언을 남겼어요.", scope="dead")
        return True

    def _ghost_settle(self):
        if not self.gpred:
            return
        ex = next((p.id for p in self.players.values()
                   if not p.alive and getattr(p, "_died", 0) == self.day and getattr(p, "_cause", "") == "vote"), None)
        res = []
        for g_, t in self.gpred.items():
            ok = (t == ex) if ex else (t == "none")
            pts = (2 if ex else 1) if ok else 0
            self.gscore[g_] = self.gscore.get(g_, 0) + pts
            res.append(f"{self.name(g_)} {'적중 +' + str(pts) if ok else '빗나감'}")
        self.post("sys", "🔮 예언 결과 (" + (f"처형: {self.name(ex)}" if ex else "처형 없음") + "): " + " · ".join(res),
                  scope="dead")
        self.gpred = {}

    def _ghost_day_ai(self, now):
        """죽은 AI 유령: 낮마다 예언을 남기고, 가끔 기억 조각을 모아 속삭임."""
        ghosts = [b for b in self.brains.values() if not b.p.alive]
        alive = [p.id for p in self.alive_list()]
        if not ghosts or len(alive) < 3:
            return
        for b in ghosts:
            def pred(b=b):
                if self.phase not in ("day", "vote"):
                    return
                lv = [t for t, *_ in self.lean_pub.values() if t and self.players[t].alive]
                if lv and b.rng.random() < .7:
                    t = max(set(lv), key=lv.count)
                else:
                    cs = [c for c in self.alive_list() if c.id != b.id]
                    t = max(cs, key=lambda c: b.sus.get(c.id, 0) + b.rng.uniform(0, 1)).id if cs else "none"
                self.ghost_predict(b.id, "none" if b.rng.random() < .15 else t)
            self.schedule(self.rng.uniform(15, 45), pred)
        if self.ai_whisper_day == self.day or self.rng.random() > .45:
            return
        self.ai_whisper_day = self.day
        b = self.rng.choice(ghosts)
        self.schedule(self.rng.uniform(25, 70), lambda b=b: self._ai_whisper(b))

    def _ai_whisper(self, b):
        if self.phase not in ("day", "vote") or b.p.alive:
            return
        alive = [p for p in self.alive_list()]
        if b.role in MAFIA_TEAM:                                # 죽은 마피아 편은 거짓말
            town = [p for p in alive if p.role not in MAFIA_TEAM and not self.confirmed_town(p.id)]
            mates = [p for p in alive if p.role in MAFIA_TEAM and not p.revealed]
            if mates and self.rng.random() < .35:
                return self.whisper(b.id, self.rng.choice(mates).id, "safe", force=True)
            if town:
                return self.whisper(b.id, self.rng.choice(town).id, "sus", force=True)
            return
        known = {t: r for t, r in self.knowledge[b.id].items() if t in self.players and self.players[t].alive}
        maf = [t for t, r in known.items() if r in MAFIA_TEAM or r == "마피아"]
        if maf:
            return self.whisper(b.id, maf[0], "sus", force=True)
        cs = [p for p in alive if not p.revealed]
        if cs:
            t = max(cs, key=lambda p: b.sus.get(p.id, 0) + b.rng.uniform(0, .8))
            self.whisper(b.id, t.id, "sus", force=True)

    def frag_view(self, pid, now):
        """🌟 기억 조각: 유령(사람)마다 바탕화면에 떠다니는 조각 (x, y 는 0~1)."""
        p = self.players.get(pid)
        if not p or p.alive or p.ai or self.phase in ("end", "intro", "selfintro"):
            return []
        fs = self.frags.setdefault(pid, [])
        if self.whisper_ok.get(pid, 0) == 0 and len(fs) < 3 and now - self.frag_t.get(pid, 0) > (3 if not fs else 7):
            self.frag_t[pid] = now
            self.frag_seq += 1
            fs.append(dict(id=self.frag_seq, x=round(self.rng.uniform(.08, .92), 3), y=round(self.rng.uniform(.15, .85), 3)))
        return fs

    def take_frag(self, pid, fid):
        fs = self.frags.get(pid, [])
        f = next((f for f in fs if f["id"] == fid), None)
        p = self.players.get(pid)
        if not f or not p or p.alive:
            return False
        fs.remove(f)
        self.frag_t[pid] = self.now
        n = self.fragn[pid] = self.fragn.get(pid, 0) + 1
        if n >= 3:
            self.fragn[pid] = 0
            self.whisper_ok[pid] = 1                                 # 모아 둘 수는 없음 (최대 1번)
            self.sys("🌟 기억 조각 3개를 모았어요! 👻 속삭임을 보낼 수 있어요 (낮에 산 사람들에게 힌트 한 줄)", to=pid)
        self.version += 1
        return True

    def whisper(self, pid, target, kind="sus", force=False):
        """👻 속삭임: 산 사람 모두에게 익명 힌트. 진짜인지는 아무도 모름 (죽은 마피아도 보낼 수 있음)."""
        p = self.players.get(pid)
        if (not p or p.alive or self.phase not in ("day", "vote") or target not in self.players
                or not self.players[target].alive or (not force and self.whisper_ok.get(pid, 0) < 1)
                or (not force and any(d == self.day and w == pid for d, w, *_ in self.whispers))):
            return False
        if not force:
            self.whisper_ok[pid] -= 1
        kind = "safe" if kind == "safe" else "sus"
        self.whispers.append((self.day, pid, target, kind))
        tn = self.name(target)
        line = f"「{tn}님이 수상해요… 의심해 보세요」" if kind == "sus" else f"「{tn}님은 믿어도 돼요… 시민 같아요」"
        self.sys(f"👻 어디선가 유령의 속삭임이 들립니다… {line} (죽은 마피아의 거짓말일 수도 있어요)")
        self.post("sys", f"👻 {p.name}님이 속삭임을 보냈어요: {line}", scope="dead")
        for b in self._live_brains():
            b.on_whisper(target, kind)
        self._news("whisper_" + kind, target)
        self.version += 1
        return True

    def _resolve_night(self):
        kill = self.mafia_pick if any(p.role == "마피아" for p in self.alive_list()) else None
        heals = {t for i, t in self.night.items() if self.players[i].role == "의사" and t}
        if kill and kill in heals:
            self.sys(f"💉 {self.name(kill)}님이 마피아의 공격을 받았지만 의사의 치료로 살아났습니다!")
            for i, t in self.night.items():
                if t == kill and self.players[i].role == "의사":
                    self._ab(i, 3)
            self._news("saved", kill)
            kill = None
        elif kill and kill in self.shield and kill not in self.lost:
            self.shield.discard(kill)
            kp = self.players[kill]
            kp.revealed = True
            self.sys(f"💂 {kp.name}님이 마피아의 공격을 버텨 냈습니다! {kp.name}님은 군인입니다.")
            self._ab(kill, 2)
            for b in self.brains.values():
                b.on_public_role(kill)
            self._news("soldier", kill)
            kill = None
        elif kill and kill in self.lovers and not self.lover_used and \
                any(q != kill and self.players[q].alive for q in self.lovers):
            mate = next(q for q in self.lovers if q != kill)
            self.lover_used = True
            self.players[kill].revealed = True
            self.sys(f"💕 {self.name(mate)}님이 연인 {self.name(kill)}님을 대신해 희생했습니다…")
            self._ab(mate, 2)
            for b in self.brains.values():
                b.on_public_role(kill)
            self._kill(mate, "mafia")
        elif kill:
            self._kill(kill, "mafia")
        else:
            self.sys("🌅 조용한 밤이었습니다. 아무도 죽지 않았어요.")
        for i, t in self.night.items():
            p = self.players[i]
            if not p.alive or not t:
                continue
            tp = self.players[t]
            if p.role == "경찰":
                res = "마피아" if tp.role == "마피아" else "마피아 아님"
                self.knowledge[i][t] = res
                self.sys(f"🚓 조사 결과: {tp.name}님은 [{res}] 입니다.", to=i)
                if res == "마피아":
                    self._ab(i, 2)
            elif p.role == "스파이":
                self.knowledge[i][t] = tp.role
                self.sys(f"🕶 정보 입수: {tp.name}님의 직업은 [{tp.role}] 입니다.", to=i)
                if tp.role == "마피아" and not self.spy_contact:
                    self.spy_contact = True
                    for m in self.players.values():
                        if m.role == "마피아":
                            self.knowledge[i][m.id] = "마피아"
                            self.knowledge[m.id][i] = "스파이"
                    self.post("sys", f"🤝 스파이 {p.name}님이 마피아와 접선했습니다! 이제 마피아 채팅에 함께해요.", scope="mafia")
                    self._ab(i, 2)
            elif p.role == "기자":
                self.reporter_used = True
                tp.revealed = True
                self.sys(f"📰 특종! 기자의 취재 결과 {tp.name}님의 직업은 [{tp.role}] 입니다!")
                self._ab(i, 3 if tp.role in MAFIA_TEAM else 1)
                for b in self.brains.values():
                    b.on_public_role(t)
                if tp.role in MAFIA_TEAM and tp.alive:
                    self._exposed_pending = t                  # 아침이 되면 몰이 시작
                else:
                    self._news("scoop", t)
            elif p.role == "인사팀" and tp.alive:
                self.hr_used = True
                tp.revealed = True
                self.sys(f"📢 인사발령! {tp.name}님의 직업은 [{tp.role}] 입니다. (출처 미상의 인사 공지)")
                self._ab(i, 2 if tp.role in ("경찰", "의사", "기자") else 1)
                for b in self.brains.values():
                    b.on_public_role(t)
                self._news("hr", t)
            elif p.role == "성직자" and not tp.alive:
                self.priest_used = True
                tp.alive = True
                self.revived.append(t)
                self.sys(f"⛪ 기적! 성직자의 기도로 {tp.name}님이 부활했습니다!")
                self._ab(i, 2 if tp.role not in MAFIA_TEAM else 0)
                if not tp.ai:
                    self.sys("당신은 부활했습니다! 다시 산 사람들과 대화할 수 있어요.", to=t)
                for b in self.brains.values():
                    b.on_revive(t)
                self._news("revived", t)
        for b in self._live_brains():
            b.on_morning()

    def _resolve_vote(self):
        tally = {}
        for v, t in self.votes.items():
            if t:
                tally[t] = tally.get(t, 0) + self.vote_weight(v)
        if not tally:
            for v in self.votes:
                self.vote_log.append((self.day, v, None))
            self.sys("모두 기권했습니다. 아무도 처형되지 않았어요.")
            return False
        top = max(tally.values())
        best = [t for t, c in tally.items() if c == top]
        voters = {}
        for v, t in self.votes.items():
            voters.setdefault(t, []).append(self.name(v) + ("×2" if self.vote_weight(v) == 2 and t else ""))
            self.vote_log.append((self.day, v, t))
            if t:
                self.heat[t] += .15
            for b in self._live_brains():
                b.on_vote_cast(v, t)
        summary = " / ".join(f"{self.name(t)} {c}표({', '.join(voters[t])})"
                             for t, c in sorted(tally.items(), key=lambda x: -x[1]))
        abst = voters.get(None, [])
        self.sys(f"📊 투표 결과: {summary}" + (f" / 기권: {', '.join(abst)}" if abst else ""))
        if len(best) > 1:
            self.sys("동점이라 아무도 처형되지 않았습니다.")
            return False
        self.accused = best[0]
        second = max([c for t, c in tally.items() if t != best[0]] or [0])
        self._dec_cand = [v for v, t in self.votes.items() if t == best[0]] if top - second <= 1 else []
        if top - second <= 1:                                    # 한 표 차이 → 그 사람에게 찍은 사람 모두가 결정타
            for v, t in self.votes.items():
                if t == best[0] and not self.players[v].ai:
                    self.sys("🔨 당신의 한 표가 결정했습니다!", to=v)
        return True

    def vote_weight(self, pid):
        return 2 if self.players[pid].role == "정치인" and pid not in self.lost else 1

    def _check_win(self):
        alive = self.alive_list()
        mafia = sum(p.role == "마피아" for p in alive)
        team = sum(p.role in MAFIA_TEAM for p in alive)
        if mafia == 0:
            self.winner = "시민"
        elif team >= len(alive) - team:
            self.winner = "마피아"
        if not self.winner:
            return False
        self.phase, self.deadline = "end", self.now
        self.version += 1
        try:
            self._kb_finish()
        except Exception:
            pass
        self.sys(("🎉 시민 팀 승리! 마피아를 모두 찾아냈습니다." if self.winner == "시민"
                  else "😈 마피아 팀 승리! 마피아가 마을을 장악했습니다."))
        self.sys("직업 공개: " + ", ".join(f"{p.name}={p.role}" for p in self.players.values()))
        for p in self.players.values():
            if p.role == "월급루팡":
                self.sys(f"🃏 월급루팡 {p.name}: " + ("퇴사 성공! (승리)" if p.id in self.jester_win else "퇴사 실패… (패배)"))
        for p in self.players.values():
            p.revealed = True
        try:
            self._make_awards()
        except Exception:
            self.awards = []
        maf = [p for p in self.players.values() if p.role in MAFIA_TEAM]
        talkers = list(self.brains)
        self.rng.shuffle(talkers)
        for i, pid in enumerate(talkers[:2]):
            m = self.rng.choice([p for p in maf if p.id != pid] or maf)
            text = self.pick_text(pid, "end_react", dict(x=m.name, d="", y=""))
            self.end_lines.append((self.now + 2.5 + i * 3.5, pid, text))
        return True

    # ------------------------------------------------ 플레이어 행동
    def targets(self, pid):
        p = self.players.get(pid)
        if not p or not p.alive or self.phase not in ("night", "vote", "day"):
            return []
        if pid in self.jailed:
            return []
        alive = [q.id for q in self.alive_list()]
        free = [t for t in alive if t not in self.jailed]
        if self.phase == "day":
            if p.role == "마담" and self.seduced_by != pid:
                return [t for t in alive if t != pid and self.players[t].role not in MAFIA_KNOWN]
            return []
        if self.phase == "vote" and not (p.role == "마담" and self.seduced_by != pid and self._seduce_mode(pid)):
            if (pid, self.day) in self.no_vote:
                return []
            return [t for t in free if t != pid]            # 감옥에 있는 사람은 투표 대상 아님
        if not self._can_act(p):
            return []
        if p.role == "마피아":
            return [t for t in free if self.players[t].role != "마피아"]   # 감옥 안은 안전
        if p.role == "의사":
            return alive
        if p.role == "성직자":
            return [q.id for q in self.players.values() if not q.alive]
        if p.role == "인사팀":
            return [t for t in alive if t != pid and self.players[t].role not in MAFIA_KNOWN and not self.players[t].revealed]
        return [t for t in alive if t != pid]

    def _seduce_mode(self, pid):
        return False                                   # 투표 시간엔 클릭 = 투표 (유혹은 토론 때)

    def night_action(self, pid, target):
        """target=None 이면 이번 밤 능력 안 씀."""
        p = self.players.get(pid)
        if self.phase != "night" or not p or not self._can_act(p):
            return False
        if target is not None and target not in self.targets(pid):
            return False
        if p.role in ("경찰", "스파이", "기자", "성직자", "인사팀") and pid in self.night:
            if not p.ai:
                self.sys("이미 대상을 골랐어요. (밤마다 한 번만)", to=pid)
            return False
        same = pid in self.night and self.night[pid] == target
        self.night[pid] = target
        self.version += 1
        if same:
            return True
        if target is None:
            if not p.ai:
                self.sys("이번 밤은 능력을 쓰지 않습니다.", to=pid)
            return True
        verb = {"마피아": "제거 대상", "의사": "치료 대상", "경찰": "조사 대상", "스파이": "정보 수집 대상", "기자": "취재 대상",
                "성직자": "부활 대상", "인사팀": "인사발령 대상"}[p.role]
        if p.role == "마피아":
            self.mafia_pick = target
            self.post("sys", f"🔪 {p.name}님이 {self.name(target)}님을 제거 대상으로 골랐습니다.", scope="mafia")
        elif not p.ai:
            self.sys(f"{verb}: {self.name(target)}님 (아침에 결과가 나와요)", to=pid)
        return True

    def vote(self, pid, target):
        p = self.players.get(pid)
        if self.phase != "vote" or not p or not p.alive or pid in self.jailed or (pid, self.day) in self.no_vote:
            return False
        if target is not None and target not in self.targets(pid):
            return False
        first = pid not in self.votes
        self.votes[pid] = target
        self.version += 1
        if first and pid in self.brains and self.phase == "vote" and not self.public_mafia(pid) \
                and self.rng.random() < (.5 if self.brains[pid].mafia_side else .6):
            b = self.brains[pid]
            r = (b.case_text(target, 1, record=False) if target is not None and b.style["skill"] >= 2 else "") or ""
            if target is None:
                self.schedule(.4, lambda: self.ai_line(pid, "vote_say_x"))
            else:
                self.schedule(.4, lambda: self.ai_line(pid, "vote_say", x=target,
                                                       r_=r or ("감이 그래" if self.speech(pid) == "ban" else "왠지 걸려서요")))
        return True

    def judge_vote(self, pid, yes):
        p = self.players.get(pid)
        if (self.phase != "judge" or not p or not p.alive or pid == self.accused or pid in self.jailed
                or (pid, self.day) in self.no_vote):
            return False
        self.judge[pid] = bool(yes)
        self.version += 1
        return True

    def extend(self, pid, sec):
        """낮 토론 시간 늘리기(+) / 줄이기(-). 살아있는 사람 한 명당 하루 한 번."""
        p = self.players.get(pid)
        if self.phase != "day" or not p or not p.alive or p.ai or (pid, self.day) in self.ext_used:
            return False
        self.ext_used.add((pid, self.day))
        if sec > 0:
            self.deadline += sec
            self.sys(f"🕒 {p.name}님이 토론 시간을 {sec}초 늘렸어요.")
        else:
            self.deadline = max(self.now + 10, self.deadline + sec)
            self.sys(f"» {p.name}님이 토론 시간을 {-sec}초 줄였어요.")
        self.version += 1
        return True

    def set_ready(self, pid):
        p = self.players.get(pid)
        if self.bomb:
            return False                                   # 💣 폭탄이 있는 동안은 '토론 끝' 불가
        if self.phase == "day" and p and p.alive:
            self.ready.add(pid)
            self.version += 1
            return True
        return False

    def say(self, pid, text, re_=None):
        """채팅. 밤에는 마피아(접선한 스파이 포함)만, 죽은 사람은 죽은 사람끼리.
        re_: [이름, 그 사람 말] → └ 답장 (그 사람이 AI 면 그 AI 가 받음)."""
        p = self.players.get(pid)
        text = (text or "").strip()[:200]
        if not p or not text:
            return False
        self._pending_re = None
        if isinstance(re_, (list, tuple)) and len(re_) >= 2 and str(re_[0]) in {q.name for q in self.players.values()}:
            q_ = re.sub(r"\s+", " ", str(re_[1])).strip()
            self._pending_re = (pid, [str(re_[0]), q_[:22] + ("…" if len(q_) > 22 else "")])
            t_ = next((q.id for q in self.players.values() if q.name == re_[0]), None)
            if t_ in self.brains and t_ != pid:
                self.__dict__.setdefault("_force_to", {})[pid] = (t_, self.now)
                self.pair[pid] = (t_, self.now)
        if self.phase == "end":
            self.post("say", text, pid, "all")
            return True
        if pid in self.jailed:
            if not p.ai:
                self.sys("🔒 감옥에 있어서 말할 수 없어요. (내일 아침 석방)", to=pid)
            return False
        if not p.alive:
            self.post("dead", text, pid, "dead")
            if not p.ai:
                self._ghost_reply(pid, text)
            return True
        if self.phase == "night" and p.role == "영매":
            self.post("dead", text, pid, "dead")
            return True
        if self.phase == "night":
            if pid in self.mafia_chat_ids():
                self.post("mafia", text, pid, "mafia")
                for b in self._live_brains():
                    b.hear_mafia(pid, text)
                return True
            if not p.ai:
                self.sys("밤에는 말할 수 없어요. (마피아만 몰래 대화)", to=pid)
            return False
        if self.phase == "defense" and pid != self.accused:
            if not p.ai:
                self.sys("최후 변론 중에는 지목된 사람만 말할 수 있어요.", to=pid)
            return False
        self.post("say", text, pid, "all")
        self._analyze(pid, text)
        if not p.ai and self.phase != "selfintro":
            named = [t for t in self.mentions(text, pid) if t in self.brains]
            if named:
                self.pair[pid] = (named[0], self.now)
            self._buffer_human(pid, text)                     # 끊어 보내는 말 → 다 모은 뒤에 대답
            self.next_ai_slot = max(self.next_ai_slot, self.now + 2.5)
            self.ai_chain = 0
            self.ai_streak = 0
            self.ai_log.append(dict(t=round(self.now, 1), day=self.day, ph=self.phase, who=p.name, x=text, src="human"))
            if is_banmal(text):
                for t in self.mentions(text, pid):
                    if t in self.brains:
                        self.brains[t].loose = True
            return True
        self._track_q(pid, text)
        self._provoke(pid, text)
        seq0 = self.seq
        self.schedule(2.2, lambda: self._direct(seq0, pid, text))
        if not p.ai:
            self.next_ai_slot = max(self.next_ai_slot, self.now + 2.5)   # 사람 말 뒤엔 잠깐 숨 고르기
            self.ai_chain = 0
            self.ai_streak = 0
            self.ai_log.append(dict(t=round(self.now, 1), day=self.day, ph=self.phase, who=p.name, x=text, src="human"))
            if is_banmal(text):                                        # 반말로 부르면 mix 캐릭터는 말 놓음
                for t in self.mentions(text, pid):
                    if t in self.brains:
                        self.brains[t].loose = True
            if self.phase == "selfintro":
                if pid == self.intro_cur:
                    self.intro_tok += 1
                    tok = self.intro_tok
                    self.schedule(2.0, lambda: self.intro_tok == tok and self._after_intro(pid))
                return
            if not self.mentions(text, pid) and getattr(self, "_just_answered", None) == (pid, self.seq):
                return                                    # AI 질문에 대한 답 → 물어본 AI 가 이어받음
            self._call_ai(pid, text)
        return True

    def _buffer_human(self, pid, text):
        """'아니 근데 아까 말한 근거는' / '지금이랑 아예 달라' 처럼 끊어 보내면 이어 붙여서 한 말로 처리.
        말이 덜 끝난 듯하면(…는, …근데, 쉼표) 조금 더 기다림."""
        b = self.hbuf.get(pid)
        if b and self.now - b["t"] < 7:
            b["parts"].append(text)
        else:
            b = self.hbuf[pid] = dict(parts=[text], tok=0)
        b["t"] = self.now
        b["tok"] += 1
        tok = b["tok"]
        wait = 3.4 if (UNFINISHED_RE.search(text) and "?" not in text) else (2.2 if len(norm(text)) <= 5 else 1.5)
        self.schedule(wait, lambda: self._flush_human(pid, tok))

    def _flush_human(self, pid, tok):
        b = self.hbuf.get(pid)
        if not b or b["tok"] != tok:
            return                                            # 그새 또 이어 말함 → 마지막 것 기준으로
        del self.hbuf[pid]
        text = " ".join(b["parts"])
        if self.phase == "night" or not self.players[pid].alive:
            return
        self._track_q(pid, text)
        self._provoke(pid, text)
        seq0 = self.seq
        self.schedule(.7, lambda: self._direct(seq0, pid, text))
        if not self.mentions(text, pid) and getattr(self, "_just_answered", None) == (pid, self.seq):
            return                                            # AI 질문에 대한 답 → 물어본 AI 가 이어받음
        self._call_ai(pid, text)

    def _track_q(self, pid, text, to=None):
        meta = to if isinstance(to, tuple) else (to, None, None, None)
        to = meta[0]
        """질문 기록: 이름을 넣어 물으면 그 사람에게 열린 질문. 받은 사람이 말하면 그게 답 →
        물은 사람(AI)이 자기 대화 방식대로 다음 수(캐묻기·좁히기·따지기·끌어들이기·넘어가기…)를 둠."""
        for q in self.questions:
            if not q["done"] and q["t"] == pid:
                q["done"] = True
                if self.now - q["at"] < 30 and q["day"] == self.day and self.phase in ("day", "vote"):
                    q["ans"] = text[:120]
                    if q["a"] in self.brains:
                        self._just_answered = (pid, self.seq)
                    self._answered(q, pid, text)
        if "?" in text and self.phase in ("day", "vote"):
            for t in ([to] if to and self.players[to].alive else self.mentions(text, pid)[:1]):
                depth = self.next_depth.pop(pid, 0)
                self.questions.append(dict(a=pid, t=t, q=text[:120], at=self.now, day=self.day, done=False,
                                           depth=depth, chimed=False, intent=meta[1], y=meta[2], z=meta[3]))
        del self.questions[:-24]

    def _answered(self, q, pid, text):
        a = self.brains.get(q["a"])
        if a and a.p.alive and q["a"] != pid:
            a.on_answered(pid, text, q)
        # 옆에서 듣던 사람이 끼어들기 (대화 한 줄기에 한 번, 얕을 때만)
        if not q["chimed"] and q["depth"] <= 1:
            bs = [b for b in self._live_brains() if b.id not in (q["a"], pid)]
            if bs:                                        # 한 명만 골라서, 그 사람 성향만큼 끼어듦
                b = self.rng.choice(bs)
                if self.rng.random() < b.style["chime"] * .7:
                    q["chimed"] = True
                    b.on_chime(pid, text, q)

    def thread_text(self, pid, x):
        """지금 이어지는 대화 줄기 (나 ↔ x 의 최근 문답)."""
        out = []
        for q in self.questions[-8:]:
            if q["day"] == self.day and x and {q["a"], q["t"]} & {pid, x}:
                out.append(f"{self.name(q['a'])}: {q['q']}")
                if q.get("ans"):
                    out.append(f"{self.name(q['t'])}: {q['ans']}")
        return out[-6:]

    def _provoke(self, pid, text):
        """욕·비아냥·깐족 → 들은 AI 가 성격대로 반응, 구경꾼도 한 명쯤 끼어듦."""
        if self.phase not in ("day", "vote", "judge", "defense"):
            return
        sev, kind = provocation(text)
        if not sev:
            return
        p = self.players[pid]
        if p.ai:
            n = self.ai_fights.get(self.day, 0)
            if n >= 8:
                return
            self.ai_fights[self.day] = n + 1
            sev *= .7                                         # AI 끼리는 살짝 약하게
        targets = [t for t in self.mentions(text, pid) if t in self.brains and self.players[t].alive]
        if not targets:                                       # 이름 없이 '찔리냐 ㅋㅋ' → 방금 나랑 말한 AI
            for m in reversed(self.chat[-8:]):
                if m["k"] == "say" and m["w"] and m["w"] != pid and m["w"] in self.brains \
                        and self.players[m["w"]].alive and self.now - self._seq_t.get(m["s"], -99) < 12:
                    targets = [m["w"]]
                    break
        for t in targets[:2]:
            self.brains[t].on_provoked(pid, text, sev, kind)
        victim = targets[0] if targets else None
        if victim and sev >= .9 and self.now - self.fight_t > 15:
            bs = [b for b in self._live_brains() if b.id not in (pid, victim) and b.temper["side"] != "none"]
            if bs and self.rng.random() < .55:
                self.fight_t = self.now
                b = self.rng.choice(bs)
                self.schedule(self.rng.uniform(3, 5.5), lambda: self.phase in ("day", "vote") and b.p.alive
                              and self.ai_line(b.id, "tp_" + b.temper["side"], x=pid, v=victim, q=text))

    def _ghost_reply(self, pid, text):
        """죽은 사람이 유령 채팅에 말하면, 죽은 AI 가 대답 (영매는 듣기만)."""
        ghosts = [i for i, b in self.brains.items() if not self.players[i].alive]
        if not ghosts or self.now - getattr(self, "_ghost_t", -99) < 4:
            return
        named = [t for t in self.mentions(text, pid) if t in ghosts]
        self._ghost_t = self.now
        for i, t in enumerate((named or [self.rng.choice(ghosts)])[:1 + (len(ghosts) > 1 and self.rng.random() < .3)]):
            self.schedule(self.rng.uniform(1.5, 3) + i * 3,
                          lambda t=t: self.ai_line(t, "ghost", x=pid, q=text, scope="dead"))

    def _call_ai(self, pid, text):
        """사람이 AI 이름을 부르거나 질문하면 그 AI 가 바로 대답."""
        if self.phase not in ("day", "vote", "judge", "morning", "verdict", "intro"):
            return
        named = self.mentions(text, pid)
        who = [t for t in named if t in self.brains and self.players[t].alive]
        if not who and any(not self.players[t].ai for t in named):
            return                                        # 사람이 사람에게 한 말 → AI 는 끼어들지 않음
        ft = getattr(self, "_force_to", {}).pop(pid, None)
        if not who and not named and ft and self.now - ft[1] < 25 and ft[0] in self.brains \
                and self.players[ft[0]].alive and ft[0] not in self.jailed:
            who = [ft[0]]                                 # └ 답장으로 고른 AI
        if not who and not named and not re.search(r"다들|여러분|모두|얘들아|너네", text):
            t, sc = self._implicit_to(pid)               # 이름 안 불러도 흐름상 누구한테 한 말인지
            ask = "?" in text or CHALLENGE_RE.search(text) or len(text) <= 14
            if t and (ask or sc >= 4 or self.rng.random() < .6):
                who = [t]
                self.pair[pid] = (t, self.now)
        if not who and ("?" in text or "다들" in text or "누구" in text or "AI" in text.upper()):
            cands = [b.id for b in self._live_brains()]
            if cands:
                who = [self.rng.choice(cands)]
        for i, t in enumerate(who[:2]):
            self.brains[t].on_called(pid, text, delay=self.rng.uniform(0.8, 1.6) + i * 3)

    def _implicit_to(self, pid):
        """이름 없는 말의 받는 사람 추정 → (AI id, 점수). 나를 부른/지목한 AI > 방금 주고받던 AI > 바로 전에 말한 AI."""
        sc = {}
        pr = self.pair.get(pid)
        if pr and self.now - pr[1] < 40:
            sc[pr[0]] = sc.get(pr[0], 0) + 3
        last = True
        me_re = name_re(self.players[pid].name)
        for m in reversed(self.chat[-14:]):
            w = m.get("w")
            if m["k"] != "say" or m.get("sc") != "all" or w == pid:
                continue
            age = self.now - self._seq_t.get(m["s"], -99)
            if age > 35:
                break
            if w not in self.brains:
                if not self.players.get(w) or not self.players[w].ai:
                    last = False                         # 사이에 다른 사람이 말했으면 '바로 전' 가산 없음
                continue
            add = 0
            if me_re.search(m["x"]):
                add += 3                                 # 나를 부르거나 지목한 말
            if last:
                add += 2 if age < 12 else 1
                last = False
            elif age < 12:
                add += .5
            sc[w] = sc.get(w, 0) + add
        sc = {t: v for t, v in sc.items() if t in self.brains and self.players[t].alive and t not in self.jailed}
        if not sc:
            return None, 0
        t = max(sc, key=sc.get)
        return (t, sc[t]) if sc[t] >= 2 else (None, 0)

    # ------------------------------------------------ 채팅 해석 (AI 들이 듣는 내용)
    def mentions(self, text, speaker):
        """문장에 나온 순서대로 (먼저 부른 사람이 앞). 이름은 단어 단위로만: '찬'이 '찬성' 안에서 잡히지 않게."""
        out = []
        for p in self.players.values():
            if p.id == speaker or not p.name:
                continue
            m = name_re(p.name).search(text)
            if m:
                out.append((m.start(), p.id))
        return [pid for _, pid in sorted(out)]

    def want_big(self, pid, intent):
        """Sonnet 으로 보낼 말인지. key=중요한 5개만 / half=의심·근거·사람에게 한 대답·투표 판단 / all=전부."""
        m = self.big_mode
        if m == "all":
            return True
        if intent in BIG_INTENTS:
            return True
        if m != "half" or intent in HAIKU_KEEP or intent.startswith("ev_"):
            return False
        if intent in HALF_BIG or intent in ("vote_decide", "judge_decide"):
            return True
        if intent.startswith("ans_"):                       # 사람이 물어본 질문에 대한 대답이면 Sonnet
            q = next((q for q in reversed(self.questions) if q.get("t") == pid), None)
            return bool(q and q.get("a") in self.players and not self.players[q["a"]].ai)
        sk = STYLES.get(self.players[pid].persona, DEFAULT_STYLE)["skill"]
        return sk >= 4 and intent in SPLIT_OK                # 머리 좋은 AI 의 근거형 잡담

    def use_log(self, req, src):
        """이번 판 사용량 집계 (판 끝 요약용)."""
        m = req.get("_m") if req else None
        if src in ("claude",) or (m and src not in ("timeout/error", "busy", "cool")):
            k = "sonnet" if m and "sonnet" in m else "haiku"
            u = self.usage[k]
            u[0] += 1
            u[1] += req.get("_in", 0)
            u[2] += req.get("_out", 0)
        if src != "claude":
            self.usage["template" if src in ("template",) else "fallback"] += 1

    def usage_line(self):
        u = self.usage
        cost = (u["sonnet"][1] * 2 + u["sonnet"][2] * 10 + u["haiku"][1] * .1 + u["haiku"][2] * .5) / 1e6
        llm = sum(1 for e in self.ai_log if e.get("big") is not None)
        fb = sum(1 for e in self.ai_log if e.get("big") is not None and e.get("src") != "claude")
        pct = fb * 100 / llm if llm else 0
        warn = f"  🚨 Claude 요청 중 기본 대사로 빠진 비율 {pct:.0f}%" if pct > 15 else ""
        return (f"📊 이번 판 AI: Sonnet {u['sonnet'][0]}회 / Haiku {u['haiku'][0]}회 / 기본 대사 {u['template'] + u['fallback']}회"
                f" (Claude 실패·늦음·걸러짐 {fb}회), 예상 비용 ${cost:.3f}" + warn)

    def split_p(self, pid):
        """끊어 말하는 버릇: 말 많은·급한 성격일수록 자주."""
        b = self.brains.get(pid)
        return .15 + (.1 * b.talk if b else 0) if b else 0

    def _exposed(self, t):
        """공지로 마피아 편이 드러남 → AI 2~3명이 바로 '오늘은 ○○로' (동료 마피아도 티 안 내려고 가끔 동참)."""
        bs = [b for b in self._live_brains() if b.id != t and b.id not in self.jailed]
        town = [b for b in bs if not b.mafia_side]
        mates = [b for b in bs if b.mafia_side]
        self.rng.shuffle(town)
        who = town[:2] + ([self.rng.choice(mates)] if mates and self.rng.random() < .4 else [])
        role = self.players[t].role
        for i, b in enumerate(who):
            self.schedule(2.5 + i * self.rng.uniform(2.5, 4.5), lambda b=b: self.phase in ("morning", "day", "vote")
                          and b.p.alive and self.players[t].alive and self.ai_line(b.id, "expose_pile", x=t, r_=role))
        for b in self._live_brains():
            if not b.mafia_side:
                b.sus[t] = b.sus.get(t, 0) + 9

    def fact_ok(self, t):
        return self.now - self.fact_t.get(t, -99) > 20

    def bad_accuse(self, text, speaker):
        """의심하는 말인데 거론된 사람이 전부 '확정 시민 / 죽은 사람' 이면 True."""
        who = self.mentions(text, speaker)
        if not who or opinion_question(text):
            return False
        bare = text
        for w in who:
            bare = bare.replace(self.name(w), " ")             # 이름 자체에 '의심' 같은 글자가 있을 수 있음
        acc = any(w in bare for w in ACCUSE_W)
        dfn = any(w in bare for w in DEFEND_W) or "확정" in bare or "공개" in bare
        if not acc or dfn:
            return False
        bad = [w for w in who if not self.fair(w) and not (not self.players[w].alive and self.public_mafia(w))]
        return bool(bad) and len(bad) == len(who)

    def _fact_check(self, pid, t):
        """누가 확정 시민을 몰아감 → 다른 AI 하나가 '그 사람 ○○ 확정인데?' + 몰아간 사람이 좀 수상."""
        if not self.fact_ok(t) or self.phase not in ("day", "vote"):
            return
        self.fact_t[t] = self.now
        cands = [b for b in self._live_brains() if b.id not in (pid, t) and b.id not in self.jailed]
        if not cands:
            return
        cands.sort(key=lambda b: -(b.style["skill"] + self.rng.uniform(0, 1.5) - (1 if b.mafia_side else 0)))
        b = cands[0]
        self.schedule(self.rng.uniform(1.2, 2.6), lambda: self.phase in ("day", "vote") and b.p.alive
                      and self.ai_line(b.id, "fact_check", x=pid, y=t, r_=self.players[t].role))
        for o in self._live_brains():
            if not o.mafia_side and o.id != pid:
                o.sus[pid] = o.sus.get(pid, 0) + .5

    def _analyze(self, pid, text):
        if self.phase == "selfintro":
            return
        who = self.mentions(text, pid)
        claim = bool(CLAIM_RE.search(text))
        acc = any(w in text for w in ACCUSE_W)
        if opinion_question(text):
            acc = False                                   # '누구 의심해?' 는 질문이지 의심이 아님
        if "?" in text and re.search(r"(투표\s*했|투표했|찍었어\?|찍었냐|찍었어요\?|투표 안|기권했)", text) and "왜" not in text:
            acc = False                                   # '민재 투표했어?' 는 확인 질문
        if acc and re.search(r"왜\s*\S*\s*찍|표\s*준\s*이유", text):
            who = who[:1]                                 # '○○ 어제 왜 △△ 찍었어?' → 의심받는 건 ○○ 뿐
        dfn = any(w in text for w in DEFEND_W)
        if claim and who:
            kind = "clear" if ("아니" in text or "시민" in text) else ("mafia" if "마피아" in text else None)
            if kind:
                self.claims.append((self.day, pid, who[0], kind))
                for b in self._live_brains():
                    b.on_claim(pid, who[0], kind)
                return
        if claim:
            for b in self._live_brains():
                b.on_claim(pid, None, None)
        accused_me = any(pid in ts for a, ts in self.accused_today.items() if a != pid)
        if accused_me and dfn and not (who and acc):          # 의심받던 사람의 해명
            self.talk_log.append((self.day, "def", pid, None, text[:60]))
            for b in self._live_brains():
                b.on_self_defense(pid, text)
        if who and acc and not dfn and self.phase in ("day", "vote") and self.bad_accuse(text, pid):
            ct = [w for w in who if self.confirmed_town(w) and self.players[w].alive]
            if ct and not getattr(self, "_part", 0):           # 이어지는 둘째 마디(근거 문장)는 지적 안 함
                self._fact_check(pid, ct[0])
            return
        who = [w for w in who if self.fair(w)] if acc else who
        if not self.players[pid].ai and re.search(r"나\s*마피아|저\s*마피아|날\s*찍|저\s*찍어|처형해\s*줘|처형해\s*주세요|저\s*수상하죠|나\s*수상하지", text):
            self.bait[pid] = self.bait.get(pid, 0) + 1          # 일부러 의심받으려는 말
        if acc and who and "월급루팡" in self.role_list and self.bait.get(who[0], 0) >= 2 and self.phase == "day" \
                and (self.day, "jd") not in self.agenda:
            bs = [b for b in self._live_brains() if b.style["skill"] >= 3 and not b.mafia_side and b.id != who[0]]
            if bs and self.rng.random() < .5:
                self.agenda[(self.day, "jd")] = 1
                bb = self.rng.choice(bs)
                self.schedule(self.rng.uniform(2, 4), lambda: bb.p.alive and self.ai_line(bb.id, "jester_doubt", x=who[0]))
        if acc and who and not self.players[pid].ai and self.phase in ("day", "vote"):
            self.last_human = (pid, self.now, who[0])
            ev = bool(re.search(r"투표|찍|기록|경찰|처형|죽|확정|근거|조사|특종|의심하던|기권|찬성|반대", text))
            pr = self.pair.get(pid)
            for b in self._live_brains():
                if b.mafia_side or b.id == who[0]:
                    continue
                k = (.15 + (.85 if ev else 0)) * (1.2 - b.style.get("stubborn", .5)) * (1.4 if pr and pr[0] == b.id else 1)
                if ev and b.evidence(who[0], 1):
                    k *= 1.5                                     # 내가 아는 기록과도 맞으면 더 끄덕
                b.sus[who[0]] = b.sus.get(who[0], 0) + k
        if acc and who and self.public_mafia(pid) and self.players[pid].alive:
            if (self.day, pid) not in self.dismissed and self.phase in ("day", "vote"):
                self.dismissed.add((self.day, pid))
                bs = [b for b in self._live_brains() if b.id != pid and not b.mafia_side and b.id not in self.jailed]
                if bs:
                    b = self.rng.choice(bs)
                    self.schedule(self.rng.uniform(1.5, 3), lambda: b.p.alive and self.ai_line(b.id, "dismiss", x=pid))
            return                                            # 들킨 마피아 말은 아무도 안 믿음
        if who and acc and not (dfn and not "마피아" in text):
            for t in who:
                self.heat[t] += 1.0
                self.accused_today.setdefault(pid, set()).add(t)
                self.talk_log.append((self.day, "acc", pid, t, text[:60]))
                n = sum(1 for d_, k_, a_, t_, _ in self.talk_log if d_ == self.day and k_ == "acc" and a_ == pid and t_ == t)
                if n >= 2 and t in self.brains and self.players[t].alive:
                    self.brains[t].on_provoked(pid, text, .45 * (n - 1), "push")   # 자꾸 나만 몰아감
            for b in self._live_brains():
                b.on_accuse(pid, who)
        elif who and dfn:
            for b in self._live_brains():
                b.on_defend(pid, who)

    # ------------------------------------------------ AI 발언
    # 말투·비슷한 말
    def speech(self, pid):
        """'ban' 반말 / 'jon' 존댓말."""
        b = self.brains.get(pid)
        sp = PERSONAS.get(self.players[pid].persona, {}).get("speech", "jon")
        if not self.banmal:
            return "jon"
        if sp == "mix":
            return "ban" if (b and b.loose) else "jon"
        return sp

    def templates(self, pid, intent):
        out = self._templates(pid, intent)
        strong = self.voted_yday(pid) and (intent not in ("last_defense", "defend") or any(
            dd == self.day - 1 and v == pid and t and self.players[t].revealed and self.players[t].role in MAFIA_TEAM
            for dd, v, t in self.vote_log))                    # 변론에서 '어제 투표 보세요'는 내가 마피아를 찍었을 때만
        if not strong:                           # 어제 투표가 없었는데 '어제 투표 보세요' 같은 말은 빼기
            ok = [t for t in out if not re.search(r"어제\s*(투표|누구|왜|.{0,6}찍)|투표\s*기록|투표판", t)]
            if ok:
                return ok
        return out

    def voted_yday(self, pid=None):
        """어제(직전 낮) 투표가 실제로 있었는지 — pid 를 주면 그 사람이 누군가를 찍었는지까지."""
        d = self.day - 1                                       # 낮 N 의 '어제' = N-1 일 투표
        if d < 1:
            return False
        vs = [(v, t) for dd, v, t in self.vote_log if dd == d]
        if not vs:
            return False
        return pid is None or any(v == pid and t for v, t in vs)

    def _templates(self, pid, intent):
        pers = PERSONAS.get(self.players[pid].persona, {})
        sp, own = self.speech(pid), pers.get("speech", "jon")
        if sp == "ban":
            mine = pers.get("t" if own == "ban" else "tb", {})
            gen = GENERIC_B
        else:
            mine = pers.get("tj" if own == "ban" else "t", {})
            gen = GENERIC
        if intent.startswith("ev_"):
            bp = BOMB_P.get(self.players[pid].persona, {}).get(intent)
            native = "ban" if own == "ban" else "jon"
            if bp and (sp == native or own == "mix"):
                return bp + [t for t in gen.get(intent, []) if t not in bp][:2]
            return gen.get(intent) or gen["quiet"]
        if SWEAR_LV.get(self.players[pid].persona) and intent in LIGHT_B and \
                self.rng.random() < (.32 if SWEAR_LV[self.players[pid].persona] >= 2 else .15):
            light = (LIGHT_B if sp == "ban" else LIGHT_J).get(intent)
            if light:
                return light
        own_l, gen_l = mine.get(intent) or [], gen.get(intent) or []
        if own_l and intent in ("defend", "accuse", "ask", "quiet", "agree", "react", "dead", "vote"):
            return own_l + [t for t in gen_l if t not in own_l]   # 캐릭터 대사 + 공통 대사 (반복 줄이기)
        return own_l or gen_l or gen["quiet"]

    def too_similar(self, text, pid=None):
        """최근 AI 말과 같은 말 / 거의 같은 말 / 같은 말끝 연속 / 같은 시작 단어면 True."""
        import difflib
        n = norm(text)
        if not n:
            return False
        rec = self.recent_ai[-10:]
        for _, t in rec:
            m = norm(t)
            if m == n or (len(n) >= 6 and difflib.SequenceMatcher(None, m, n).ratio() > .75):
                return True
        if len(n) >= 5:
            ends = [norm(t)[-2:] for _, t in rec[-2:] if len(norm(t)) >= 5]
            if len(ends) == 2 and all(e == n[-2:] for e in ends):
                return True                     # 세 마디 연속 같은 말끝
        if rec:
            w0 = (text.split() or [""])[0]
            p0 = (rec[-1][1].split() or [""])[0]
            if len(w0) >= 2 and w0 == p0:
                return True                     # 앞 사람과 같은 단어로 시작
        return False

    def pick_text(self, pid, intent, fmt):
        """템플릿 고르기: 내가 최근 쓴 것·이번 판에 나온 것·방금 나온 말과 비슷한 것은 피함."""
        pool = list(self.templates(pid, intent))
        used = self.used.setdefault(pid, [])
        seen = self.used.setdefault("*", [])
        self.rng.shuffle(pool)
        pool.sort(key=lambda t: (t in used, seen.count(t)))
        best = None
        for tmpl in pool:
            if any(not fmt.get(k) for k in re.findall(r"\{(\w)\}", tmpl)):
                continue                                  # 빈 이름이 들어가는 문장은 건너뜀 ('님 어때요?')
            try:
                text = fix_josa(tmpl.format(**fmt), [v for v in fmt.values() if v])
            except (KeyError, IndexError):
                continue
            if best is None:
                best = (tmpl, text)
            if not self.too_similar(text, pid):
                best = (tmpl, text)
                break
        if best is None:
            qs = [t for t in self.templates(pid, "quiet") if "{" not in t] or ["음"]
            t = self.rng.choice(qs)
            best = (t, t)
        used.append(best[0])
        del used[:-6]
        seen.append(best[0])
        return best[1]

    def ai_line(self, pid, intent, x=None, d=None, scope="all", q="", fb=None, y=None, z=None, r_="", v=None, wait=None):
        p = self.players[pid]
        if (q and x in self.players and not self.players[x].ai and scope == "all"
                and (intent in DIRECT or intent.startswith(("ans_", "fu_", "tp_")) or intent in ("reply", "provoked"))):
            self.__dict__.setdefault("_reply_ctx", {})[pid] = (x, q, self.now)   # └ 누구 말에 대한 대답인지 표시
        if pid in self.jailed and self.phase != "end":
            return                                         # 갇힌 AI 는 말 자체를 안 만듦 (Claude 호출도 X)
        if self.phase != "end" and scope == "all":
            chk = fb if (intent == "chat" and fb) else intent
            tg = y if chk in Y_TARGET else x
            if chk in ACCUSE_LIKE and tg is not None and not self.fair(tg):
                if chk in Y_TARGET and x and self.confirmed_town(tg) and self.fact_ok(tg):
                    intent, fb, y, r_ = "fact_check", None, tg, self.players[tg].role
                elif chk.startswith("ans_"):
                    intent, fb, y = "ans_vague", None, None     # 대답은 하되 그 사람 얘기는 뺌
                else:
                    return                                     # 확정·사망자 몰이는 아예 안 함
        b_ = self.brains.get(pid)
        if scope == "all" and b_ and self.phase in ("day", "vote") and self.critical() and not b_.mafia_side:
            top = b_.top()
            strong = top is not None and self.fair(top) and b_.ev_weight(top) >= 2.5
            tg_ = y if y is not None else x
            if strong and intent in ("rebut", "fu_disagree", "fu_challenge", "fu_challenge_v", "doubt") and tg_ == top:
                return                                          # 근거 확실한 용의자는 감싸지 않음
            if strong and intent in ("ans_vague", "ans_askback", "ans_deflect", "quiet", "ans_plain", "nudge", "ask_who",
                                     "ask_about", "short_ask") or (strong and intent == "reply" and not CHALLENGE_RE.search(q or "")):
                if intent == "ask_who" and x == top:
                    intent, fb, y, r_ = "demand", None, None, b_.case_text(top, 1) or "다들 그쪽 보고 있어요"   # 용의자에겐 해명 요구
                else:
                    r0 = b_.case_text(top, 2)
                    if r0:
                        conv = "ans_case" if (intent.startswith("ans_") or intent == "reply") else "reason_case"
                        intent, fb, x, y, r_ = conv, None, top, None, r0   # 모호한 말 대신 결론 + 근거 (대답이면 바로)
        if (scope == "all" and self.phase in ("morning", "day", "vote", "defense", "judge") and self.public_mafia(pid) and p.alive
                and intent not in ("exposed_self", "vote", "judge_yes", "judge_no") and not intent.startswith("ev_")):
            k = (self.day, pid)
            if self.exp_n.get(k, 0) >= 3 or intent not in ("reply", "defend", "last_defense", "chat", "ans_vague", "ans_plain",
                                                           "ans_reason", "dead", "tp_snap1", "tp_hurt1"):
                return                                        # 들킨 마피아는 남 탓 우기기 대신 거의 말이 없음
            self.exp_n[k] = self.exp_n.get(k, 0) + 1
            intent, fb, x, y = "exposed_self", None, None, None
        base = fb if (intent == "chat" and fb) else intent
        if intent == "reply":                         # 대체 대사: 의심받았거나 따지면 해명, 아니면 '모르겠다'
            base = "defend" if ((name_re(p.name).search(q) and any(w in q for w in ACCUSE_W))
                                or (q and CHALLENGE_RE.search(q))) else "quiet"
        if intent == "ghost":
            base = "ghost"
        b = self.brains.get(pid)
        tt = b.top() if b else None
        if intent in ("ans_reason", "ans_plain") and y:
            tt = y                                         # '왜 Y야?' 에 대한 답 → Y 얘기
        fmt = dict(x=self.name(x) if x else "", d=self.name(d) if d else "", y=self.name(y) if y else "",
                   z=self.name(z) if z else "", t=self.name(tt) if tt else (self.name(y) if y else ""), r=r_,
                   v=self.name(v) if v else "")
        text = self.pick_text(pid, base, fmt)
        if base == "last_defense":
            text = "\n".join(split_many(text, 3))
        elif base in LONG_INTENTS or heated(base):
            text = "\n".join(split_two(text))
        elif base in SPLIT_OK and scope == "all" and self.rng.random() < self.split_p(pid):
            text = "\n".join(split_clause(text))           # 사람처럼 두 번에 끊어 보내기
        kind = {"mafia": "mafia", "dead": "dead"}.get(scope, "say")
        phase, day = self.phase, self.day
        # 이름 없이 하는 꼬리 질문('왜?' '둘 중엔?')도 누구에게 한 말인지 기억 → 그 사람이 대답
        to = x if (intent in FOLLOW_INTENTS or intent in ASK_INTENTS or intent in ("short_ask", "nudge", "defend")) else None
        if intent == "fu_bridge":
            to = z
        if to:
            to = (to, intent, y, z)
        cool = getattr(self.stylist, "cool_until", 0) if self.stylist else 0
        use_llm = (self.stylist and self.llm_busy < 6 and intent not in TEMPLATE_ONLY and time.time() >= cool)
        if use_llm:
            req = self.llm_request(pid, intent, x, d, scope, q, text.replace("\n", " "), y=y, z=z, r_=r_, v=v)
            free = self.free_talk and scope == "all" and intent in FREE_OK and self.phase in ("day", "vote", "defense", "judge")
            if free:
                req["free"], req["hint"] = True, req["intent_desc"]
                req["must"] = intent in ("news", "endgame", "fact_check", "expose_pile", "demand") or (intent == "reason_case" and self.critical())   # 공지·결정적 순간은 방향 고정
            done = {"v": False}
            self.llm_busy += 1
            big = req["big"]

            def cb(line):
                if done["v"]:
                    return
                done["v"] = True
                self.llm_busy = max(0, self.llm_busy - 1)
                d = parse_reply(line) if line is not None else None
                if d:
                    self.decq.put(("absorb", pid, d, day))     # 의심·투표 의향·메모 → 메인 스레드에서 반영
                    line = d.get("say", "")
                lim = LIMITS.get(intent, MAX_LEN)
                if big and lim >= 24 and intent not in HAIKU_KEEP:
                    lim = int(lim * 1.25)                       # Sonnet 으로 간 중요한 말은 조금 더 길게
                if free:
                    lim = max(lim, 110)                         # 자유 발화: 길이는 Claude 가 흐름 보고 정함 (끊어 보내기 포함)
                raw = (line or "").strip().split("\n")[0]
                clean_line.why = ""
                if line is not None and free and (" / " in raw or len(raw) > 45):
                    parts = [clean_line(x_, p.name, 60) for x_ in (raw.split(" / ") if " / " in raw else split_two(raw, 40))[:3]]
                    parts = [x_ for x_ in parts if x_]
                    said = " / ".join(parts)
                else:
                    said = clean_line(line, p.name, lim) if line is not None else ""
                why = "claude" if said else ("timeout/error" if line is None else
                                             ("filtered:" + (clean_line.why or ("empty" if not raw else "pass"))))
                if said and intent not in ("claim_mafia", "claim_clear", "counter", "last_defense", "ghost") \
                        and SELF_ROLE_RE.search(said) and not re.search(r"시민(이|예|입|임|야)", said):
                    said, why = "", "role-leak"               # 시키지 않았는데 자기 직업을 흘림
                if said and intent in ("claim_mafia", "claim_clear", "counter") and "경찰" not in said:
                    said, why = "", "claim-mismatch"          # 경찰 주장인데 경찰 얘기가 없음
                if said and intent in ("claim_mafia", "claim_clear", "counter") and x and self.name(x) not in said:
                    said, why = "", "claim-mismatch"
                if said and p.role in MAFIA_TEAM and scope == "all" and re.search(r"(우리|동료|같은 편)", said):
                    said, why = "", "team-leak"
                if said and scope == "all" and intent not in FACT_OK \
                        and self.bad_accuse(said, pid):
                    said, why = "", "fact"                    # 공개 확정된 사람·죽은 사람을 몰아감
                if said and intent not in DIRECT and not intent.startswith("ev_") and self.too_similar(said, pid):
                    said, why = "", "similar"
                if said and " / " in said and intent != "last_defense":
                    said = "\n".join(x_.strip() for x_ in said.split(" / ")[:3] if x_.strip())   # Claude 가 끊어 보냄
                if said and free:
                    out_ = []
                    for x_ in said.split("\n"):
                        out_ += split_two(x_, 44) if len(x_) > 48 else [x_]   # 말풍선에서 안 잘리게
                    said = "\n".join(out_[:3])
                elif said and intent == "last_defense":
                    said = "\n".join(split_many(said, 3))
                elif said and (intent in LONG_INTENTS or heated(intent)):
                    said = "\n".join(split_two(said))
                elif said and intent in SPLIT_OK and scope == "all" and self.rng.random() < self.split_p(pid) * .6:
                    said = "\n".join(split_clause(said))
                self.ai_log.append(dict(t=round(self.now, 1), day=day, ph=phase, who=p.name, intent=intent,
                                        src=why, x=(said or text).replace("\n", " / "), big=bool(big),
                                        model=("sonnet" if "sonnet" in (req.get("_m") or "") else "haiku") if req.get("_m") else None,
                                        ms=req.get("_ms"), raw_len=len(raw), cut=bool(said) and len(norm(said)) < len(norm(raw)) - 2,
                                        stop=req.get("_stop"), out=req.get("_out"),
                                        raw=req.get("_raw") if not said else None))
                self.use_log(req, why)
                if free and not said and why == "filtered:pass" and intent not in MUST_SAY and not self.critical():
                    return                                      # 할 말 없다고 하면 굳이 기본 대사로 채우지 않음
                # 실패·늦음·걸러짐 → 기본 대사로 (조용해지지 않게)
                self.inbox.put((pid, said or self.humanize(pid, text, intent, scope), scope, kind, phase, day, intent, to))
            self.stylist(req, cb)
            self.schedule(wait or (11 if big else 8), lambda: cb(None))
            return
        src = "template"
        if self.stylist and intent not in TEMPLATE_ONLY:
            src = "busy" if self.llm_busy >= 6 else "cool"       # Claude 를 쓸 수 있었는데 못 씀
        self.ai_log.append(dict(t=round(self.now, 1), day=day, ph=phase, who=p.name, intent=intent, src=src,
                                x=text.replace("\n", " / ")))
        self.usage["template" if src == "template" else "fallback"] += 1
        self.inbox.put((pid, self.humanize(pid, text, intent, scope), scope, kind, phase, day, intent, to))

    def decide(self, pid, kind, x=None, cands=(), fallback=None, wait=8, mafia_chat=False):
        """투표·찬반·밤 능력을 Claude 가 판단. 답이 없거나 이상하면 fallback(규칙)으로."""
        if not self.stylist or time.time() < getattr(self.stylist, "cool_until", 0) or self.llm_busy >= 6:
            if fallback:
                fallback()
            return
        names = ", ".join(self.name(c) for c in cands)
        req = self.llm_request(pid, kind, x, None, "all", names, "")
        req["mafia_chat"] = mafia_chat
        req["big"] = self.want_big(pid, kind)
        done = {"v": False}
        self.llm_busy += 1
        ph, day = self.phase, self.day

        def cb(text):
            if done["v"]:
                return
            done["v"] = True
            self.llm_busy = max(0, self.llm_busy - 1)
            d = parse_reply(text)
            why = "claude" if d else ("timeout/error" if text is None else "filtered:parse")
            self.ai_log.append(dict(t=round(self.now, 1), day=day, ph=ph, who=self.name(pid), intent=kind, src=why,
                                    x=(d or {}).get("say", "") if d else "", big=bool(req["big"]),
                                    model=("sonnet" if "sonnet" in (req.get("_m") or "") else "haiku") if req.get("_m") else None,
                                    ms=req.get("_ms"), raw_len=len(text or ""), cut=False))
            self.use_log(req, why)
            self.decq.put(("decide", pid, (kind, d, list(cands), x, ph, day, fallback, mafia_chat), day))
        self.stylist(req, cb)
        self.schedule(max(wait, 11) if req["big"] else wait, lambda: cb(None))

    def _decided(self, pid, kind, d, cands, x, ph, day, fallback, mafia_chat):
        """(메인 스레드) 결정 결과 적용."""
        b, p = self.brains.get(pid), self.players[pid]
        if self.phase != ph or self.day != day or not p.alive:
            return
        ok = False
        if d:
            if b:
                b.absorb(d, day)
            if kind == "vote_decide":
                v = d.get("vote", "")
                if v in ("기권", "없음", "abstain"):
                    if b and (self.critical() or b.has_lead()):
                        b._cast()                              # 감이 있으면 기권 대신 한 명
                    else:
                        self.vote(pid, None)
                    ok = True
                else:
                    t = self.find_name(v, cands)
                    if t and not self.fair(t):
                        t = None
                    if t and not (b and b.mafia_side and t in b.team() and self.rng.random() < .85):
                        self.vote(pid, t)
                        ok = True
            elif kind == "judge_decide":
                j = d.get("judge", "")
                if "찬" in j or "반" in j:
                    self.judge_vote(pid, "찬" in j)
                    ok = True
            elif kind == "night_decide":
                tg = d.get("target", "")
                if tg in ("안함", "안 함", "없음") and p.role == "기자":
                    self.night_action(pid, None)
                    ok = True
                else:
                    t = self.find_name(tg, cands)
                    if t and not (p.role == "마피아" and b and t in b.team()):
                        if p.role == "마피아" and self.mafia_pick is not None:
                            t = self.mafia_pick                       # 동료가 먼저 골랐으면 따름
                        self.night_action(pid, t)
                        ok = True
            say = clean_line(d.get("say", ""), p.name, 30) if ok else ""
            if say:
                scope = "mafia" if kind == "night_decide" and mafia_chat else "all"
                if kind != "night_decide" or mafia_chat:
                    self.ai_log.append(dict(t=round(self.now, 1), day=day, ph=ph, who=p.name, intent=kind, src="claude", x=say))
                    self.inbox.put((pid, say, scope, "mafia" if scope == "mafia" else "say", ph, day, "vote", None))
        if not ok and fallback:
            fallback()

    def find_name(self, text, cands):
        """Claude 가 적은 이름 → pid (후보 안에서)."""
        text = (text or "").strip().strip("\"'").replace("님", "")
        if not text:
            return None
        for c in cands:
            if self.name(c) == text:
                return c
        for c in cands:
            if self.name(c) and (name_re(self.name(c)).search(text) or text in self.name(c)):
                return c
        return None

    def llm_request(self, pid, intent, x, d, scope, q, default, y=None, z=None, r_="", v=None):
        """Claude 에게 넘길 상황 정보 (그 AI 가 알 수 있는 것만)."""
        p = self.players[pid]
        pers = PERSONAS.get(p.persona, {})
        mids = self.mafia_chat_ids()
        mates = [self.name(i) for i in mids if i != pid] if pid in mids else []
        public = self.facts_text()
        claims = [f"{self.name(c[1])}이(가) 경찰이라며 {self.name(c[2])}을(를) {'마피아' if c[3] == 'mafia' else '시민'}라고 주장"
                  for c in self.claims[-4:]]
        recent = []
        for m in self.chat:
            if m["k"] == "sys" and m["x"][:1] in ("👉", "🕒", "🙋"):
                continue                                      # 자기소개 진행 멘트는 대화 맥락에서 뺌
            if m["sc"] == "all" or (m["sc"] == "mafia" and pid in mids) or (m["sc"] == "dead" and not p.alive):
                tag = "[마피아채팅] " if m["sc"] == "mafia" else ""
                rp = f"(└ {m['re'][0]}의 '{m['re'][1]}'에 대한 답장) " if m.get("re") else ""
                recent.append(f"{tag}{m['n'] or '[사회자]'}: {rp}{m['x']}")
        b = self.brains.get(pid)
        sus_ids = [t for t in sorted(b.others(), key=b.score, reverse=True) if self.fair(t)][:2] if b else []
        sus = [self.name(t) for t in sus_ids]
        evid = []
        if b:
            for t in sus_ids:
                tx = b.case_text(t, 2, record=False)
                if tx:
                    evid.append(f"{self.name(t)} — {tx}")
            for t in [o for o in b.others() if self.fair(o)][:6]:
                tx = b.case_text(t, 1, townish=True, record=False)
                if tx:
                    evid.append(f"{self.name(t)}(시민 쪽 근거) — {tx}")
        votes = [f"{d}일 투표: {self.name(v)}→{self.name(t) if t else '기권'}" for d, v, t in self.vote_log[-16:]]
        b = self.brains.get(pid)
        tt = b.top() if b else None
        if intent in ("ans_reason", "ans_plain") and y:
            tt = y
        fmt = dict(x=self.name(x) if x else "", d=self.name(d) if d else "", q=q[:120], y=self.name(y) if y else "",
                   z=self.name(z) if z else "", t=self.name(tt) if tt else "", r=r_, v=self.name(v) if v else "")
        mood = [f"{self.name(o)}에게 {'살짝 기분 나쁨' if lv == 1 else '화남' if lv == 2 else '많이 흥분함'}"
                for o, lv in (b.moods() if b else [])]
        openq = [f"{self.name(o['a'])}→{self.name(o['t'])}: {o['q']}" for o in self.questions
                 if not o["done"] and o["day"] == self.day][-4:]
        mine_q = [f"{self.name(o['a'])}이(가) 나에게: {o['q']}" for o in self.questions
                  if not o["done"] and o["t"] == pid][-2:]
        tlog = [(f"{self.name(a)}→{self.name(t)} 의심" if k == "acc" else f"{self.name(a)} 해명: {x_}")
                for dd, k, a, t, x_ in self.talk_log if dd == self.day][-8:]
        my_past = [f"{dd}일 {self.name(t)} 의심" for dd, k, a, t, _ in self.talk_log if k == "acc" and a == pid and dd < self.day][-3:]
        my_past += [f"{dd}일 투표 {self.name(t) if t else '기권'}" for dd, v, t in self.vote_log if v == pid][-3:]
        ends = [norm(t)[-3:] for _, t in self.recent_ai[-5:] if norm(t)]
        return dict(name=p.name, persona=pers.get("desc", ""), role=p.role, team=self.team_of(pid), mates=mates,
                    intent=intent, intent_desc=INTENT_DESC.get(intent, intent).format(**fmt),
                    default=default, day=self.day, phase=PHASE_KO.get(self.phase, self.phase),
                    accused=self.name(self.accused) if self.accused else "",
                    alive=[o.name for o in self.alive_list()], public=public, claims=claims,
                    known={self.name(k): v for k, v in self.knowledge[pid].items()}, suspects=sus,
                    recent=recent[-32:], scope=scope, votes=votes,
                    swear=SWEAR_LV.get(p.persona, 0),
                    speech=self.speech(pid), how=STYLES.get(p.persona, DEFAULT_STYLE)["how"],
                    skill=STYLES.get(p.persona, DEFAULT_STYLE)["skill"], thread=self.thread_text(pid, x), length=LEN_HINT.get(intent, "아주 짧게, 보통 한두 마디. 근거를 댈 때만 한 문장"),
                    open_q=openq, my_q=mine_q, evid=evid[:5], talk_log=tlog, my_past=my_past, ends=ends,
                    big=self.want_big(pid, intent), dead=not p.alive, mood=mood,
                    lens=LENS.get(p.persona, ("", {}))[0],
                    news=[m["x"] for m in self.chat if m["k"] == "sys" and m["sc"] == "all" and m["s"] > self.day_seq - 40
                          and m["x"][:1] in ("💀", "🔨", "📰", "💉", "💂", "🌅", "🙏", "🏛", "🔥", "📊")][-5:],
                    cands=[self.name(c) for c in self.open_cands(pid)],
                    critical=(f"지금은 결정적 순간: {len(self.alive_list())}명 남음. 오늘 틀리면 질 수 있음. "
                              "얼버무리지 말고 누가 마피아인지 근거로 결론 내고, 질문엔 반드시 대답") if self.critical() and self.phase in ("day", "vote", "defense", "judge") else "",
                    roles=sorted({q.role for q in self.players.values()}),
                    memo=[f"{d_}일 {ph_}: {m_}" for d_, ph_, m_ in (b.memos[-6:] if b else [])],
                    fmt={"vote_decide": "vote", "judge_decide": "judge", "night_decide": "night"}.get(intent, "chat"),
                    ability=ROLE_INFO.get(p.role, ("", ""))[1],
                    lessons=self.kb_lines(), avoid=self.kb.avoid() if self.kb else [],
                    yvote=self.voted_yday(), my_yvote=self.voted_yday(pid))

    def _hot(self, o):
        """흥분한 순간(몰림·반박·결정적 순간) → 비속어 쓰는 캐릭터는 가끔 급발진 한마디를 붙임 (약한 것만)."""
        p = self.players.get(o["pid"])
        lv = SWEAR_LV.get(p.persona, 0) if p else 0
        t = o["text"]
        if not lv or o.get("kind") != "say" or o.get("scope") != "all" or o.get("part", 0) or len(t) < 4 \
                or re.search(r"아 ?씨|아오|젠장|에라이|개[가-힣]|빡치|열받|미치겠|이씨|아 놔", t):
            return t
        it = o.get("intent") or ""
        b = self.brains.get(o["pid"])
        heat = it in HOT_INTENTS or it.startswith("tp_") or (b and any(b.level(x_) >= 1 for x_ in list(getattr(b, "anger", {})))) \
            or (self.critical() and self.phase in ("day", "vote"))
        if not heat:
            return t
        if self.rng.random() > (.38 if lv >= 2 else .16):
            return t
        sp = "ban" if self.speech(o["pid"]) == "ban" else "jon"
        if self.rng.random() < .7:
            return self.rng.choice(HOT_PRE[sp]) + t
        return t.rstrip(".") + self.rng.choice(HOT_POST[sp])

    def _ai_post(self, pid, text, scope, kind, to=None):
        p = self.players[pid]
        if pid in self.jailed and self.phase != "end":
            return
        if scope == "dead":
            if not p.alive and self.phase != "end":
                self.post("dead", text, pid, "dead")
            return
        if not p.alive or self.phase == "end":
            return
        if scope == "mafia":
            if self.phase == "night":
                self.post("mafia", text, pid, "mafia")
            return
        if self.phase in ("night",):
            return
        if self.phase == "defense" and pid != self.accused:
            return
        self.post(kind, text, pid, scope)
        rc = getattr(self, "_reply_ctx", {}).pop(pid, None)
        if rc and kind == "say" and self.now - rc[2] < 25:
            q_ = re.sub(r"\s+", " ", rc[1]).strip()
            self.chat[-1]["re"] = [self.name(rc[0]), q_[:22] + ("…" if len(q_) > 22 else "")]
        if kind == "say" and self.phase in ("day", "vote"):
            to_id = to[0] if isinstance(to, tuple) else to
            hs = [h for h in ([to_id] if to_id else self.mentions(text, pid)[:1])
                  if h and h in self.players and not self.players[h].ai]
            for h in hs:
                self.pair[h] = (pid, self.now)
        self.recent_ai.append((pid, text))
        del self.recent_ai[:-12]
        self.ai_streak += 1
        self._analyze(pid, text)
        self._track_q(pid, text, to)
        self._provoke(pid, text)
        seq0 = self.seq
        self.schedule(2.6, lambda: self._direct(seq0, pid, text))
        # 리액션: 의심·경찰 주장 같은 큰 말에는 다른 AI 한 명이 짧게 반응 (템플릿, 4초에 한 번)
        big = CLAIM_RE.search(text) or (self.mentions(text, pid) and any(w in text for w in ACCUSE_W))
        if big and self.phase == "day" and self.now - self.last_react > 6 and self.rng.random() < .25:
            bs = [b for b in self._live_brains() if b.id != pid]
            if bs:
                self.last_react = self.now
                rb = self.rng.choice(bs)
                kind = self.rng.choice(["react", "why"])
                self.schedule(self.rng.uniform(0.8, 1.8), lambda: self.phase == "day" and rb.p.alive
                              and self.ai_line(rb.id, kind))
        if getattr(self, "_just_answered", None) == (pid, self.seq):
            return                                          # 방금 받은 질문에 대한 답 → 물은 쪽이 이어받음
        if self.phase in ("day", "vote") and self.ai_chain < 6:
            to_id = to[0] if isinstance(to, tuple) else to
            for t in ([to_id] if to_id else self.mentions(text, pid))[:1]:
                if t in self.brains and self.players[t].alive and ("?" in text or self.rng.random() < .35):
                    self.ai_chain += 1
                    self.brains[t].on_called(pid, text, delay=self.rng.uniform(1.2, 2.4))

    # ------------------------------------------------ 화면용 정보
    def view(self, pid, now):
        me = self.players.get(pid)
        ended = self.phase == "end"
        mine = self.knowledge.get(pid, {})
        mafia_ids = self.mafia_chat_ids()
        rows = []
        tally = {}
        if self.phase in ("defense", "judge", "verdict"):       # 투표 중에는 몇 표인지 비공개 (소신 투표)
            for v, t in self.votes.items():
                if t:
                    tally[t] = tally.get(t, 0) + self.vote_weight(v)
        for i in self.order:
            p = self.players[i]
            role = p.role if (ended or p.revealed or i == pid) else None
            tag = mine.get(i)
            if role is None and tag in ROLE_INFO:
                role = tag
            rows.append(dict(id=i, n=p.name, ai=p.ai, a=p.alive, c=p.color, r=role, tag=tag, ch=p.ch,
                             v=tally.get(i, 0), voted=i in (self.judge if self.phase == "judge" else self.votes),
                             rd=i in self.ready, acc=(i == self.accused),
                             turn=(self.phase == "selfintro" and i == self.intro_cur),
                             mp=(self.mafia_pick == i and pid in mafia_ids and self.phase == "night"),
                             jail=i in self.jailed, bomb=bool(self.bomb and self.bomb["holder"] == i),
                             pen=self.pen_today.get(i, ""), tier=p.tier, lean=self.lean_view(i),
                             **({"wh": next((k for d, _w, t, k in reversed(self.whispers) if d == self.day and t == i), None)}
                                if self.whispers else {})))
        vis = []
        for m in self.chat:
            sc = m["sc"]
            ok = (sc == "all" or ended or sc == f"to:{pid}"
                  or (sc == "mafia" and pid in mafia_ids and pid not in self.jailed)
                  or (sc == "dead" and me is not None and (not me.alive or (me.role == "영매" and pid not in self.jailed))))
            if ok:
                vis.append(dict(s=m["s"], k=m["k"], n=m["n"], x=m["x"], w=m["w"], me=m["w"] == pid and pid is not None,
                                p=sc.startswith("to:"), **({"re": m["re"]} if m.get("re") else {})))
        v = dict(phase=self.phase, day=self.day, remain=max(0, int(self.deadline - now + .99)),
                 rf=round(max(0.0, self.deadline - now), 2),
                 total=max(int(self._dur(self.phase)), int(self.deadline - self.start)) if self.phase != "end" else 0,
                 players=rows, chat=vis[-80:], winner=self.winner, plan=roles_text(self.role_list), diff=self.diff,
                 vlog=self.vote_board(), jwin=list(self.jester_win), roles=roles_text(self.role_list),
                 accused=self.name(self.accused) if self.accused else "",
                 turn=self.name(self.intro_cur) if self.phase == "selfintro" and self.intro_cur else "",
                 bomb=self.bomb_view(now), roul=self.roul_view(now), ev=self.ev[-8:],
                 awards=[dict(a, n=self.name(a["id"])) for a in self.awards])
        if me:
            act = None
            if self.phase == "night" and self._can_act(me):
                act = {"마피아": "제거할 사람을 고르세요", "의사": "살릴 사람을 고르세요",
                       "경찰": "조사할 사람을 고르세요", "스파이": "직업을 알아낼 사람을 고르세요",
                       "기자": "취재할 사람을 고르세요 (게임 중 1번)",
                       "성직자": "부활시킬 사람을 고르세요 (게임 중 1번, 안 쓰려면 넘기기)",
                       "인사팀": "인사발령으로 직업을 공개할 사람을 고르세요 (게임 중 1번)"}[me.role]
            elif self.phase == "day" and me.alive and me.role == "마담" and self.seduced_by != pid:
                act = "💋 유혹할 사람을 고르세요 (그 사람은 오늘 밤 능력을 못 써요)"
            elif self.phase == "vote" and me.alive and not self.targets(pid):
                act = None
            elif self.phase == "vote" and me.alive:
                act = "처형할 사람에게 투표하세요"
            elif self.phase == "judge" and me.alive and pid != self.accused and pid not in self.jailed \
                    and (pid, self.day) not in self.no_vote:
                act = "찬성 / 반대를 눌러 주세요"
            v["me"] = dict(id=pid, role=me.role, desc=ROLE_INFO[me.role][1], alive=me.alive,
                           team=self.team_of(pid), act=act,
                           targets=self.targets(pid) if me.alive else
                           ([q.id for q in self.alive_list()] if self.phase in ("day", "vote") and not ended else []),
                           pick=(self.night.get(pid) if self.phase == "night" else
                                 self.seduced if (self.phase == "day" and self.seduced_by == pid) else self.votes.get(pid)),
                           picked=(pid in self.night) if self.phase == "night" else (pid in self.votes),
                           ready=pid in self.ready, mchat=pid in mafia_ids,
                           ext=(self.phase == "day" and me.alive and not me.ai and (pid, self.day) not in self.ext_used), judge=self.judge.get(pid),
                           accused=pid == self.accused, myturn=(self.phase == "selfintro" and pid == self.intro_cur),
                           medium=me.role == "영매",
                           ghost=(not me.alive and not ended), gpred=self.gpred.get(pid),
                           gpts=self.gscore.get(pid, 0), frags=self.frag_view(pid, now) if not me.alive else [],
                           fragn=self.fragn.get(pid, 0), whisper=self.whisper_ok.get(pid, 0),
                           vacc=self.vote_acc(pid), mvp=[a["title"] for a in self.awards if a["id"] == pid],
                           jailed=pid in self.jailed, novote=(pid, self.day) in self.no_vote,
                           holder=bool(self.bomb and self.bomb["holder"] == pid),
                           btg=self.bomb_targets(pid), spin=bool(self.roulette and self.roulette["who"] == pid
                                                                  and self.roulette["t0"] is None),
                           can_chat=(ended or not me.alive or (pid not in self.jailed
                                                              and (self.phase != "night" or pid in mafia_ids or me.role == "영매")
                                                              and (self.phase != "defense" or pid == self.accused))))
        return v


# ---------------------------------------------------------------- AI 두뇌

class Brain:
    def __init__(self, game, pid):
        self.g, self.id = game, pid
        self.rng = random.Random(game.rng.random())
        self.p = game.players[pid]
        per = PERSONAS.get(self.p.persona) or {}
        self.talk, self.bold, self.trust = per.get("talk", 2), per.get("bold", .5), per.get("trust", .5)
        self.sus = {i: self.rng.uniform(0, .6) for i in game.order if i != pid}
        self.truth = {}            # 확실히 아는 직업 (pid → role)
        self.revealed_claim = False
        self.fake_claimed = False
        self.last_defend = -99
        self.spoke = 0
        self.loose = False          # mix 캐릭터: 상대가 반말하면 말 놓음
        self.style = dict(STYLES.get(self.p.persona, DEFAULT_STYLE))
        st = self.style
        if game.diff >= 6:                                    # 어려움: 한 단계 더 뾰족하게
            st.update(skill=min(4, st["skill"] + 1), follow=min(.95, st.get("follow", .6) + .1),
                      depth=min(4, st.get("depth", 2) + 1))
        if game.diff == 7:
            st.update(stubborn=min(.9, st.get("stubborn", .5) + .1), depth=4)
        if game.diff == 1:                                    # 아주 쉬움: 한 단계 무디게
            st.update(skill=max(1, st["skill"] - 1), depth=max(1, st.get("depth", 2) - 1))
        self.noise = {1: 1.8, 2: 1.5, 3: 1.2, 4: 1.0, 5: .75, 6: .45, 7: .3}[game.diff]   # 감으로 찍는 정도
        self._evw = (-1, {})
        self.temper = TEMPER.get(self.p.persona, DEFAULT_TEMPER)
        self.anger = {}             # 상대 → (화, 시각)  시간이 지나면 식음
        self.peak = {}              # 상대 → 오늘 최고 단계
        self.talked_back = {}       # (day, 상대) → 대꾸한 횟수
        self.sulk_until = -99
        self.memos = []             # (day, 단계, 속마음 한 줄) — Claude 가 남긴 생각 기록
        self.llm_vote = None        # (day, pid|'abstain')  Claude 가 말한 투표 의향
        self.llm_sus = None         # (day, pid)
        self.pick_y = None
        self.hist = {}              # day → 그날 내가 가장 의심한 사람
        self.cased = set()          # (day, 대상) 근거 대며 말한 적 있음
        self.changed = set()

    # 편의
    @property
    def role(self):
        return self.p.role

    @property
    def mafia_side(self):
        return self.role in MAFIA_TEAM

    def team(self):
        g = self.g
        if self.role in MAFIA_KNOWN:
            return {p.id for p in g.players.values() if p.role in MAFIA_KNOWN} | (
                {p.id for p in g.players.values() if p.role == "스파이"} if g.spy_contact else set())
        if self.role == "스파이":
            return {self.id} | ({p.id for p in g.players.values() if p.role == "마피아"} if g.spy_contact else set())
        return {self.id}

    def others(self):
        return [p.id for p in self.g.alive_list() if p.id != self.id]

    def score(self, t):
        """처형하고 싶은 정도."""
        g = self.g
        if self.mafia_side:
            if t in self.team():
                return -999
            s = g.heat[t] * 1.2 + self.rng.uniform(0, 1.2 * self.noise)
            if g.confirmed_town(t):
                return -200 + s                              # 공개 확정 → 대놓고 몰면 내가 의심받음
            if self.truth.get(t) in ("경찰", "의사", "기자"):
                s += 1.5
            return s
        s = self.sus.get(t, 0) + g.heat[t] * (0.15 + self.trust * 0.25) + self.rng.uniform(0, 1.0 * self.noise)
        if self.style["skill"] >= 2:                            # 공개 기록 근거를 점수에 반영 (결정적 순간엔 더 크게)
            f = .55 if g.critical() else (.35 if (g.diff >= 6 or self.style["skill"] >= 4) else .2)
            s += self.ev_weight(t) * f
        r = self.truth.get(t)
        if r in MAFIA_TEAM:
            s += 100
        elif r:
            s -= 100
        if g.players[t].revealed and g.players[t].role == "정치인":
            s -= 50
        if g.confirmed_town(t):
            s -= 200
        if "월급루팡" in g.role_list and not self.mafia_side and self.style["skill"] >= 2:
            s -= .35 * g.bait.get(t, 0)                      # 너무 대놓고 수상하면 루팡일 수도
        if self.role == "연인" and t in g.lovers:
            s -= 60                                          # 내 연인
        if g.knowledge[self.id].get(t) == "연인":
            s -= 60
        return s

    def conf(self, t):
        """무작위 없이 '이 사람이 마피아라고 얼마나 확신하나' (시민 AI 용)."""
        r = self.truth.get(t)
        if r in MAFIA_TEAM:
            return 100
        if r:
            return -100
        return self.sus.get(t, 0) + self.g.heat[t] * (0.15 + self.trust * 0.25)

    def top(self, cands=None, exclude=()):
        cands = [c for c in (cands or self.others()) if c not in exclude]
        return max(cands, key=self.score) if cands else None

    def _say(self, delay, intent, **kw):
        self.g.schedule(delay, lambda: self.p.alive and self.g.ai_line(self.id, intent, **kw))

    # 밤
    def on_night(self):
        g = self.g
        if not g._can_act(self.p):
            return
        if g.stylist and g.targets(self.id):
            idx = list(g.brains).index(self.id)
            mafia_chat = self.role in ("마피아",)
            g.schedule(2 + idx * 1.2 + self.rng.uniform(0, 2),            # 밤 30초 안에서 나눠 보냄
                       lambda: g.phase == "night" and self.p.alive and self.id not in g.night
                       and g.decide(self.id, "night_decide", cands=g.targets(self.id), fallback=self._act_night,
                                    wait=9, mafia_chat=mafia_chat))
            g.schedule(g._dur("night") - 5, lambda: g.phase == "night" and self._act_night())
            return
        delay = self.rng.uniform(2.5, 8)
        g.schedule(delay, self._act_night)

    def _act_night(self):
        g = self.g
        if g.phase != "night" or self.id in g.night or not self.p.alive:
            return
        cands = g.targets(self.id)
        if not cands:
            return
        r = self.role
        if r == "마피아":
            if g.mafia_pick is not None:                 # 동료(사람)가 이미 골랐으면 따른다
                g.night[self.id] = g.mafia_pick
                return
            pri = []
            for c in cands:
                s = self.rng.uniform(0, 1)
                if any(cl[1] == c for cl in g.claims):  # 경찰이라고 밝힌 사람
                    s += 4
                if self.truth.get(c) in ("경찰", "의사", "기자"):
                    s += 3
                s += len([1 for a, ts in g.accused_today.items() if a == c]) * .5
                if c in self.team():
                    s -= 99
                if not g.players[c].ai and g.day <= 1 and not any(cl[1] == c for cl in g.claims):
                    s -= 1.5                              # 첫 밤엔 사람보다 AI 를 먼저 (경찰이라 밝힌 사람은 예외)
                pri.append((s, c))
            t = max(pri)[1]
            g.night_action(self.id, t)
            g.ai_line(self.id, "night_mafia", x=t, scope="mafia")
        elif r == "의사":
            claimed = [cl[1] for cl in g.claims if g.players[cl[1]].alive and cl[1] in cands]
            if claimed and self.rng.random() < .7:
                t = claimed[-1]
            elif self.rng.random() < .35:
                t = self.id
            else:
                t = self.rng.choice(cands)
            g.night_action(self.id, t)
        elif r == "경찰":
            unk = [c for c in cands if c not in self.truth] or cands
            t = max(unk, key=lambda c: self.sus.get(c, 0) + g.heat[c] * .5 + self.rng.uniform(0, 1))
            g.night_action(self.id, t)
        elif r == "스파이":
            unk = [c for c in cands if c not in self.truth] or cands
            g.night_action(self.id, self.rng.choice(unk))
        elif r == "기자":
            if self.rng.random() < .6:
                g.night_action(self.id, self.top(cands))
            else:
                g.night_action(self.id, None)
        elif r == "성직자":                                  # 시민 편 정보 직업부터 (공개된 사람만 확실히 앎)
            pri = {"경찰": 6, "의사": 5, "기자": 4, "군인": 3, "영매": 3, "정치인": 3, "연인": 2, "시민": 1}
            best = max(cands, key=lambda c: (pri.get(g.players[c].role, 0) if g.players[c].revealed
                                             and g.players[c].role not in MAFIA_TEAM else -9, self.rng.random()))
            v = pri.get(g.players[best].role, 0) if g.players[best].revealed and g.players[best].role not in MAFIA_TEAM else -9
            if v >= 4 or (v >= 1 and (g.day >= 3 or g.critical())):
                g.night_action(self.id, best)
            else:
                g.night_action(self.id, None)
        elif r == "인사팀":                                  # 경찰이라 밝힌 사람 > 정보직 같아 보이는 사람
            claimed = [c for c in cands if any(cl[1] == c for cl in g.claims)]
            if claimed:
                g.night_action(self.id, claimed[-1])
            elif self.rng.random() < .55:
                t = max(cands, key=lambda c: g.heat[c] * -.3 + sum(1 for a, ts in g.accused_today.items() if a == c) * .6
                        + self.rng.uniform(0, 1))
                g.night_action(self.id, t)
            else:
                g.night_action(self.id, None)

    def hear_mafia(self, pid, text):
        pass

    def on_morning(self):
        g = self.g
        for t, res in g.knowledge[self.id].items():
            if res == "마피아":
                self.truth[t] = "마피아"
            elif res == "마피아 아님":
                self.truth.setdefault(t, "town?")
            else:
                self.truth[t] = res

    # 낮
    def on_day(self):
        g = self.g
        if self.role == "마담":                       # 토론 중에 한 명 유혹: 경찰이라 밝힌 사람 > 수상한 정보직
            g.schedule(self.rng.uniform(12, 35), self._seduce)
        self.spoke = 0
        if g.day >= 2:                                       # 생각이 바뀌었으면 한 번 말하기
            y = self.hist.get(g.day - 1)
            t = self.top()
            if (y and t and y != t and g.players[y].alive and not self.mafia_side and self.conf(t) > self.conf(y) + .5
                    and self.rng.random() < .35):
                g.schedule(self.rng.uniform(15, 40), lambda: g.phase == "day" and self.p.alive and g.fair(y)
                           and g.fair(t) and g.ai_line(self.id, "change_mind", x=t, y=y))
        n = max(1, self.talk - 1 + self.rng.choice([0, 0, 1]))
        span = max(12, g.times["day"] * .7) if g.humans_alive() else 12
        times = sorted([self.rng.uniform(3, 12)] + [self.rng.uniform(15, span) for _ in range(n - 1)])
        for i, t in enumerate(times):
            g.schedule(t, lambda first=(i == 0): self._day_line(first))

    def role_line(self, first):
        """직업다운 행동 한마디 (직업은 직접 안 밝힘)."""
        g = self.g
        r = self.role
        k = (g.day, "role")
        used = self.__dict__.setdefault("_role_used", {})
        if r == "월급루팡" and self.rng.random() < .45:
            g.bait[self.id] = g.bait.get(self.id, 0) + 1
            g.ai_line(self.id, "jester_bait", x=self.top())
            return True
        if used.get(k, 0) >= 1:
            return False
        if r == "연인":
            mate = next((q for q in g.lovers if q != self.id and g.players[q].alive), None)
            if mate and any(mate in ts for a, ts in g.accused_today.items()) and self.rng.random() < .7:
                used[k] = 1
                g.ai_line(self.id, "lover_guard", x=mate)
                return True
        if r == "의사":
            cl = [c[1] for c in g.claims if g.players[c[1]].alive and c[1] != self.id]
            if cl and self.rng.random() < .35:
                used[k] = 1
                g.ai_line(self.id, "guard_claim", x=cl[-1])
                return True
        if r == "정치인" and not first and self.rng.random() < .3:
            used[k] = 1
            self.summarize()
            return True
        if r == "성직자" and g.revived and g.revived[-1] not in self.team() and self.rng.random() < .4:
            used[k] = 1
            g.ai_line(self.id, "guard_claim", x=g.revived[-1])
            return True
        return False

    def _day_line(self, first):
        g = self.g
        if g.phase != "day" or not self.p.alive:
            return
        self.spoke += 1
        dead_today = [p.id for p in g.players.values() if not p.alive and getattr(p, "_cause", "") == "mafia"
                      and getattr(p, "_died", None) == g.day - 1]
        if self.role_line(first):
            return
        # 경찰: 마피아를 찾았으면 공개
        if self.role == "경찰":
            found = [t for t, r in self.truth.items() if r == "마피아" and g.players[t].alive]
            if found and (not self.revealed_claim or self.rng.random() < .5) and self.rng.random() < .5 + self.bold * .5:
                self.revealed_claim = True
                g.ai_line(self.id, "claim_mafia", x=found[0])
                return
            cleared = [t for t, r in self.truth.items() if r == "town?" and g.players[t].alive and g.heat[t] >= 1.5]
            if cleared and self.rng.random() < .5:
                self.revealed_claim = True
                g.ai_line(self.id, "claim_clear", x=cleared[0])
                return
        # 마피아/스파이: 대담하면 가짜 경찰
        if (self.mafia_side and not self.fake_claimed and g.day >= 2
                and self.rng.random() < (.55 if self.role == "사기꾼" else self.bold * .3)   # 사기꾼은 가짜 경찰이 본업
                and not any(cl[0] == g.day for cl in g.claims)):
            t = self.top()
            if t:
                self.fake_claimed = True
                g.ai_line(self.id, "claim_mafia", x=t)
                return
        if first and dead_today and g.dead_talk.get(g.day, 0) < 2 and self.rng.random() < .6:
            g.dead_talk[g.day] = g.dead_talk.get(g.day, 0) + 1
            v = dead_today[0]
            hx = self._hypo(v)
            if hx:
                g.ai_line(self.id, "hypo", d=v, x=hx[0], r_=hx[1])
            else:
                g.ai_line(self.id, "dead", d=v)
            return
        if g.day == 1 and first and not g.stylist and self.rng.random() < .55:
            g.ai_line(self.id, "open")
            return
        if g.now < self.sulk_until and self.rng.random() < .75:
            return                                            # 삐져서 조용
        mad = [(o, lv) for o, lv in self.moods() if lv >= 2]
        if mad and self.rng.random() < .45:
            o = max(mad, key=lambda m: m[1])[0]
            g.ai_line(self.id, "accuse", x=o)               # 화난 상대를 계속 걸고 넘어짐
            return
        hs = [p.id for p in g.alive_list() if not p.ai]
        hs = [h for h in hs if g.pester_ok(h)]
        if g.ai_streak >= 5 and hs:                          # AI 끼리만 떠들면 사람에게 말 돌리기
            quiet_h = min(hs, key=lambda h: sum(1 for m in g.chat if m["w"] == h and m["s"] > g.day_seq))
            g.pester[(g.day, quiet_h)] = g.pester.get((g.day, quiet_h), 0) + 1
            g.ai_streak = 0
            g.ai_line(self.id, self.rng.choice(["ask_who", "ask_silent", "short_ask"]), x=quiet_h)
            return
        last = next((m for m in reversed(g.chat) if m["k"] == "say" and m["sc"] == "all"), None)
        if last and last["s"] > g.day_seq and last["w"] and last["w"] != self.id and g.players[last["w"]].alive \
                and g.now - getattr(g, "_last_say", 0) < 8 and self.rng.random() < .15:
            hot = bool(CLAIM_RE.search(last["x"])) or (bool(g.mentions(last["x"], last["w"]))
                                                       and any(w in last["x"] for w in ACCUSE_W))
            k = self.rng.random()
            if hot and k < .5:
                g.ai_line(self.id, "why")                     # 의심·주장에 '왜?' '근거는?'
            elif k < .75:
                g.ai_line(self.id, "react")                   # 짧게 받아치기 (주고받는 느낌)
            else:
                g.ai_line(self.id, "short_ask", x=last["w"])
            return
        t0 = self.top()
        if t0 is not None and g.fair(t0) and (g.day, t0) not in self.cased and self.style["skill"] >= 2 \
                and (self.mafia_side or self.conf(t0) >= .8):
            evs = self.evidence(t0, 2)
            if evs and evs[0][0] >= 2 and self.rng.random() < (.8 if self.style["skill"] >= 4 else .55):
                self.cased.add((g.day, t0))
                self.hist[g.day] = t0
                g.ai_line(self.id, "reason_case", x=t0, r_=". ".join(self.ev_text(e) for e in evs))
                return
        self.pick_y = None
        fb, fx = self.pick_line()
        if fb in ("accuse", "agree", "accuse_reason") and fx:
            self.hist[g.day] = fx
            if g.fair(fx) and self.rng.random() < .35 + .15 * self.style["skill"]:
                r = self.case_text(fx, 2 if self.style["skill"] >= 2 else 1)
                if r:
                    g.ai_line(self.id, "reason_case", x=fx, r_=r)   # 근거 대며 추리
                    return
        if fb in ASK_INTENTS:                               # 질문은 질문으로 (Claude 에도 무슨 질문인지 알려줌)
            g.ai_line(self.id, fb, x=fx, y=self.pick_y)
            return
        if g.stylist:
            g.ai_line(self.id, "chat", x=fx, fb=fb)
            return
        if fb:
            g.ai_line(self.id, fb, x=fx)

    def _hypo(self, v):
        """어젯밤 죽은 v 가 어제 의심하던/찍은 사람 → (대상, 추리 문장)."""
        g = self.g
        ban = g.speech(self.id) == "ban"
        nm = lambda i: g.name(i) + ("" if ban else "님")
        cands = [(x, "acc") for d, k, a, x, _ in g.talk_log if d == g.day - 1 and k == "acc" and a == v and x]
        cands += [(x, "vote") for d, vv, x in g.vote_log if d == g.day - 1 and vv == v and x]
        for x, how in reversed(cands):
            if x == self.id or not g.fair(x) or (self.mafia_side and x in self.team()):
                continue
            if how == "acc":
                r = (f"어제 {nm(v)}가 {nm(x)} 의심하던 중이었잖아" if ban else f"어제 {nm(v)}이 {nm(x)} 의심하던 중이었잖아요")
            else:
                r = (f"어제 {nm(v)}가 {nm(x)} 찍었었지. 좀 걸려" if ban else f"어제 {nm(v)}이 {nm(x)} 찍었었죠. 좀 걸려요")
            return x, fix_josa(r, [g.name(v), g.name(x)])
        return None

    def pick_line(self):
        """규칙으로 고른 '할 말' → (의도, 대상). Claude 가 없거나 실패할 때 씀."""
        g = self.g
        t = self.top()
        if t is None:
            return "quiet", None
        others_accuse = any(t in ts for a, ts in g.accused_today.items() if a != self.id)
        already = t in g.accused_today.get(self.id, set())
        sc = self.score(t)
        cf = self.conf(t) if not self.mafia_side else sc
        if sc > -500 and not already and (cf >= 1.5 or (others_accuse and cf >= 1.1)):
            n_acc = sum(1 for a, ts in g.accused_today.items() if t in ts and a != self.id)
            if n_acc >= 3 and cf < 2.5 and not self.mafia_side and self.rng.random() < .5:
                return "doubt", t                             # 다들 한 사람만 몰면 제동
            voted_y = any(v == t and x for d, v, x in g.vote_log if d == g.day - 1)
            if not others_accuse and voted_y and self.rng.random() < .35:
                return "accuse_reason", t                     # 어제 투표를 근거로
            return ("agree" if others_accuse else "accuse"), t
        hot = [x for x in self.others() if sum(1 for a, ts in g.accused_today.items() if x in ts) >= 3]
        if hot and not self.mafia_side and self.conf(hot[0]) < 1.2 and self.rng.random() < .4:
            return "doubt", hot[0]
        accusers = [a for a in g.accused_today if a != self.id and g.players[a].alive]
        talkers = [m["w"] for m in g.chat if m["s"] > g.day_seq and m["w"] and m["w"] != self.id
                   and m["k"] == "say" and g.players[m["w"]].alive]
        if self.rng.random() < .8:
            kind, x = self.ask_pick()
            if x is not None:
                return kind, x
        return "quiet", None

    # 최후 변론 · 찬반
    def on_defense(self):
        g = self.g
        if g.accused != self.id:
            return
        g.schedule(1.2, lambda: g.phase == "defense" and self.p.alive and g.ai_line(self.id, "last_defense"))

    def on_judge(self):
        g = self.g
        if g.accused == self.id:
            return
        dur = g._dur("judge")
        if g.stylist:
            idx = list(g.brains).index(self.id)
            g.schedule(.8 + idx * .6, lambda: g.phase == "judge" and self.p.alive and self.id not in g.judge
                       and g.decide(self.id, "judge_decide", x=g.accused, fallback=self._judge_cast, wait=7))
            g.schedule(dur - 1.5, lambda: g.phase == "judge" and self.id not in g.judge and self._judge_cast())
        else:
            g.schedule(self.rng.uniform(2, min(8, dur - 1.5)), self._judge_cast)

    def _judge_cast(self):
        g = self.g
        t = g.accused
        if g.phase != "judge" or not self.p.alive or t is None or self.id in g.judge:
            return
        if self.mafia_side:
            yes = t not in self.team() and self.rng.random() < .85
        else:
            r = self.truth.get(t)
            if r in MAFIA_TEAM:
                yes = True
            elif r:
                yes = False
            else:
                yes = self.score(t) + self.rng.uniform(-.6, .6) > .35
        g.judge_vote(self.id, yes)
        if self.rng.random() < .15:
            g.ai_line(self.id, "judge_yes" if yes else "judge_no", x=t)

    def on_spared(self, pid):
        if pid in self.sus and not self.mafia_side:
            self.sus[pid] -= .5

    def on_called(self, caller, text, delay=0.5):
        """사람이 내 이름을 부르거나 질문함 → 바로 대답 (Claude 가 있으면 맥락 있게)."""
        g = self.g
        if not self.p.alive:
            return
        if provocation(text)[0] and "?" not in text.replace("찔리냐?", "").replace("찔려?", ""):
            return                                        # 긁는 말은 감정 반응(on_provoked)이 대신 받음
        fq = any(q["a"] == caller and q["t"] == self.id and q.get("intent") and g.now - q["at"] < 6
                 for q in g.questions[-6:])
        if g.now - getattr(self, "last_called", -99) < (1.5 if fq else 6):
            return                                        # 꼬리 질문엔 바로바로 대답
        self.last_called = g.now
        who_q = opinion_question(text) or re.search(r"수상한 사람|의심해\?", text)
        accused_me = (bool(name_re(self.p.name).search(text)) and any(w in text for w in ACCUSE_W) and not who_q)
        if accused_me and not g.stylist:
            return                                    # on_accuse 가 해명함
        others = [o for o in g.mentions(text, caller) if o != self.id]
        q = next((q for q in reversed(g.questions) if q["a"] == caller and q["t"] == self.id
                  and q.get("intent") and g.now - q["at"] < 6), None)
        if q and self.follow_answer(caller, text, q, delay):
            return
        if "?" in text and others and re.search(r"왜\s*\S*\s*찍|표\s*준\s*이유|투표한\s*이유", text):  # 어제 왜 Y 찍었어?
            y = others[0]
            g.schedule(delay, lambda: self.p.alive and g.ai_line(self.id, "ans_vote", x=caller, y=y, q=text))
            return
        if "?" in text and others and "경찰" in text:                       # Y 경찰 주장 믿어?
            y = others[0]
            no = (self.truth.get(y) in MAFIA_TEAM or self.conf(y) >= 1.5) if not self.mafia_side else (y not in self.team())
            g.schedule(delay, lambda: self.p.alive and g.ai_line(self.id, "ans_claim_no" if no else "ans_claim_yes",
                                                                  x=caller, y=y, q=text))
            return
        if "?" in text and others and re.search(r"어떻게\s*(봐|생각)|어때|믿어|쪽은", text):   # Y 어떻게 봐?
            y = others[0]
            if self.mafia_side:
                yes = y not in self.team() and self.rng.random() < .6
            else:
                yes = self.conf(y) >= 1.0 or (self.sus.get(y, 0) > .6 and self.rng.random() < .5)
            if not yes and not self.mafia_side and self.conf(y) < .4 and self.rng.random() < self.style["answer"].get("vague", 0) / 10:
                kind = "ans_vague"
            else:
                kind = "ans_about_yes" if yes else "ans_about_no"
            g.schedule(delay, lambda: self.p.alive and g.ai_line(self.id, kind, x=caller, y=y, q=text))
            return
        if who_q and "?" in text:
            kind, kw = self.answer_kind(caller, text)
            g.schedule(delay + (0 if g.stylist else .6),
                       lambda: self.p.alive and g.ai_line(self.id, kind, x=caller, q=text, **kw))
            return
        g.schedule(delay + (0 if g.stylist else .6), lambda: self.p.alive and g.ai_line(self.id, "reply", x=caller, q=text))

    def absorb(self, d, day):
        """Claude 답의 의심·투표 의향·속마음을 기억 → 다음 말과 투표가 앞뒤가 맞게."""
        g = self.g
        memo = (d.get("memo") or "").strip()
        if memo and memo not in ("없음", "-"):
            ph = {"day": "낮", "vote": "투표", "night": "밤", "judge": "찬반", "defense": "변론"}.get(g.phase, g.phase)
            self.memos.append((day, ph, memo[:80]))
            del self.memos[:-12]
        others = [o for o in self.others() if g.fair(o)]
        sp = g.find_name(d.get("suspect", ""), others)
        if sp:
            self.llm_sus = (day, sp)
            if not self.mafia_side:
                self.sus[sp] = self.sus.get(sp, 0) + .35
        v = (d.get("vote") or "").strip()
        if v in ("기권", "없음", "미정"):
            pass                                              # 토론 중 '기권'은 아직 못 정했다는 뜻 → 투표 땐 다시 판단
        elif v:
            t = g.find_name(v, others)
            if t:
                self.llm_vote = (day, t)

    # ---------------------------------------------------------- 감정
    def anger_of(self, o):
        a, t = self.anger.get(o, (0, 0))
        return a * math.exp(-(self.g.now - t) / 45)          # 45초쯤이면 많이 식음

    def level(self, o):
        a = self.anger_of(o)
        return 0 if a < .35 else 1 if a < 1.2 else 2 if a < 2.4 else 3

    def moods(self):
        return [(o, self.level(o)) for o in list(self.anger) if self.level(o) >= 1 and self.g.players[o].alive]

    def on_provoked(self, who, text, sev, kind):
        """긁힘: 성격대로 화가 쌓이고, 단계에 맞게 반응 (무시·웃어넘김·받아침·상처·역공…)."""
        g, tp = self.g, self.temper
        if who == self.id or not self.p.alive:
            return
        a = self.anger_of(who) + sev * (.4 + tp["sens"])
        self.anger[who] = (a, g.now)
        lv = self.level(who)
        if lv == 0:
            return
        self.peak[who] = max(self.peak.get(who, 0), lv)
        if not self.mafia_side:                               # 긁은 사람은 괜히 더 의심스러움
            self.sus[who] = self.sus.get(who, 0) + .2 * lv
        key = (g.day, who)
        n = self.talked_back.get(key, 0)
        if n >= tp["cap"]:
            return                                            # 이 사람 말엔 더 대꾸 안 함
        typ = tp["low"] if lv < 3 else tp["high"]
        if typ == "cold" and lv == 1:
            return                                            # 과묵한 사람은 처음엔 그냥 무시
        if kind == "push" and lv == 1 and self.rng.random() < .6:
            return                                            # 한두 번 몰리는 건 넘김
        self.talked_back[key] = n + 1
        if tp["sulk"] and typ == "hurt" and lv >= 2:
            self.sulk_until = g.now + 45                      # 상처받으면 한동안 조용
        delay = self.rng.uniform(.7, 1.4) if lv == 3 else self.rng.uniform(1.4, 2.8)
        intent = f"tp_{typ}{lv}"
        if intent not in GENERIC:
            intent = f"tp_{typ}{min(lv, 2)}" if f"tp_{typ}{min(lv, 2)}" in GENERIC else "tp_snap" + str(lv)
        g.schedule(delay, lambda: self.p.alive and g.phase not in ("night", "end")
                   and g.ai_line(self.id, intent, x=who, q=text))
        if lv == 3 and typ in ("snap", "counter", "calm") and self.rng.random() < .45:
            # 흥분하면 한 마디로 안 끝남 → 이어서 몰아붙이기
            g.schedule(delay + self.rng.uniform(3.5, 5.5), lambda: g.phase in ("day", "vote") and self.p.alive
                       and g.ai_line(self.id, "accuse", x=who))
        if tp["sorry"] and lv >= 2:
            g.schedule(55 + self.rng.uniform(0, 20), lambda: self._maybe_sorry(who))

    def _maybe_sorry(self, who):
        g = self.g
        if (g.phase in ("day", "vote") and self.p.alive and g.players[who].alive and self.level(who) <= 1
                and self.peak.get(who, 0) >= 2 and self.rng.random() < self.temper["sorry"]):
            self.peak[who] = 0
            g.ai_line(self.id, "tp_sorry", x=who)

    # ---------------------------------------------------------- 대화 방식
    def wpick(self, weights):
        ks = [k for k, w in weights.items() if w > 0]
        return self.rng.choices(ks, weights=[weights[k] for k in ks])[0] if ks else None

    def evidence(self, t, n=2, townish=False):
        """공개 기록에서 t 에 대한 근거 뽑기 → [(무게, 종류, 관련인물, 날)]. townish=True 면 '시민 같아 보이는' 근거."""
        g = self.g
        out, yday = [], g.day - 1
        if g.public_mafia(t) and g.players[t].alive:
            out.append((9.0, "exposed", t, g.day))
        for d, v, x in g.vote_log:
            if v == t and x and x != t:
                if g.confirmed_town(x):
                    out.append((3.0, "voted_town", x, d))
                elif g.public_mafia(x):
                    out.append((3.0, "voted_mafia", x, d))
        for d, i, x, yes in g.judge_log:
            if i == t and yes and g.confirmed_town(x):
                out.append((3.0, "judged_town", x, d))
            elif i == t and not yes and g.public_mafia(x):
                out.append((3.2, "saved_mafia", x, d))
        seen = set()
        for d, k, a, x, _ in g.talk_log:
            if k == "acc" and a == t and x and x not in seen and x != t:
                seen.add(x)
                if g.confirmed_town(x):
                    out.append((2.4, "accused_town", x, d))
                elif g.public_mafia(x):
                    out.append((2.2, "accused_mafia", x, d))
        yv = [x for d, v, x in g.vote_log if d == yday and v == t]
        if yv and yv[-1] is None:
            out.append((1.3, "abstain", None, yday))
        for p in g.players.values():
            if not p.alive and getattr(p, "_cause", "") == "mafia" and getattr(p, "_died", None) == yday \
                    and any(d == yday and k == "acc" and a == p.id and x == t for d, k, a, x, _ in g.talk_log):
                if p.revealed and p.role in ("경찰", "기자", "영매"):
                    out.append((4.6, "info_acc", p.id, yday))    # 정보 직업이 죽기 전에 의심한 사람
                else:
                    out.append((2.6, "victim_acc", p.id, yday))
            elif not p.alive and p.revealed and p.role == "경찰" and any(c[1] == p.id and c[2] == t and c[3] == "mafia" for c in g.claims):
                out.append((5.5, "police_said", p.id, getattr(p, "_died", yday)))   # 진짜 경찰로 밝혀진 사람이 마피아라 함
        if len(g.accused_today.get(t, ())) >= 3:
            out.append((1.4, "push", None, g.day))
        spoke = sum(1 for m in g.chat if m["w"] == t and m["s"] > g.day_seq and m["k"] == "say")
        if spoke <= 1 and g.now - g.start > 25 and g.phase == "day":
            out.append((1.0, "quiet", None, g.day))
        cl = {c[1] for c in g.claims}
        if t in cl and len(cl) >= 2:
            out.append((2.0, "claim", None, g.day))
        out = [e for e in out if (e[1] in TOWNISH) == townish]
        km = g.kb_weights()
        if km:
            out = [(w_ * km.get(k_, 1.0), k_, v_, d_) for w_, k_, v_, d_ in out]   # 📚 지난 판들 적중률 반영
        lw = LENS.get(self.p.persona, ("", {}))[1]
        recent = {(tt, k) for tm, tt, k, who in g.ev_said if g.now - tm < 70 and who != self.id}
        out = [e for e in out if (t, e[1]) not in recent or e[1] == "exposed"]
        out.sort(key=lambda e: -(e[0] + lw.get(e[1], 0) + self.rng.uniform(0, .6)))
        res, kinds = [], set()
        for e in out:
            if e[1] not in kinds:
                kinds.add(e[1])
                res.append(e)
        return res[:n]

    def ev_weight(self, t):
        """t 에 대한 공개 근거 무게 합 (3초마다 다시 계산)."""
        g = self.g
        k = int(g.now // 3)
        if self._evw[0] != k:
            self._evw = (k, {})
        c = self._evw[1]
        if t not in c:
            c[t] = sum(e[0] for e in self.evidence(t, 4)) - sum(e[0] for e in self.evidence(t, 2, townish=True))
        return c[t]

    def ev_text(self, e):
        g = self.g
        R = EVID_B if g.speech(self.id) == "ban" else EVID_J
        _, k, v, d = e
        w = "어제" if d == g.day - 1 else ("오늘" if d == g.day else f"{d}일에")
        r = g.players[v].role if v else ""
        txt = R[k].format(v=g.name(v) if v else "", r=r, w=w)
        if r and has_batchim(r):
            txt = txt.replace(r + "였", r + "이었")
        txt = fix_josa(txt, [g.name(v)] if v else [])
        return self.me_word(txt)

    def me_word(self, txt):
        """내 이름이 들어간 근거 문장 → '저/나' 로 ('어제 다은님 찍은 게' → '어제 저 찍은 게')."""
        me = self.g.name(self.id)
        ban = self.g.speech(self.id) == "ban"
        for a_, b_ in ((me + "님한테", "저한테"), (me + "님을", "저를"), (me + "님이", "제가"), (me + "님", "저"),
                       (me + "한테", "나한테"), (me + "를", "나를"), (me + "을", "나를"), (me + "가", "내가"), (me + "이", "내가")):
            if a_ in txt:
                txt = txt.replace(a_, b_ if not ban or not b_.startswith("저") else b_.replace("저", "나"))
        return txt

    def case_text(self, t, n=2, townish=False, record=True):
        evs = self.evidence(t, n, townish)
        if not evs:
            return ""
        for e in evs if record else ():
            self.g.ev_said.append((self.g.now, t, e[1], self.id))
        return ". ".join(self.ev_text(e) for e in evs)

    def count_text(self):
        """전략가: 남은 인원·마피아 편 최대 수 → 오늘 틀리면 얼마나 위험한지."""
        g = self.g
        ban = g.speech(self.id) == "ban"
        alive = len(g.alive_list())
        total_m = sum(1 for o in g.players.values() if o.role in MAFIA_TEAM)
        known_dead = sum(1 for o in g.players.values() if not o.alive and o.revealed and o.role in MAFIA_TEAM)
        m = total_m - known_dead
        if m <= 0 or alive < 4:
            return ""
        risk = (alive - 1) <= 2 * m
        if ban:
            return f"지금 {alive}명 남았고 마피아 편은 많아야 {m}명이야. " + ("오늘 틀리면 진짜 끝날 수도 있어" if risk else "아직 한 번은 틀려도 되지만 표는 모으자")
        return f"지금 {alive}명 남았고 마피아 편은 많아야 {m}명이에요. " + ("오늘 틀리면 진짜 위험해요" if risk else "아직 여유는 있지만 표는 모아요")

    def count_case(self):
        r = self.count_text()
        if r:
            self.g.ai_line(self.id, "count_case", r_=r)

    def summary_text(self):
        """정리: 확정된 사람 빼고 → 의심 많이 받은 사람 → 내 결론(+근거)."""
        g = self.g
        ban = g.speech(self.id) == "ban"
        nm = lambda i: g.name(i) + ("" if ban else "님")
        parts = []
        ct = [o for o in g.alive_list() if g.confirmed_town(o.id) and o.id != self.id]
        if ct:
            parts.append(", ".join(f"{nm(o.id)} {o.role}" for o in ct[:2]) + " 확정이니까 빼고")
        cnt = {}
        for a, ts in g.accused_today.items():
            for x in ts:
                if g.fair(x) and x != self.id:
                    cnt[x] = cnt.get(x, 0) + 1
        hot = sorted(cnt, key=lambda x: -cnt[x])[:2]
        if hot:
            parts.append("·".join(nm(h) for h in hot) + (" 얘기가 제일 많이 나왔어" if ban else " 얘기가 제일 많이 나왔어요"))
        pm = [o.id for o in g.alive_list() if g.public_mafia(o.id) and o.id != self.id]
        t = pm[0] if pm else self.top()
        if t is not None and g.fair(t):
            e = self.evidence(t, 1)
            mine = (f"난 {nm(t)} 쪽" if ban else f"전 {nm(t)} 쪽이에요") + (". " + self.ev_text(e[0]) if e else "")
            parts.append(mine)
        if len(parts) < 2:
            return ""
        if ct and len(parts) == 2:
            head = parts[0][:-1] + "면, "                      # '○○ 군인 확정이니까 빼면, 전 △△님 쪽이에요'
        else:
            head = ", ".join(parts[:-1]) + ". "
        return fix_josa(head + parts[-1], [g.name(o.id) for o in g.players.values()])

    def has_lead(self):
        """의심 가는 사람이 분명히 있나 (기권하지 않을 만큼)."""
        t = self.top()
        if t is None or not self.g.fair(t):
            return False
        return self.mafia_side or self.conf(t) >= .8 or bool(self.evidence(t, 1))

    def endgame(self):
        """결정적 순간 한마디: 누가 마피아인지 + 근거 + 투표 선언."""
        g = self.g
        pm = [o.id for o in g.alive_list() if g.public_mafia(o.id) and o.id != self.id]
        t = pm[0] if pm else self.top()
        if t is None or not g.fair(t) or (self.mafia_side and t in self.team()):
            return
        r = self.case_text(t, 2) or ("의심이 제일 많이 모였잖아" if g.speech(self.id) == "ban" else "의심이 제일 많이 모였잖아요")
        self.llm_vote = (g.day, t)
        g.ai_line(self.id, "endgame", x=t, r_=r)

    def summarize(self):
        g = self.g
        r = self.summary_text()
        if r:
            g.ai_line(self.id, "summarize", r_=r)

    def propose(self):
        g = self.g
        pm = [o.id for o in g.alive_list() if g.public_mafia(o.id) and o.id != self.id]
        t = pm[0] if pm else self.top()
        if t is None or not g.fair(t) or (self.mafia_side and t in self.team() and not pm):
            return
        if not self.mafia_side and self.conf(t) < .8:
            return
        r = self.case_text(t, 1)
        if not r:
            n = sum(1 for a, ts in g.accused_today.items() if t in ts)
            if n < 2:
                return
            r = "의심 제일 많이 받았잖아" if g.speech(self.id) == "ban" else "의심이 제일 많이 모였어요"
        g.ai_line(self.id, "propose_vote", x=t, r_=r)

    def reason(self, t):
        """t 를 의심하는 이유 한 마디 — 추리 수준(skill)에 따라 근거의 종류가 다름."""
        g = self.g
        if self.style["skill"] >= 2 or self.rng.random() < .5:
            evs = self.evidence(t, 1)
            if evs:
                return self.ev_text(evs[0])
        R = REASON_B if g.speech(self.id) == "ban" else REASON_J
        sk = self.style["skill"]
        votes = [x for d, v, x in g.vote_log if v == t and d == g.day - 1 and x]
        if sk >= 3 and votes:
            return self.me_word(fix_josa(R["vote"].format(v=g.name(votes[-1])), [g.name(votes[-1])]))
        if sk >= 3 and any(cl[0] == t for cl in g.claims):
            return R["claim"]
        if sk >= 2:
            pushed = len(g.accused_today.get(t, ()))
            spoke = sum(1 for m in g.chat if m["w"] == t and m["s"] > g.day_seq and m["k"] == "say")
            if pushed >= 2:
                return R["push"]
            if spoke <= 1:
                return R["quiet"]
            return R["shift"]
        return R[self.rng.choice(["feel", "feel2"])]

    def follow_answer(self, caller, text, q, delay):
        """꼬리 질문(왜? / 둘 중엔? / 근거 약한데? / 그래도 한 명?)에 맞게 답하기."""
        g = self.g
        it, y, z = q.get("intent"), q.get("y"), q.get("z")
        say = lambda intent, **kw: g.schedule(delay, lambda: self.p.alive and g.ai_line(self.id, intent, x=caller,
                                                                                      q=text, **kw))
        if it == "fu_dig_c" and y:                       # 왜 Y는 믿어? → 믿는 이유
            say("ans_clear", y=y)
            return True
        if it == "fu_dig" and y:                         # 왜 Y야? → 이유
            say("ans_reason", y=y, r_=self.reason(y))
            return True
        if it == "fu_narrow" and y and z:                # Y랑 Z 중엔? → 하나 고름
            pick = max((y, z), key=lambda o: self.sus.get(o, 0) + self.rng.uniform(0, .4)
                       if not self.mafia_side else (o not in self.team()) + self.rng.uniform(0, .5))
            say("ans_about_yes", y=pick)
            return True
        if it in ("fu_dig_v", "fu_challenge_v", "fu_press"):   # 그래도 한 명? / 모른다는 게 수상 → 이름 대거나 버팀
            t = self.top()
            if t and (self.rng.random() < .55 or self.style["answer"].get("plain", 0) >= 4):
                say("ans_plain")
            else:
                say("ans_stuck")
            return True
        if it == "fu_challenge":                         # 근거 약하지 않아? → 고집 or 물러섬
            st = self.style.get("stubborn", .4)
            say("ans_hold" if self.rng.random() < st else "ans_concede")
            return True
        if it == "fu_bridge" and y:                      # (나를 끌어들임) Y 어때?
            yes = (y not in self.team()) if self.mafia_side else self.conf(y) >= 1.0
            say("ans_about_yes" if yes else "ans_about_no", y=y)
            return True
        return False

    def answer_kind(self, caller, text):
        """질문받았을 때 어떻게 답할지 (성격별): 이름만 / 이유까지 / 모르겠다 / 되묻기 / 돌리기."""
        w = dict(self.style["answer"])
        t = self.top()
        if t is None or (not self.mafia_side and self.conf(t) < .6):
            w["plain"] = w.get("plain", 0) * .3
            w["reason"] = w.get("reason", 0) * .3
            w["vague"] = w.get("vague", 0) + 3
        if caller in self.g.accused_today.get(self.id, set()) or self.sus.get(caller, 0) > 1:
            w["deflect"] = w.get("deflect", 0) + 2       # 날 의심하는 사람 질문엔 잘 안 넘어감
        if t is not None and self.evidence(t, 1):
            w["reason"] = w.get("reason", 0) + w.get("plain", 0) * .6 + 1   # 근거가 있으면 이유까지 말함
            w["plain"] = w.get("plain", 0) * .4
        kind = self.wpick(w) or "plain"
        kw = {}
        if kind in ("plain", "reason") and t is None:
            kind = "vague"
        if kind == "reason":
            kw["r_"] = self.reason(t)
        if kind == "deflect":
            others = [o for o in self.others() if o != caller and self.g.players[o].alive]
            if not others:
                kind = "vague"
            else:
                kw["z"] = max(others, key=lambda o: self.sus.get(o, 0) + self.rng.uniform(0, .5))
        return "ans_" + kind, kw

    def on_answered(self, who, text, q):
        """내가 물은 질문에 답이 옴 → 내 대화 방식대로 다음 수."""
        g = self.g
        st = self.style
        if g.phase not in ("day", "vote") or not self.p.alive:
            return
        if CLAIM_RE.search(text):
            return                                          # 경찰 주장 같은 큰 말은 따로 반응함
        names = [n for n in g.mentions(text, who) if n != self.id and g.players[n].alive]
        kind = classify_answer(text, names, self.p.name)
        if kind != "askback" and name_re(self.p.name).search(text) and not names:
            self._follow("defend", who, q)                   # 물어봤더니 나를 지목 → '왜 저요?'
            return
        y = names[0] if names else None
        if self.rng.random() > st["follow"] or q["depth"] >= st["depth"]:
            # 더 안 파고듦: 가끔 '아 ㅇㅋ' 하거나 내 생각만 말하고 끝
            k = self.rng.random()
            if kind == "askback":
                self._follow("fu_share", who, q)
            elif k < .35:
                self._follow("fu_ack", who, q)
            return
        m = dict(st["moves"])
        if kind == "vague":
            m = {k_: v for k_, v in m.items() if k_ in ("dig", "narrow", "challenge", "share", "bridge", "pivot", "ack", "drop")}
        elif kind == "named":
            m.pop("narrow", None)
            if self.mafia_side and y in self.team():
                m = dict(disagree=4, pivot=2, drop=2)       # 동료가 지목되면 슬쩍 반대하거나 화제 전환
            else:
                agree = self.score(y) > 0 if self.mafia_side else self.conf(y) >= 1.0
                m["agree" if agree else "disagree"] = 1.0 + m.pop("share", 0) * .6   # 맞장구는 양념, 성격대로 파고들기가 주
                if not agree and self.case_text(y, 1, townish=True):
                    m["rebut"] = 2.5
                elif agree and self.case_text(y, 1):
                    m["case"] = 1.5

        elif kind == "cleared":
            sus_y = (y not in self.team()) if self.mafia_side else self.conf(y) >= 1.0
            m = dict(dig_c=m.get("dig", 1) + m.get("challenge", 0) * .5, ack=m.get("ack", 1),
                     **({"counter_c": 2} if sus_y else {"agree_c": 1.5}), drop=m.get("drop", 1))
        elif kind == "askback":
            m = dict(share=6)
        elif kind == "deflect":
            m = dict(press=m.get("challenge", 1) + 2, pivot=2, drop=1)
        else:
            m = dict(ack=2, drop=3, pivot=1)
        move = self.wpick(m) or "drop"
        if move == "drop":
            return
        if move in ("rebut", "case"):
            if move == "rebut":
                r = self.case_text(y, 1, townish=True)
                g.schedule(self.rng.uniform(1.5, 3.0), lambda: g.phase in ("day", "vote") and self.p.alive
                           and g.ai_line(self.id, "rebut", x=who, y=y, r_=r, q=text))
            else:
                r = self.case_text(y, 2)
                g.schedule(self.rng.uniform(1.5, 3.0), lambda: g.phase in ("day", "vote") and self.p.alive
                           and g.ai_line(self.id, "reason_case", x=y, r_=r))
            return
        if move == "pivot":
            self._pivot(who, q)
            return
        intent = {"dig": "fu_dig" if kind == "named" else "fu_dig_v",
                  "challenge": "fu_challenge" if kind == "named" else "fu_challenge_v",
                  "narrow": "fu_narrow", "share": "fu_share", "bridge": "fu_bridge", "agree": "fu_agree",
                  "disagree": "fu_disagree", "press": "fu_press", "ack": "fu_ack",
                  "dig_c": "fu_dig_c", "counter_c": "fu_counter_c", "agree_c": "fu_agree_c"}[move]
        z = None
        if intent == "fu_narrow":
            cands = sorted([o for o in self.others() if o != who and g.players[o].alive],
                           key=lambda o: -(self.sus.get(o, 0) + self.rng.uniform(0, .6)))[:2]
            if len(cands) < 2:
                intent = "fu_dig_v"
            else:
                y, z = cands
        if intent == "fu_bridge":
            pool = [o for o in self.others() if o not in (who, y) and g.players[o].alive]
            hum = [o for o in pool if not g.players[o].ai and g.pester_ok(o)]
            if not pool:
                intent = "fu_ack"
            else:
                z = self.rng.choice(hum if hum and self.rng.random() < .5 else pool)
        if intent == "fu_share" and self.top() is None:
            intent = "fu_ack"
        self._follow(intent, who, q, y=y, z=z)

    def _follow(self, intent, who, q, y=None, z=None):
        g = self.g
        asks = intent in ("fu_dig_c", "fu_dig", "fu_dig_v", "fu_narrow", "fu_challenge", "fu_challenge_v", "fu_press", "fu_bridge",
                          "defend")
        keep = 3 if asks else (2 if intent in ("fu_share", "fu_agree", "fu_disagree") else 1)
        if asks:
            g.next_depth[self.id] = q["depth"] + 1              # 이 질문은 같은 줄기의 다음 꼬리
        delay = self.rng.uniform(1.3, 3.0) if self.style["follow"] > .5 else self.rng.uniform(2.2, 4.5)
        seq0 = g.seq

        def go():
            if g.phase not in ("day", "vote") or not self.p.alive:
                return
            moved = sum(1 for m in g.chat if m["s"] > seq0 and m["k"] == "say" and m["w"] not in (self.id, who))
            if moved >= keep:
                return                                      # 그새 대화가 딴 데로 넘어감 → 접음
            g.ai_line(self.id, intent, x=z if intent == "fu_bridge" else who, q=q.get("ans") or q["q"], y=y, z=z)
        g.schedule(delay, go)

    def _pivot(self, who, q):
        """다른 사람에게 다른 질문으로 화제 전환."""
        g = self.g
        intent, x = self.ask_pick(exclude=(who,))
        if x is None:
            return
        y = self.pick_y
        g.schedule(self.rng.uniform(2.0, 4.0), lambda: g.phase in ("day", "vote") and self.p.alive
                   and g.ai_line(self.id, intent, x=x, y=y))

    def on_chime(self, who, text, q):
        """옆에서 듣다가 끼어들기: 지목된 사람에 대해 동의·반대, 아니면 '나도 궁금'."""
        g = self.g
        names = [n for n in g.mentions(text, who) if n not in (self.id, q["a"]) and g.fair(n)]
        if names and classify_answer(text, names, "") == "named":
            y = names[0]
            if self.mafia_side:
                agree = y not in self.team() and self.rng.random() < .6
            else:
                agree = self.conf(y) >= 1.0
            intent = "fu_agree" if agree else "fu_disagree"
            g.schedule(self.rng.uniform(2.0, 3.5), lambda: g.phase in ("day", "vote") and self.p.alive
                       and g.ai_line(self.id, intent, x=who, y=y, q=text))
        elif classify_answer(text, names, "") in ("vague", "deflect") and self.rng.random() < .5:
            g.schedule(self.rng.uniform(2.0, 3.5), lambda: g.phase in ("day", "vote") and self.p.alive
                       and g.ai_line(self.id, "fu_share", x=who, q=text))

    def ask_pick(self, exclude=()):
        """무슨 질문을 누구에게 할지 (성격별 질문 취향 + 지금 가능한 질문)."""
        g = self.g
        others = [o for o in self.others() if o not in exclude and g.players[o].alive]
        if not others:
            return "ask_who", None
        spoke = {o: sum(1 for m in g.chat if m["w"] == o and m["s"] > g.day_seq and m["k"] == "say") for o in others}
        opts = {}
        voted = {v: x for d, v, x in g.vote_log if d == g.day - 1 and x and v in others and x != v and x != self.id}
        if voted:
            opts["ask_vote"] = list(voted)
        if g.claims:
            opts["ask_claim"] = others
        quiet = [o for o in others if spoke[o] <= 1 and (g.players[o].ai or g.pester_ok(o))]
        if quiet and g.now - g.start > 25:
            opts["ask_silent"] = quiet
        accused = [t for a, ts in g.accused_today.items() for t in ts if g.fair(t) and t != self.id]
        if accused or self.top():
            opts["ask_about"] = others
        opts["ask_who"] = [o for o in others if g.players[o].ai or g.pester_ok(o)] or others
        w = {k: self.style["ask"].get(k.split("_")[1], .5) for k in opts}
        kind = self.wpick(w)
        x = self.rng.choice(opts[kind])
        self.pick_y = None
        if kind == "ask_vote":
            self.pick_y = voted[x] if x in voted else None
            if self.pick_y is None:
                kind = "ask_who"
        elif kind == "ask_claim":
            cl = [c for c in g.claims if c[1] != x and g.players[c[1]].alive]
            if not cl:
                kind = "ask_who"
            else:
                self.pick_y = cl[-1][1]
        elif kind == "ask_about":
            tp = self.top()
            cands = [t for t in accused if t not in (x, self.id)] or ([tp] if tp and tp != x and g.fair(tp) else [])
            if not cands:
                kind = "ask_who"
            else:
                self.pick_y = self.rng.choice(cands)
        return kind, x

    # ---------------------------------------------------------- 💣 폭탄
    def on_bomb_got(self, giver):
        g = self.g
        self.bomb_tgt, self.bomb_tgt_until = None, 0
        self.bomb_wait = g.now + self.rng.uniform(1, 3)          # 1~3초 망설임
        self.fled = set()
        g.ai_line(self.id, "ev_got", wait=1.5, q="폭탄을 받음" + (f" ({g.name(giver)}에게서)" if giver else ""))

    def _pick_bomb_target(self, exclude=()):
        g = self.g
        cands = [c for c in g.bomb_targets(self.id) if c not in exclude]
        if not cands:
            return None
        def w(c):
            x = .6 + max(0, self.sus.get(c, 0)) + (.8 if self.level(c) >= 1 else 0)
            if self.mafia_side and c in self.team():
                x *= .15                                          # 동료한텐 잘 안 줌 (단서가 되게)
            x *= 1 / (1 + g.dist(self.id, c) / 400)              # 가까운 쪽이 편함
            return x
        return self.rng.choices(cands, weights=[w(c) for c in cands])[0]

    def bomb_step(self, now):
        """폭탄을 든 AI: 대상을 정해 걸어가고(필요하면 달리고) 붙으면 건넴. 너무 도망 다니면 대상 바꿈."""
        g = self.g
        if now < getattr(self, "bomb_wait", 0):
            return
        t = getattr(self, "bomb_tgt", None)
        if t is None or t not in g.bomb_targets(self.id) or now > self.bomb_tgt_until:
            t = self._pick_bomb_target(exclude=(t,) if t else ())
            self.bomb_tgt = t
            patience = {"하린": 14, "서연": 12, "지훈": 7, "도윤": 9}.get(self.p.persona, 10)
            self.bomb_tgt_until = now + patience * self.rng.uniform(.7, 1.2)
        if t is None:
            return
        g.ai_moves[self.id] = ("chase", t, now + 1)
        if g.dist(self.id, t) <= g.reach and now - g.bomb["got"] >= 1.5:
            g.bomb_pass(self.id, t, slack=1.0)

    def bomb_near(self, holder, now):
        """폭탄 든 사람이 가까이 오면: 도망 / 버팀 / 일부러 다가감 (성격별)."""
        g = self.g
        if self.id in g.jailed:
            return
        d = g.dist(self.id, holder)
        mv = BOMB_MOVE.get(self.p.persona, "flee")
        if d < g.reach * 3:
            if mv == "flee":
                g.ai_moves[self.id] = ("flee", holder, now + 1.5)
                key = (g.bomb_n, holder)
                fl = getattr(self, "fled_said", set())
                if key not in fl and self.rng.random() < .6:
                    fl.add(key)
                    self.fled_said = fl
                    g.ai_line(self.id, "ev_flee", x=holder, wait=1.5, q=f"폭탄 든 {g.name(holder)}이(가) 다가옴")
            elif mv == "approach" and self.rng.random() < .02:
                g.ai_moves[self.id] = ("approach", holder, now + 1.2)
        elif self.id in g.ai_moves and g.ai_moves[self.id][0] in ("flee", "approach") and now > g.ai_moves[self.id][2]:
            g.ai_moves.pop(self.id, None)

    def respond(self, who, text):
        """감독이 고른 사람: 방금 말에 맞게 받기."""
        g = self.g
        names = [n for n in g.mentions(text, who) if n != self.id and g.players[n].alive]
        if name_re(self.p.name).search(text):
            self.on_called(who, text, delay=.3)
            return
        acc = any(w in text for w in ACCUSE_W) and not opinion_question(text)
        names = [n for n in names if g.fair(n)] if acc else names
        if names and acc:                                # 누가 누구를 의심함 → 동의·반대·이유 묻기
            y = names[0]
            if self.mafia_side:
                yes = y not in self.team()
            else:
                yes = self.conf(y) >= 1.0 or (self.sus.get(y, 0) > .5 and self.rng.random() < .5)
            if not yes:
                r = self.case_text(y, 1, townish=True)
                if r and self.rng.random() < .7:
                    g.ai_line(self.id, "rebut", x=who, y=y, r_=r, q=text)   # 근거로 반박
                    return
            elif self.rng.random() < .35:
                r = self.case_text(y, 1)
                if r:
                    g.ai_line(self.id, "reason_case", x=y, r_=r)            # 동의 + 내 근거 보탬
                    return
            k = self.rng.random()
            if k < .3:
                g.ai_line(self.id, "fu_dig", x=who, y=y, q=text)
            else:
                g.ai_line(self.id, "fu_agree" if yes else "fu_disagree", x=who, y=y, q=text)
            return
        if "?" in text and not names:                    # '다들 어때?' 같은 열린 질문
            kind, kw = self.answer_kind(who, text)
            g.ai_line(self.id, kind, x=who, q=text, **kw)
            return
        self._day_line(False)

    def _seduce(self):
        g = self.g
        c = g.targets(self.id)
        if g.phase != "day" or not c:
            return
        claimed = [t for t in c if any(cl[1] == t for cl in g.claims)]
        t = claimed[0] if claimed else max(c, key=lambda x: (self.truth.get(x) in ("경찰", "의사"), self.rng.random()))
        g.seduce(self.id, t)

    def on_vote(self):
        """확신 있는 AI 는 먼저, 고민하던 AI 는 막판에. 한 명씩 이유를 말하며 투표 → 사람 표가 결정타가 될 수 있게."""
        g = self.g
        dur = g._dur("vote")
        bs = sorted([b for b in g._live_brains() if b.id not in g.jailed],
                    key=lambda b: -(b.lean()[1] + (hash((b.id, g.day, "o")) % 60) / 100))   # 대체로 확신 순, 꽤 섞임
        rank = bs.index(self) if self in bs else 0
        at = 3 + rank * max(1.5, (dur - 9) / max(1, len(bs))) + self.rng.uniform(0, 1.2)
        at = min(at, dur - 3)
        if g.stylist:
            g.schedule(max(1.5, at - 3.5),
                       lambda: g.phase == "vote" and self.p.alive and self.id not in g.votes
                       and g.decide(self.id, "vote_decide", cands=g.targets(self.id), fallback=self._cast, wait=8))
            g.schedule(dur - 2.5, lambda: g.phase == "vote" and self.id not in g.votes and self._cast())
        else:
            g.schedule(at, self._cast)

    def lean(self):
        """지금 투표하면 누구 + 얼마나 확신 (0~1)."""
        g = self.g
        lv = self.llm_vote
        if lv and lv[0] == g.day and lv[1] not in ("abstain", None) and g.fair(lv[1]):
            return lv[1], .8
        cs = [c for c in self.others() if g.fair(c) and not (self.mafia_side and c in self.team())]
        if not cs:
            return None, 0
        sc = sorted(((self.score(c), c) for c in cs), reverse=True)
        if self.mafia_side:                                 # 티 안 나게: 시민 AI 처럼 확신이 들쭉날쭉
            return sc[0][1], .3 + (hash((self.id, g.day)) % 40) / 100
        gap = sc[0][0] - (sc[1][0] if len(sc) > 1 else 0)
        sure = max(0, min(1, gap / 1.6 + (.2 if self.conf(sc[0][1]) >= 1 else 0)))
        return sc[0][1], sure

    def _cast(self):
        g = self.g
        if g.phase != "vote" or not self.p.alive or self.id in g.votes:
            return
        lv = self.llm_vote                                  # 토론 중에 말한 투표 의향이 있으면 그대로
        if lv and lv[0] == g.day:
            if lv[1] == "abstain":
                g.vote(self.id, None)
                return
            if lv[1] in g.targets(self.id) and g.fair(lv[1]) and not (self.mafia_side and lv[1] in self.team()):
                g.vote(self.id, lv[1])
                return
        t = self.top()
        sc = self.score(t) if t else -999
        if t is not None and not self.mafia_side and self.conf(t) < 1.3:
            # 확신 없음 → 가끔 기권 (결정적 순간·근거가 있으면 안 함), 아니면 내 의심(sus)대로
            ab = 0 if (g.critical() or self.evidence(t, 1)) else {1: .35, 2: .3, 3: .2, 4: .15, 5: .1, 6: .05, 7: .02}[g.diff]
            if self.rng.random() < ab:
                g.vote(self.id, None)
                if self.rng.random() < .25:
                    g.ai_line(self.id, "quiet")
                return
            own = [c for c in self.others() if (self.truth.get(c) not in ("town?",) and self.truth.get(c) not in ROLE_INFO
                   or self.truth.get(c) in MAFIA_TEAM) and g.fair(c)]
            t = max(own or [c for c in self.others() if g.fair(c)] or [None], key=lambda c: -9 if c is None else self.sus.get(c, 0) + self.rng.uniform(0, .8))
        elif self.mafia_side and t is not None:
            tally = {}
            for v_, x_ in g.votes.items():
                if x_ and x_ not in self.team() and g.fair(x_):
                    tally[x_] = tally.get(x_, 0) + 1
            lp = [x_ for b_, (x_, *_r) in g.lean_pub.items() if x_ and x_ not in self.team() and b_ != self.id and g.fair(x_)]
            for x_ in lp:
                tally[x_] = tally.get(x_, 0) + .5
            if tally and self.rng.random() < .8:             # 묻어가기: 이미 표·의향이 몰린 시민 쪽으로
                t = max(tally, key=lambda x_: tally[x_] + self.rng.uniform(0, .3))
            elif g.heat[t] < 1.0:
                t = self.rng.choice([c for c in self.others() if c not in self.team() and g.fair(c)] or [t])
        if t is None or sc < -500 or not g.fair(t):
            g.vote(self.id, None)
            return
        g.vote(self.id, t)
        if self.rng.random() < .2:
            g.ai_line(self.id, "vote", x=t)

    # 듣기
    def on_accuse(self, accuser, targets):
        g = self.g
        if accuser == self.id:
            return
        for t in targets:
            if t == self.id:
                self.sus[accuser] = self.sus.get(accuser, 0) + (.4 if self.mafia_side else .8)
                if g.now - self.last_defend > 8 and g.phase in ("day", "vote", "judge") and self.rng.random() < .85:
                    self.last_defend = g.now
                    if g.stylist and not g.players[accuser].ai:
                        continue                              # 사람이 부른 건 on_called 가 맥락 있게 대답
                    self._say(self.rng.uniform(2.0, 4.0), "defend", x=accuser)
            elif t in self.sus:
                self.sus[t] += .3 * self.trust
                if self.truth.get(t) and self.truth[t] not in MAFIA_TEAM and not self.mafia_side:
                    self.sus[accuser] = self.sus.get(accuser, 0) + .7   # 확실한 시민을 몰면 수상

    def on_self_defense(self, speaker, text):
        """나에게 의심받던 사람이 해명함 → 근거가 있으면 의심을 낮추고 말로 반응."""
        g = self.g
        if speaker == self.id or speaker not in g.accused_today.get(self.id, set()):
            return
        reasoned = len(text) >= 12 or any(w in text for w in ("어제", "투표", "아까", "왜냐", "경찰", "봤", "찍었"))
        if not self.mafia_side:
            self.sus[speaker] = self.sus.get(speaker, 0) - (.4 if reasoned else .1) * (.5 + self.trust)
        if self.rng.random() < .6 and g.phase in ("day", "vote"):
            keep = self.mafia_side or self.truth.get(speaker) in MAFIA_TEAM or self.conf(speaker) > 2.2 or not reasoned
            self._say(self.rng.uniform(1.5, 3.0), "press" if keep else "accept", x=speaker)

    def on_defend(self, speaker, targets):
        if speaker == self.id:
            return
        for t in targets:
            if t in self.sus:
                self.sus[t] -= .2 * self.trust

    def on_claim(self, claimer, target, kind):
        g = self.g
        if claimer == self.id:
            return
        if self.role == "경찰" and not self.mafia_side:
            self.truth[claimer] = "마피아"         # 경찰은 한 명뿐 → 가짜
            self.sus[claimer] = self.sus.get(claimer, 0) + 10
            if g.phase in ("day", "vote"):
                self.revealed_claim = True
                self._say(self.rng.uniform(2, 5), "counter", x=claimer)
            return
        if self.mafia_side:
            return
        rivals = [c for c in g.claims if c[1] != claimer]
        w = self.trust * (.5 if rivals else 1)
        if target and kind == "mafia":
            self.sus[target] = self.sus.get(target, 0) + 3 * w
        elif target and kind == "clear":
            self.sus[target] = self.sus.get(target, 0) - 2 * w
        self.sus[claimer] = self.sus.get(claimer, 0) - w + (1.5 if rivals else 0)

    def on_vote_cast(self, voter, target):
        if voter == self.id or not target:
            return
        r = self.truth.get(target)
        if r and r not in MAFIA_TEAM and not self.mafia_side:
            self.sus[voter] = self.sus.get(voter, 0) + .6
        if target == self.id:
            self.sus[voter] = self.sus.get(voter, 0) + .3

    def on_death(self, pid, why):
        g = self.g
        p = g.players[pid]
        if g.reveal_on_death:
            self.on_public_role(pid)
            if why == "vote" and not self.mafia_side:
                bad = p.role not in MAFIA_TEAM
                for a, ts in g.accused_today.items():
                    if pid in ts and a in self.sus:
                        self.sus[a] += .8 if bad else -.6
        if why == "mafia" and not self.mafia_side:
            # 죽은 사람이 의심하던 사람은 덜 수상 (마피아가 죽였을 리 없으니까는 아니고, 단순 노이즈)
            for t in g.accused_today.get(pid, ()):
                if t in self.sus:
                    self.sus[t] += .2

    def react_news(self, kind, pid, first=True):
        """공지 내용을 바로 짚고 후보를 좁힘. 코드가 공개 기록으로 추리 문장을 만들고, Claude 는 말투만."""
        g = self.g
        r, x = self.news_text(kind, pid, first)
        if not r:
            return
        if self.mafia_side and x is not None and x in self.team():
            x = None
        what = {"killed": "밤사이 사망", "executed": "처형", "scoop": "기자 특종", "soldier": "군인 버팀", "saved": "의사 치료",
                "hr": "인사발령(마피아 편 인사팀이 공개)", "revived": "성직자 부활",
                "whisper_sus": "유령의 속삭임(의심, 죽은 마피아의 거짓일 수도)",
                "whisper_safe": "유령의 속삭임(믿어도 됨, 죽은 마피아의 거짓일 수도)"}[kind]
        p = g.players[pid]
        q = f"{what}: {p.name}" + (f" = {p.role}" if p.revealed else "")
        g.ai_line(self.id, "news", x=x, d=pid, r_=r, q=q)

    def news_text(self, kind, pid, first=True):
        g = self.g
        ban = g.speech(self.id) == "ban"
        nm = lambda i: g.name(i) + ("" if ban else "님")
        yo = (lambda s: s) if ban else (lambda s: s + "요")
        p = g.players[pid]
        role = p.role if p.revealed else ""
        rr = (role + ("이었" if has_batchim(role) else "였")) if role else ""
        cands = [c for c in g.open_cands(self.id) if not (self.mafia_side and c in self.team())]
        narrow = (("이제 후보는 " + "·".join(nm(c) for c in cands[:5]) + (" 정도" if ban else " 정도예요"))
                  if 1 < len(cands) <= 5 else (f"확정 안 된 사람 {len(cands)}명 남았" + ("어" if ban else "어요")) if cands else "")
        parts, x = [], None
        if kind == "killed" and role in MAFIA_TEAM:
            parts.append(f"{nm(pid)} {rr}" + ("네? 마피아가 자기 편을 죽였네" if ban else "네요? 마피아가 자기 편을 죽였네요"))
        elif kind == "killed":
            parts.append(f"{nm(pid)} {rr}" + ("네" if ban else "네요") if role else f"{nm(pid)} 당했네" + ("" if ban else "요"))
            claim = [c for c in g.claims if c[1] == pid]
            acc = [xx for d, k, a, xx, _ in g.talk_log if k == "acc" and a == pid and xx and g.fair(xx) and xx != self.id]
            votes = [xx for d, v, xx in g.vote_log if v == pid and xx and g.fair(xx) and xx != self.id]
            if role == "경찰" and claim:
                c = claim[-1]
                if c[3] == "mafia" and g.fair(c[2]):
                    x = c[2]
                    parts.append(f"진짜 경찰이었으니까 {nm(x)} 마피아라고 한 거 맞는 거" + ("야" if ban else "예요"))
            if x is None and acc:
                x = acc[-1]
                parts.append(f"어제 {nm(pid)}" + ("가 " if ban else "이 ") + f"{nm(x)} 의심하던 중이었" + ("잖아" if ban else "잖아요"))
            elif x is None and votes:
                x = votes[-1]
                parts.append(f"{nm(pid)}" + ("가 " if ban else "이 ") + f"{nm(x)} 찍었었" + ("지" if ban else "죠") + ". 입막음일 수도")
        elif kind == "executed":
            if role in MAFIA_TEAM:
                parts.append(f"{nm(pid)} {role} 맞았" + ("네" if ban else "네요") + ". 하나 잡았" + ("다" if ban else "어요"))
                sv = [i for d, i, t, y in g.judge_log if t == pid and not y and g.fair(i) and i != self.id]
                if sv:
                    x = sv[0]
                    parts.append(f"근데 처형 반대했던 {nm(x)} 좀 걸" + ("려" if ban else "려요"))
            elif role:
                parts.append(f"{nm(pid)} {rr}" + ("네…" if ban else "네요…") + (" 시민 하나 날렸" + ("다" if ban else "어요")))
                acc = [a for d, k, a, xx, _ in g.talk_log if k == "acc" and xx == pid and g.fair(a) and a != self.id]
                vs = [v for d, v, xx in g.vote_log if xx == pid and d == g.day and g.fair(v) and v != self.id]
                pick = (acc[:1] or vs[:1])
                if pick:
                    x = pick[0]
                    parts.append(f"제일 먼저 몬 {nm(x)} 다시 봐야" + (" 돼" if ban else " 해요"))
        elif kind == "scoop":
            parts.append(f"{nm(pid)} {role} 확정이니까 빼" + ("자" if ban else "요"))
        elif kind == "hr":
            if role in MAFIA_TEAM:
                parts.append(f"{nm(pid)} {role}" + ("래! 바로 가자" if ban else "래요! 바로 가죠"))
                x = pid
            else:
                parts.append(f"인사팀이 {nm(pid)} 직업을 깠" + ("네. 인사팀은 마피아 편이니까 " if ban else "네요. 인사팀은 마피아 편이니까 ")
                             + nm(pid) + (" 오늘 밤 노려질 거야" if ban else " 오늘 밤 노려질 거예요"))
        elif kind == "revived":
            if role in MAFIA_TEAM:
                parts.append(f"{nm(pid)} 돌아왔는데 {role}" + ("잖아?! 다시 보내자" if ban else "잖아요?! 다시 보내요"))
                x = pid
            else:
                parts.append(f"{nm(pid)} 돌아왔" + ("다!" if ban else "네요!") + (f" {rr}으니까 든든하" + ("다" if ban else "네요") if role else ""))
        elif kind in ("whisper_sus", "whisper_safe"):
            sus = kind == "whisper_sus"
            dead_maf = any(not o.alive and o.role in MAFIA_TEAM and o.revealed for o in g.players.values())
            if pid == self.id:
                parts.append(("뭐야 유령이 나를 찍었어? 죽은 마피아가 장난치는 거야" if ban else "유령이 저를요? 죽은 마피아가 장난치는 거예요")
                             if sus else ("유령도 나 믿는대" if ban else "유령도 저 믿는다네요"))
            elif sus and self.style["skill"] >= 2 and self.rng.random() < .5:
                parts.append(f"속삭임이 {nm(pid)} 가리키" + ("네. 근데 죽은 마피아 거짓말일 수도 있으니 참고만 하자" if ban
                                                         else "네요. 근데 죽은 마피아 거짓말일 수도 있으니 참고만 해요"))
                x = pid if self.sus.get(pid, 0) > .8 else None
            elif sus:
                parts.append(f"유령이 {nm(pid)} 보래" + ("! 뭔가 아는 거 아냐?" if ban else "요! 뭔가 아는 거 아닐까요?"))
                x = pid
            else:
                parts.append(f"유령이 {nm(pid)}" + (" 믿으래. " if ban else " 믿으래요. ") +
                             (("죽은 쪽에 마피아도 있으니 반만 믿자" if ban else "죽은 쪽에 마피아도 있으니 반만 믿어요") if dead_maf else
                              ("일단 후순위로 두자" if ban else "일단 후순위로 둘게요")))
        elif kind == "soldier":
            parts.append(f"{nm(pid)} 군인 확정" + ("" if ban else "이네요") + (". 마피아가 노렸다는 건 위협적이었단 거" + ("지" if ban else "죠")))
            acc = [xx for d, k, a, xx, _ in g.talk_log if k == "acc" and a == pid and xx and g.fair(xx) and xx != self.id]
            if acc:
                x = acc[-1]
                parts.append(f"{nm(pid)}" + ("가 " if ban else "이 ") + f"의심하던 {nm(x)} 쪽" + ("이 걸려" if ban else "이 걸려요"))
        elif kind == "saved":
            parts.append(f"마피아가 {nm(pid)} 노렸" + ("네" if ban else "네요") + ". " + nm(pid) + (" 시민 쪽이겠다" if ban else " 시민 쪽이겠어요"))
            acc = [xx for d, k, a, xx, _ in g.talk_log if k == "acc" and a == pid and xx and g.fair(xx) and xx != self.id]
            if acc:
                x = acc[-1]
                parts.append(f"{nm(pid)}" + ("가 " if ban else "이 ") + f"찍던 {nm(x)} 봐야" + (" 해" if ban else " 해요"))
        idx = 0 if first is True else (first or 0)
        if idx == 1:                                           # 두 번째 사람: 같은 말 반복 말고 동조 + 후보 좁히기
            parts = ([("나도 " if ban else "저도 ") + nm(x) + (" 쪽 걸려" if ban else " 쪽이 걸려요")] if x is not None else []) + \
                    ([narrow] if narrow else [])
        elif idx >= 2:                                         # 세 번째: 지목된 사람에게 묻거나 정리
            if x is not None:
                parts = [f"{nm(x)}" + (" 할 말 있어?" if ban else " 할 말 있어요?")]
            else:
                parts = [self.rng.choice(["그럼 마피아가 누굴 무서워했는지 봐야" + ("지" if ban else "죠"),
                                          "어제 투표판 다시 보자" + ("" if ban else "고요"),
                                          narrow or ("다들 어떻게 봐?" if ban else "다들 어떻게 보세요?")])]
        elif narrow and len(parts) < 2:
            parts.append(narrow)
        if not [pp for pp in parts if pp]:
            return "", x
        return fix_josa(". ".join(pp.rstrip(".") for pp in parts if pp), [o.name for o in g.players.values()]), x

    def on_whisper(self, pid, kind):
        """👻 속삭임: 약한 근거 (진짜 유령 말인지, 죽은 마피아 거짓말인지 모름)."""
        if pid == self.id or self.mafia_side:
            return
        w = (.35 if self.style["skill"] >= 2 else .6) * (1 + .5 * self.trust)
        self.sus[pid] = self.sus.get(pid, 0) + (w if kind == "sus" else -w * .7)

    def on_revive(self, pid):
        """부활: 직업이 공개된 상태로 돌아옴."""
        p = self.g.players[pid]
        if p.revealed:
            self.truth[pid] = p.role

    def on_public_role(self, pid):
        role = self.g.players[pid].role
        self.truth[pid] = role
        if not self.mafia_side:                              # 경찰 주장 진위: 진짜 경찰로 공개되면 그 말은 사실
            for c in self.g.claims:
                if c[1] != pid:
                    continue
                if role == "경찰":
                    if c[3] == "mafia" and c[2] in self.sus:
                        self.sus[c[2]] += 6
                    elif c[3] == "clear" and c[2] in self.sus:
                        self.sus[c[2]] -= 3
                elif role not in MAFIA_TEAM:
                    if c[2] in self.sus:                      # 경찰이 아닌데 경찰이라 했음 → 그 말은 무효
                        self.sus[c[2]] += -2 if c[3] == "mafia" else 2
        if not self.mafia_side and role in MAFIA_TEAM:
            for c in self.g.claims:                 # 이 사람을 감싼 경찰 주장은 가짜
                if c[2] == pid and c[3] == "clear":
                    self.sus[c[1]] = self.sus.get(c[1], 0) + 4
        if not self.mafia_side and role not in MAFIA_TEAM:
            for c in self.g.claims:
                if c[2] == pid and c[3] == "mafia" and c[1] in self.sus:
                    self.sus[c[1]] += 4              # 시민을 마피아라 한 경찰은 가짜


# ---------------------------------------------------------------- Claude API 스타일러 (선택)

def http_reason(e, model, key):
    """API 오류 → 사람이 읽을 이유 (+ 서버가 준 메시지)."""
    detail = ""
    try:
        import json
        detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")[:90]
    except Exception:
        pass
    base = {401: f"API 키가 올바르지 않아요 (입력된 키: {key[:12]}…, {len(key)}자)",
            403: "API 키 권한이 없어요", 404: f"모델({model})을 찾을 수 없어요",
            429: "요청이 너무 많아요(한도)", 400: "요청 오류", 529: "Claude 서버가 바빠요"}.get(e.code, f"HTTP {e.code}")
    return base + (f" — {detail}" if detail else "")


def clean_key(k):
    """붙여넣다 섞인 공백·줄바꿈·따옴표·'x-api-key:' 같은 머리말 제거."""
    k = (k or "").strip().strip('"').strip("'").strip()
    for pre in ("x-api-key:", "ANTHROPIC_API_KEY=", "Bearer "):
        if k.lower().startswith(pre.lower()):
            k = k[len(pre):].strip()
    return "".join(k.split())


def test_key(api_key, model="claude-haiku-5-5"):
    """키가 되는지 바로 확인 → (성공?, 설명)."""
    import json
    import urllib.error
    import urllib.request
    api_key = clean_key(api_key)
    body = json.dumps({"model": model, "max_tokens": 5,
                       "messages": [{"role": "user", "content": "안녕"}]}).encode("utf-8")
    rq = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(rq, timeout=10):
            return True, "연결 성공! AI 들이 Claude 로 대화해요."
    except urllib.error.HTTPError as e:
        return False, http_reason(e, model, api_key)
    except Exception as e:
        return False, f"연결 실패: {type(e).__name__} (회사 네트워크에서 api.anthropic.com 이 막혔을 수 있어요)"


def rules_text(roles):
    """이번 판에 있는 직업 전부 설명 (군인·정치인·영매·마담 포함)."""
    rs = [r for r in BOARD_ORDER if r in roles] if "BOARD_ORDER" in globals() else sorted(set(roles))
    desc = " / ".join(f"{r}({'마피아 편' if ROLE_INFO[r][0] == 'mafia' else '시민 편'}): {ROLE_INFO[r][1]}" for r in rs)
    return ("[게임 규칙] 사내 동료들과 하는 온라인 마피아 게임. 이번 판 직업 — " + desc +
            " 낮에 토론 → 투표 → 최다 득표자 최후 변론 → 찬반 투표로 처형. 밤 30초 동안 능력 사용."
            " 마피아 팀이 나머지 이상이면 마피아 승, 마피아 전멸이면 시민 승.")


RULES = ("[게임 규칙] 사내 동료들과 하는 온라인 마피아 게임. 직업: 마피아(밤에 1명 제거), 스파이(마피아 편, 밤에 1명 직업 확인), "
         "경찰(밤에 1명 마피아인지 조사), 의사(밤에 1명 보호), 기자(1회 직업 공개), 시민. "
         "낮에 토론 → 투표 → 최다 득표자 최후 변론 → 찬반 투표로 처형. 마피아 팀이 나머지 이상이면 마피아 승, 마피아 전멸이면 시민 승.")


FMT_CHAT = ('형식: JSON 한 줄만, 설명·생각 과정 없이. 반드시 say 부터: '
            '{"say":"대사","suspect":"제일 의심하는 사람 이름 또는 없음","vote":"지금 투표하면 누구(이름/기권/미정)",'
            '"memo":"속마음 20자 이내"}')
SAY_PREFIX = '{"say":"'


def similar(a, b, th=.6):
    """글자 두 개씩 묶어 겹치는 비율 (교훈 중복 거르기)."""
    A = {a[i:i + 2] for i in range(len(a) - 1)}
    B = {b[i:i + 2] for i in range(len(b) - 1)}
    return bool(A and B) and len(A & B) / len(A | B) >= th


# ---------------------------------------------------------------- 📚 지식 베이스: 판이 끝날 때마다 교훈을 쌓아 다음 판 AI 가 참고
EV_LABEL = {"voted_town": "시민 확정자에게 투표했던 사람", "voted_mafia": "마피아로 드러난 사람에게 투표한 사람",
            "judged_town": "시민 확정자 처형에 찬성한 사람", "saved_mafia": "마피아 처형에 반대한 사람",
            "accused_town": "시민 확정자를 몰았던 사람", "info_acc": "죽은 경찰·기자가 죽기 전에 의심한 사람",
            "victim_acc": "밤에 죽은 사람이 죽기 전에 의심한 사람", "police_said": "진짜 경찰이 마피아라고 한 사람",
            "abstain": "전날 기권한 사람", "push": "여럿에게 몰린 사람", "quiet": "말이 거의 없던 사람",
            "claim": "경찰 주장이 겹친 사람"}


class KB:
    """게임 전반 교훈만 (사람별 습관 X). 방장 PC 의 kb.json 에 쌓임."""

    def __init__(self, path=None):
        self.path = path
        self.d = dict(games=0, wins={"시민": 0, "마피아": 0}, ev={}, claim=[0, 0], fake_claim=[0, 0],
                      day1_acc=[0, 0], lessons=[], recent=[], phrases={})
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    got = json.load(f)
                if isinstance(got, dict):
                    self.d.update(got)
            except Exception:
                pass

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            pass

    @staticmethod
    def rate(hv):
        h, n = hv
        return (h + 1) / (n + 2)                              # 표본 적을 땐 50%로 당겨 둠

    def ev_mult(self):
        """근거 종류별 실제 적중률 → 규칙 엔진 무게 배수 (0.7~1.35)."""
        out = {}
        for k, hv in self.d.get("ev", {}).items():
            if hv[1] >= 6:
                r = self.rate(hv)
                if k in TOWNISH:                                # '시민 같아 보이는' 근거는 마피아가 아니었던 비율이 적중
                    r = 1 - r
                out[k] = max(.7, min(1.35, .55 + r))
        return out

    def stat_lines(self):
        d, out = self.d, []
        if d["games"] < 2:
            return out
        if d["claim"][1] >= 3:
            out.append(f"'경찰이다'라고 주장한 사람 중 진짜 경찰은 {int(self.rate(d['claim']) * 100)}% "
                       f"({d['claim'][0]}/{d['claim'][1]})")
        if d["day1_acc"][1] >= 5:
            out.append(f"첫날 남을 의심·몰았던 사람이 마피아 편이었던 비율 {int(self.rate(d['day1_acc']) * 100)}% "
                       f"({d['day1_acc'][0]}/{d['day1_acc'][1]})")
        bh, bn = d.get("base", [0, 0])
        base = bh / bn if bn else .3                       # 아무나 골랐을 때 마피아 편일 확률
        evs = sorted(((self.rate(hv), k, hv) for k, hv in d.get("ev", {}).items()
                      if hv[1] >= 6 and k in EV_LABEL and k not in TOWNISH), reverse=True)
        for r, k, hv in evs:
            if r >= base + .15:
                out.append(f"{EV_LABEL[k]} → 마피아 편이었던 비율 {int(r * 100)}% (평균 {int(base * 100)}%보다 높음, 강한 근거)")
            elif r <= base - .1 and hv[1] >= 10:
                out.append(f"{EV_LABEL[k]} → 마피아 편 {int(r * 100)}%뿐 (평균 {int(base * 100)}%보다 낮음, 이것만으로 몰지 말 것)")
        return out[:6]

    def lesson_lines(self, n=6):
        ls = sorted(self.d.get("lessons", []), key=lambda x: -(x.get("s", 1) + .3 * x.get("n", 1)))
        return [x["t"] for x in ls[:n] if x.get("s", 1) > 0]

    def avoid(self, n=8):
        ph = sorted(self.d.get("phrases", {}).items(), key=lambda kv: -kv[1])
        return [k for k, c in ph[:n] if c >= 3]

    def add_lessons(self, new=(), good=(), bad=()):
        ls = self.d.setdefault("lessons", [])
        for i in good:
            if 0 <= i < len(ls):
                ls[i]["s"] = ls[i].get("s", 1) + 1
                ls[i]["n"] = ls[i].get("n", 1) + 1
        for i in bad:
            if 0 <= i < len(ls):
                ls[i]["s"] = ls[i].get("s", 1) - 1.5
        for t in new:
            t = re.sub(r"\s+", " ", str(t)).strip()[:90]
            if len(t) >= 8 and not any(similar(t, x["t"]) for x in ls):
                ls.append(dict(t=t, s=1.0, n=1, at=self.d["games"]))
        ls[:] = [x for x in ls if x.get("s", 1) > -1]
        ls.sort(key=lambda x: -(x.get("s", 1) + .3 * x.get("n", 1)))
        del ls[40:]

    def update_from(self, g):
        """판이 끝난 직후 (직업 공개 전) 호출: 통계 누적 + 판 요약 반환."""
        d = self.d
        d["games"] += 1
        if g.winner in d["wins"]:
            d["wins"][g.winner] += 1
        maf = {p.id for p in g.players.values() if p.role in MAFIA_TEAM}
        bs = d.setdefault("base", [0, 0])
        bs[0] += len(maf)
        bs[1] += len(g.players)
        b = next(iter(g.brains.values()), None)
        if b:
            for p in g.players.values():
                try:
                    evs = b.evidence(p.id, 99) + b.evidence(p.id, 99, townish=True)
                except Exception:
                    evs = []
                for e in {e[1] for e in evs}:
                    hv = d["ev"].setdefault(e, [0, 0])
                    hv[0] += p.id in maf
                    hv[1] += 1
        seen = set()
        for c in g.claims:                                    # (day, 주장한 사람, 대상, 결과)
            if c[1] in seen:
                continue
            seen.add(c[1])
            d["claim"][0] += g.players[c[1]].role == "경찰"
            d["claim"][1] += 1
        acc1 = {a for dd, k, a, x, _ in g.talk_log if dd <= 1 and k == "acc"}
        for a in acc1:
            d["day1_acc"][0] += a in maf
            d["day1_acc"][1] += 1
        cnt = {}
        for m in g.chat:                                      # AI 끼리 자주 쓴 말 → 다음 판엔 피하게
            if m["k"] == "say" and m["w"] in g.brains:
                x = m["x"]
                for p in g.players.values():
                    x = x.replace(p.name, "○○")
                x = re.sub(r"[.!?~ㅋㅎㅠ\s]+$", "", x).strip()
                if 4 <= len(x) <= 24:
                    cnt[x] = cnt.get(x, 0) + 1
        ph = d.setdefault("phrases", {})
        for x, c in cnt.items():
            if c >= 2:
                ph[x] = ph.get(x, 0) + c
        if len(ph) > 120:
            for k, _ in sorted(ph.items(), key=lambda kv: kv[1])[:len(ph) - 100]:
                ph.pop(k, None)
        summ = self.game_summary(g, maf)
        d["recent"] = (d.get("recent", []) + [summ[:400]])[-5:]
        return summ

    @staticmethod
    def game_summary(g, maf):
        """교훈 뽑기용 판 요약 (이름은 직업으로 바꿔 일반화)."""
        tag = {p.id: f"{p.name}({p.role})" for p in g.players.values()}
        lines = [f"결과: {g.winner} 승리, {g.day}일째에 끝남, {len(g.players)}인, 난이도 {g.diff}",
                 "직업: " + ", ".join(tag.values())]
        for m in g.chat:
            if m["k"] == "sys" and m.get("sc") == "all" and m["x"][:1] in ("💀", "🔨", "📰", "💉", "💂", "📢", "⛪", "💕", "👻", "💼"):
                lines.append(m["x"][:80])
        vl = {}
        for dd, v, x in g.vote_log:
            vl.setdefault(dd, []).append(f"{tag.get(v, v)}→{tag.get(x, '기권') if x else '기권'}")
        for dd in sorted(vl):
            lines.append(f"{dd}일 투표: " + ", ".join(vl[dd])[:300])
        for c in g.claims[:6]:
            lines.append(f"{c[0]}일 경찰 주장: {tag.get(c[1])} 가 {tag.get(c[2])} = {c[3]}")
        acc = [f"{dd}일 {tag.get(a)}→{tag.get(x)}" for dd, k, a, x, _ in g.talk_log if k == "acc"][:14]
        if acc:
            lines.append("의심 흐름: " + ", ".join(acc))
        return "\n".join(lines)[:3500]


def make_lesson_writer(api_key, model="claude-sonnet-5-5"):
    """판 요약 → 다음 판에 쓸 일반 교훈 (Claude). cb(dict(new=[], good=[], bad=[])) / 실패 시 cb(None)."""
    api_key = clean_key(api_key)
    import threading
    import urllib.request

    def write(summary, existing, cb):
        def run():
            try:
                old = "\n".join(f"{i}. {t}" for i, t in enumerate(existing)) or "(없음)"
                system = ("당신은 마피아 게임 코치입니다. 끝난 판의 기록을 보고, 다음 판의 AI 플레이어들이 추리할 때 참고할 "
                          "'일반적인 교훈'을 뽑습니다. 특정 사람 이름·습관은 쓰지 말고 직업·행동 패턴으로만 일반화하세요. "
                          "한 줄 60자 안쪽, 구체적이고 실전에서 바로 쓸 수 있게 (예: '경찰 주장이 둘이면 늦게 나온 쪽이 가짜인 경우가 많았다').")
                user = (f"[이번 판 기록]\n{summary}\n\n[지금까지 쌓인 교훈 (번호)]\n{old}\n\n"
                        "이번 판에서 맞아떨어진 기존 교훈 번호(good), 이번 판과 어긋난 번호(bad), 새로 배운 교훈 1~3개(new)를 JSON 한 줄로:\n"
                        '{"good":[0],"bad":[],"new":["..."]}')
                body = json.dumps({"model": model, "max_tokens": 400, "system": system,
                                   "messages": [{"role": "user", "content": user}]}).encode("utf-8")
                rq = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
                    "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
                with urllib.request.urlopen(rq, timeout=30) as f:
                    out = json.loads(f.read().decode("utf-8"))
                txt = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
                m = re.search(r"\{.*\}", txt, re.S)
                r = json.loads(m.group(0)) if m else None
                if isinstance(r, dict):
                    cb(dict(new=[str(x) for x in r.get("new", [])][:3],
                            good=[int(x) for x in r.get("good", []) if str(x).lstrip("-").isdigit()],
                            bad=[int(x) for x in r.get("bad", []) if str(x).lstrip("-").isdigit()]))
                else:
                    cb(None)
            except Exception:
                cb(None)
        threading.Thread(target=run, daemon=True).start()
    return write


def make_claude_stylist(api_key, model="claude-haiku-5-5", model_big=None):
    """AI 대사를 Claude 로 만든다 (페르소나 말투 + 게임 상황 반영). 실패하면 기본 문장.
    stylist.status 에 마지막 상태(ok/오류)를 남겨 방장 화면에 알릴 수 있다."""
    api_key = clean_key(api_key)
    import json
    import threading
    import urllib.error
    import urllib.request

    sem = threading.Semaphore(4)

    def build(req):
        team = {"mafia": "마피아 팀", "jester": "중립 (혼자 승리)"}.get(req["team"], "시민 팀")
        strat = {
            "마피아": "정체를 숨기고 시민인 척. 다른 사람에게 의심을 돌리고, 동료는 은근히 감싸되 티 나지 않게. 태도: 자연스럽게 묻어가며 몰이는 남에게 맡김.",
            "스파이": "마피아 편이지만 시민인 척. 태도: 마피아를 찾기 전엔 조용히 관찰, 찾은 뒤엔 시민 쪽 사람을 은근히 의심받게.",
            "경찰": "조사 결과를 언제 밝힐지 전략적으로 판단. 밝히면 마피아에게 노려질 수 있음. 태도: 확신 있고 차분하게, 정보를 쥔 사람처럼 질문을 던짐.",
            "의사": "정체를 숨기는 편이 유리. 태도: 튀지 않고 관찰, 노림받을 만한 사람(경찰이라 밝힌 사람)을 은근히 감쌈.",
            "기자": "정체는 숨기는 편이 유리. 태도: 정보 욕심이 많아 질문을 많이 함. 특종을 터뜨렸으면 그 사실로 토론을 이끎.",
            "군인": "마피아 공격을 한 번 버팀. 태도: 당당하고 여유 있음, 일부러 눈에 띄어 미끼가 되기도 함.",
            "정치인": "투표 2표, 투표로 처형 안 됨. 태도: 리더처럼 의견을 정리하고 표를 모으자고 이끎.",
            "영매": "밤에 유령 채팅으로 죽은 사람 정보를 들음. 태도: 죽은 사람 얘기를 근거로 씀, 출처는 너무 드러내지 않음.",
            "마담": "마피아 편이지만 시민인 척. 태도: 분위기를 장악하고 말 잘하는 사람을 은근히 흔듦.",
            "사기꾼": "마피아 편. 경찰 조사엔 시민으로 나옴. 태도: 자신감 있게 결백을 주장하고, 기회가 되면 가짜 경찰 행세로 시민을 지목하거나 동료를 '조사했는데 시민'이라고 보증.",
            "인사팀": "마피아 편. 한 번 인사발령으로 남의 직업을 공개할 수 있음. 태도: 공지가 나오면 같이 놀라는 척하고, 공개된 사람을 흔드는 쪽으로 토론을 끎.",
            "연인": "시민 편. 짝(연인)은 확실한 아군. 태도: 짝을 은근히 감싸고 짝이 의심받으면 반박, 짝이 죽으면 감정적으로 반응.",
            "성직자": "시민 편. 한 번 죽은 사람을 부활시킬 수 있음. 태도: 죽은 사람을 아쉬워하고, 부활시킨 뒤엔 그 사람 말을 근거로 밀어줌.",
            "월급루팡": "중립. 투표로 처형되면 혼자 이김. 태도: 일부러 앞뒤 안 맞는 말, 과한 해명, 수상한 행동으로 의심을 끌기. 단 '나 루팡'이라고는 절대 말하지 않기.",
            "시민": "추리로 마피아를 찾기. 태도: 근거를 정리하고 다수결을 이끎. 말이 앞뒤가 안 맞는 사람, 남을 몰아가는 사람을 의심.",
        }.get(req["role"], "")
        ban = req.get("speech") == "ban"
        tone = ("반말. 친구한테 치듯이. 호칭은 이름만(예: 민재, 민재야). '~요' 쓰지 말 것"
                if ban else "존댓말. 호칭은 '○○님'")
        good = ("민재 어제 기권했던데 왜? / ㄹㅇ? / 그건 좀 억지 아님? / 아 그럼 서연은 빼자 / 나 아니야 ㅋㅋ 어제 지훈 찍었잖아"
                if ban else "민수님 어제 기권하셨던데 왜요? / 헐 / 그건 좀 억지 같은데요 / 아 그럼 서연님은 빼죠 / 저 아니에요 ㅋㅋ")
        system = (f"당신은 회사 동료들과 단톡방에서 마피아 게임 중인 '{req['name']}'입니다.\n"
                  f"성격: {req['persona']}. 캐릭터 연기를 과장하지 말고 평범한 직장인처럼.\n"
                  f"말투: {tone}\n"
                  f"대화 방식: {req.get('how', '평범하게')}\n"
                  + (("비속어: 편한 사이라 약한 비속어를 자주 섞음. 흥분하거나 몰리면 급발진하듯 '아 씨', '아오', '젠장', '에라이', "
                      "'개-(개수상, 개억울, 개오바)', '빡치네', '열받네', '미치겠네'. 센 욕(ㅅㅂ, 병신, 존나 등)은 절대 금지\n")
                     if req.get("swear") == 2 else
                     "비속어: 편한 사이라 '아 씨', '개-(개수상, 개억울)', '빡치네', '젠장' 정도는 가끔 섞음. 흥분하면 조금 더. 센 욕(ㅅㅂ, 병신 등)은 절대 금지\n"
                     if req.get("swear") else "비속어: 안 씀\n") +
                  f"추리 수준: {SKILL_DESC.get(req.get('skill', 2))}\n"
                  + (f"내가 보는 지점: {req['lens']} — 다른 사람이 이미 한 얘기와 겹치지 않게 이 각도로 말하기\n" if req.get("lens") else "") +
                  ""
                  f"비밀 정보: 당신의 진짜 직업은 '{req['role']}'({team}). {strat}\n"
                  + (f"마피아 동료: {', '.join(req['mates'])}\n" if req["mates"] else "")
                  + (rules_text(req["roles"]) if req.get("roles") else RULES) + "\n"
                  + (("[지난 판들에서 쌓인 교훈 — 참고만. 이번 판에 실제로 나온 사실이 항상 우선]\n- " + "\n- ".join(req["lessons"]) + "\n")
                     if req.get("lessons") else "")
                  + (("[식상한 말 — 지난 판들에서 AI 들이 너무 자주 써서 피할 것]: " + " / ".join(req["avoid"]) + "\n")
                     if req.get("avoid") else "")
                  + ("[주의] 어제 투표가 없었음 (첫날이거나 처형 투표가 없던 날) — '어제 투표 보세요/봐' 같은 말 금지\n"
                     if req.get("yvote") is False else
                     "[주의] 나는 어제 아무도 안 찍었음(기권) — 내 어제 투표를 근거로 들지 말 것\n"
                     if req.get("my_yvote") is False else "")
                  + "[사람처럼 말하기]\n"
                  "- 정해진 문장 틀 말고 진짜 단톡방 직장인처럼. 같은 뜻도 매번 다른 단어·어순으로.\n"
                  "- 구어체 자연스럽게: '아니 근데', '솔직히', '음..', 'ㄹㅇ', 'ㅇㅇ', 'ㅋㅋ', '헐', '잠깐만' 같은 말을 상황 맞게 (매번 X).\n"
                  "- 문장 조각·말줄임·되묻기 OK. 보고서체('판단됩니다', '근거로 볼 때', '가능성이 높습니다') 금지.\n"
                  "- 이름으로 시작하는 말 연달아 쓰지 않기. 감정(억울, 확신, 의심, 장난)이 말투에 묻어나게.\n"
                  "[출력] JSON 한 줄만. say 에는 채팅창에 그대로 올라갈 대사(상황 설명·지시문·글자 수 표기 금지).\n"
                  "[말하는 법]\n"
                  "- 단톡처럼 주고받기. 맞장구·되묻기는 짧게. 의심·반박·추리는 근거를 붙여 한두 문장으로 제대로.\n"
                  "- 방금 나온 말, 특히 나한테 온 질문에 먼저 반응. 혼자 딴 얘기 금지. 장난은 가끔만.\n"
                  "- 의심하려면 근거('근거 목록'의 사실: 투표 기록, 누구를 몰았는지, 어젯밤 죽은 사람과의 관계) 하나 이상. 근거 없으면 질문.\n"
                  "- '확정된 사실'은 절대 어기지 않기: 직업이 공개돼 시민 편으로 확정된 사람·죽은 사람은 의심하거나 투표하자고 하지 않음. "
                  "누가 그런 사람을 몰면 그걸 짚기.\n"
                  "- 누가 해명하면 납득하거나 허점을 구체적으로 묻기. 같은 의심 고집 금지.\n"
                  "- 다른 사람과 같은 말끝·같은 시작으로 말하지 않기. 앞에서 한 말 반복 금지.\n"
                  "- 사람처럼 가끔 두 번에 끊어 보내도 됨 (예: 아니 근데 아까 말한 근거는 / 지금이랑 아예 달라). 끊을 곳에 ' / '.\n"
                  "- 이름 없이 온 말도 방금 나랑 주고받던 사람이면 나한테 한 말로 받기.\n"
                  "- 공지로 마피아 편이 드러난 사람이 있으면 그 사람으로 표를 모으기. 그 사람이 남을 찍어도 걸러 듣기.\n"
                  "- 시키지 않았는데 자기 직업 밝히지 않기(마피아는 거짓말 가능).\n"
                  f"[좋은 예] {good}\n"
                  "[나쁜 예] 제가 사회생활 30년인데 눈빛을 보면 다 압니다 / 확률적으로 분석한 결과 마피아일 가능성이 높습니다")
        lines = [f"[현재] {req['day']}일째 · {req['phase']}" + (f" · 최후 변론 대상: {req['accused']}" if req["accused"] else ""),
                 f"살아있는 사람: {', '.join(req['alive'])}"]
        if req.get("dead"):
            lines.append("(나는 이미 죽었음. 유령 채팅은 죽은 사람끼리만 봄)")
        if req["public"]:
            lines.append("확정된 사실(반드시 지킬 것): " + " / ".join(req["public"]))
        if req["claims"]:
            lines.append("경찰 주장: " + " / ".join(req["claims"]))
        if req["known"]:
            lines.append("내가 몰래 알아낸 것: " + ", ".join(f"{k}={v}" for k, v in req["known"].items()))
        if req.get("votes"):
            lines.append("지난 투표 기록: " + " / ".join(req["votes"]))
        if req.get("talk_log"):
            lines.append("오늘 의심·해명: " + " / ".join(req["talk_log"]))
        if req.get("mood"):
            lines.append("내 기분: " + ", ".join(req["mood"]) + " (말투에 자연스럽게 묻어나게, 욕은 금지)")
        if req.get("my_past"):
            lines.append("내가 전에 한 것: " + ", ".join(req["my_past"]))
        if req["suspects"]:
            lines.append("(속으로 의심 중: " + ", ".join(req["suspects"]) + " — 근거가 있을 때만 말하기)")
        if req.get("evid"):
            lines.append("근거 목록(공개 기록에서 뽑은 사실, 이것만 근거로 쓰기): " + " / ".join(req["evid"]))
        if req.get("my_q"):
            lines.append("나한테 온 답 안 한 질문: " + " / ".join(req["my_q"]))
        elif req.get("open_q"):
            lines.append("답 안 나온 질문: " + " / ".join(req["open_q"]))
        if req.get("news"):
            lines.append("📢 최근 사회자 공지 (모두가 본 사실 — 가장 먼저 반영해서 추리할 것):\n" + "\n".join(req["news"]))
        if req.get("cands"):
            lines.append("직업이 확정 안 된 살아 있는 사람(마피아 후보): " + ", ".join(req["cands"]))
        lines.append("최근 채팅:\n" + ("\n".join(req["recent"]) or "(아직 없음)"))
        if req.get("critical"):
            lines.append("🚨 " + req["critical"])
        if req.get("thread"):
            lines.append("지금 이어지는 대화:\n" + "\n".join(req["thread"]))
        if req.get("ends"):
            lines.append("(최근 말끝: " + ", ".join(req["ends"]) + " — 이것과 다르게)")
        where = {"mafia": "마피아끼리만 보는 비밀 채팅", "dead": "유령 채팅"}.get(req["scope"], "전체 채팅")
        if req.get("memo"):
            lines.append("내 속마음 기록(남은 못 봄):\n" + "\n".join(req["memo"]))
        fmt = req.get("fmt", "chat")
        if fmt == "vote":
            lines.append(f"\n{req['intent_desc']}\n"
                         '형식: {"vote":"후보 이름 또는 기권","say":"투표 이유 한마디(안 해도 되면 빈 문자열)","memo":"속마음 한 줄"}')
        elif fmt == "judge":
            lines.append(f"\n{req['intent_desc']}\n"
                         '형식: {"judge":"찬성 또는 반대","say":"한마디(안 해도 되면 빈 문자열)","memo":"속마음 한 줄"}')
        elif fmt == "night":
            extra = "say 에는 마피아 채팅으로 동료에게 할 짧은 말. " if req.get("mafia_chat") else "say 는 빈 문자열. "
            lines.append(f"\n{req['intent_desc']}\n내 능력: {req.get('ability', '')}\n{extra}"
                         '형식: {"target":"후보 이름 또는 안함","say":"","memo":"속마음 한 줄"}')
        elif req.get("free"):
            lines.append(f"\n지금 {where}에서 {req['name']}이(가) 실제로 할 말을 직접 만들기. 대본 아님, 진짜 대화.\n"
                         "- 바로 위 채팅을 정확히 읽기: 누가 누구한테 무슨 뜻으로 말했는지. 이름 없이 한 말도 흐름상 누구한테 한 말인지 파악.\n"
                         "- 나한테 온 말·질문이 있으면 그것부터. 의심받으면 근거로 받아치기. 남의 논리가 틀렸으면 어디가 틀렸는지 구체적으로 짚기.\n"
                         "- 이미 나온 말 되풀이 금지. 아직 아무도 안 한 근거나 관점 하나 보태기.\n"
                         "- 길이는 상황대로: 리액션은 한두 마디, 반박·추리는 2~3문장까지. 한 마디는 40자 안쪽, 길면 사람처럼 ' / '로 끊어 보내기(최대 3마디).\n"
                         "- memo 는 15자 안쪽으로 짧게. JSON 한 줄만 출력.\n"
                         "- 정말 할 말이 없으면 say 에 PASS.\n"
                         + (f"🚨 이번 말은 반드시 이 내용으로 (말투만 내 식대로): {req.get('hint', '')}\n" if req.get("must") else
                            f"(참고만 — 규칙 엔진이 떠올린 할 말: {req.get('hint', '')})\n") +
                         ""
                         + FMT_CHAT)
        else:
            lines.append(f"\n지금 {where}에 할 말: {req['intent_desc']}  (길이: {req.get('length', '짧게')})\n" + FMT_CHAT)
        return system, "\n".join(lines)

    def stylist(req, cb):
        def run():
            with sem:
                try:
                    system, user = build(req)
                    use = model_big if (req.get("big") and model_big and not stylist.big_off) else model
                    req["_m"] = use
                    chat_fmt = req.get("fmt", "chat") == "chat"
                    pre = SAY_PREFIX if (chat_fmt and not stylist.no_prefill) else ""   # 대사부터 쓰게 강제
                    msgs = [{"role": "user", "content": user}] + ([{"role": "assistant", "content": pre}] if pre else [])
                    body = json.dumps({"model": use, "max_tokens": 300 if chat_fmt else 220, "system": system,
                                       "messages": msgs}).encode("utf-8")
                    rq = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
                        "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
                    t0 = time.time()
                    with urllib.request.urlopen(rq, timeout=10 if use != model else 8) as f:
                        out = json.loads(f.read().decode("utf-8"))
                    req["_ms"] = int((time.time() - t0) * 1000)
                    u = out.get("usage") or {}
                    req["_in"], req["_out"] = u.get("input_tokens", 0), u.get("output_tokens", 0)
                    stylist.status = "ok"
                    txt = pre + "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
                    req["_stop"] = out.get("stop_reason", "")
                    req["_raw"] = txt[:160]
                    cb(txt)
                except urllib.error.HTTPError as e:
                    body_ = ""
                    try:
                        body_ = e.read().decode("utf-8", "ignore")
                    except Exception:
                        pass
                    if e.code == 400 and pre and not stylist.no_prefill and re.search(r"prefill|assistant|final", body_, re.I):
                        stylist.no_prefill = True                 # 이 모델은 미리 채우기를 못 씀 → 지시문만으로 다시
                        threading.Thread(target=run, daemon=True).start()
                        return
                    if e.code in (429, 503, 529):                 # 과부하 → 30초 동안 기본 대사 위주
                        stylist.cool_until = time.time() + 30
                    elif use != model and e.code in (400, 403, 404):
                        stylist.big_off = True                    # 큰 모델을 못 쓰면 작은 모델로만
                        stylist.big_reason = f"{use} 호출 실패 (HTTP {e.code})"
                        cb(None)
                        return
                    stylist.status = http_reason(e, use, api_key)
                    cb(None)
                except Exception as e:
                    stylist.status = f"연결 실패: {type(e).__name__}"
                    cb(None)
        threading.Thread(target=run, daemon=True).start()
    stylist.status = ""
    stylist.cool_until = 0
    stylist.big_off = False
    stylist.big_reason = ""
    stylist.no_prefill = False
    stylist.build = build
    return stylist


def pick_chars(count, chars, used=(), rng=None):
    """캐릭터 랜덤 배정: 안 쓴 캐릭터부터, 모자라면 겹쳐서."""
    rng = rng or random.Random()
    chars = list(chars or [])
    if not chars:
        return [None] * count
    out, pool = [], [c for c in chars if c not in used]
    for _ in range(count):
        if not pool:
            pool = list(chars)
        c = rng.choice(pool)
        pool.remove(c)
        out.append(c)
    return out


# 캐릭터별 닉네임 후보 (단톡방 닉네임처럼). 성격(persona)은 그대로고 이름만 판마다 바뀜.
NICKS = {
    "지훈": ["지훈", "박대리", "직진남", "JH", "최과장", "칼퇴요정"],
    "서연": ["서연", "엑셀장인", "데이터요정", "서연팀장", "정리러"],
    "준호": ["준호", "기록왕", "타임라인", "준호대리", "메모장"],
    "다은": ["다은", "반론왕", "다은변호사", "근거충", "팩트체커"],
    "승민": ["승민", "계산기", "확률충", "승민과장", "전략가"],
    "민재": ["민재", "민재짱", "MJ", "치킨러버", "장난꾸러기", "점심메뉴"],
    "수빈": ["수빈", "빈빈", "조용한사람", "소심이", "수줍"],
    "현우": ["현우", "정리왕", "현우선배", "HW", "회의실예약"],
    "지은": ["지은", "리액션여왕", "꽃지은", "지은쓰", "공감요정"],
    "도윤": ["도윤", "무소음", "DY", "도윤씨", "말아끼기"],
    "하린": ["하린", "탐정하린", "의심병", "셜록", "하린쓰"],
    "태호": ["태호", "태호형", "분위기메이커", "넉살왕", "아재개그"],
    "유나": ["유나", "신입유나", "막내", "새내기", "유나뿡"],
}


def _clash(a, b):
    return a == b or a in b or b in a


def ai_members(count, taken_names, rng=None, chars=None, used_chars=(), diff=4):
    rng = rng or random.Random()
    dn = norm_diff(diff)
    diff = diff_band(dn)
    names = list(PERSONAS)
    rng.shuffle(names)
    sk = lambda n: STYLES.get(n, DEFAULT_STYLE)["skill"]
    if diff == "상":                                         # 추리형부터 채움
        names.sort(key=lambda n: (-sk(n), rng.random()))
        top, rest = names[:max(count, 1)], names[max(count, 1):]
        rng.shuffle(top)
        names = top + rest
    elif diff == "하":                                       # 순한 AI 위주, 추리형은 많아야 1명
        soft = [n for n in names if sk(n) <= 2]
        hard = [n for n in names if sk(n) >= 3]
        names = soft[:count] + hard[:1] + soft[count:] + hard[1:]
        head = names[:count]
        rng.shuffle(head)
        names = head + names[count:]
    elif count >= 3:
        head, tail = names[:count], names[count:]
        want = [n for n in tail if sk(n) >= 4] + [n for n in tail if sk(n) == 3]
        if count >= 4 and not any(sk(n) >= 4 for n in head) and want and sk(want[0]) >= 4:
            low = min(range(len(head)), key=lambda i: (sk(head[i]), rng.random()))
            tail.append(head[low]); head[low] = want.pop(0); tail.remove(head[low])
        while sum(sk(n) >= 3 for n in head) < {3: 1, 4: 2, 5: 3}.get(dn, 2) and want:
            low = min(range(len(head)), key=lambda i: (sk(head[i]), rng.random()))
            w = want.pop(0)
            tail.append(head[low]); head[low] = w; tail.remove(w)
        names = head + tail
    chs = pick_chars(count, chars, used_chars, rng)
    out = []
    for i in range(count):
        base = names[i % len(names)]
        pool = list(NICKS.get(base, [base]))
        rng.shuffle(pool)
        if rng.random() < .4 and base in pool:            # 40%는 본명 그대로
            pool.remove(base)
            pool.insert(0, base)
        n = next((c for c in pool if not any(_clash(c, t) for t in taken_names)), None)
        k = 2
        while n is None:
            c = f"{base}{k}"
            n = c if not any(_clash(c, t) for t in taken_names) else None
            k += 1
        taken_names.add(n)
        out.append(dict(id=f"ai-{i}-{rng.randrange(1 << 30):x}", name=n, ai=True, persona=base, ch=chs[i]))
    return out
