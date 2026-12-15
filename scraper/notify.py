#!/usr/bin/env python3
"""新しい受付記事を Discord に通知する／通知設定を保存する。

  python scraper/notify.py send OLD.json NEW.json   # OLDになかった記事を通知
  python scraper/notify.py set                      # 通知設定ワークフローの入力を保存
  python scraper/notify.py set-issue                # Issue本文（ISSUE_BODY）の設定・検討中リストを保存
  python scraper/notify.py remind                   # 検討中で締切が近いものをリマインド

Discord の Webhook URL は環境変数 DISCORD_WEBHOOK_URL（GitHubのSecret）から読む。
"""
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

DOCS = Path(__file__).resolve().parent.parent / "docs"
CONF = DOCS / "notify.json"
WATCH = DOCS / "watch.json"  # 検討中リマインドの対象（ページの「GitHubで反映」で更新）
REMIND_DAYS = 3  # 締切の何日前から毎朝リマインドするか
PAGE = "https://dkchkwa.github.io/fc-ticket/"
JST = dt.timezone(dt.timedelta(hours=9))
MAX_ITEMS = 30  # 一度に通知する上限（初回や大量追加で埋まらないように）

# (ワークフロー入力のキー, 表示名, 判定用正規表現, 色)  ※ index.html の GROUPS と同じ並び・判定
GROUPS = [
    ("morning", "モーニング娘。", r"モーニング娘", 0xE2231A),
    ("angerme", "アンジュルム", r"アンジュルム", 0x4AA7E6),
    ("juice", "Juice=Juice", r"(?i)Juice\s*=\s*Juice", 0x7563AE),
    ("tsubaki", "つばきファクトリー", r"つばきファクトリー", 0xEF8DBF),
    ("beyooooonds", "BEYOOOOONDS", r"(?i)BEYOOOOONDS", 0x1D9A3E),
    ("ocha", "OCHA NORMA", r"(?i)OCHA\s*NORMA", 0xF28A1C),
    ("rosy", "ロージークロニクル", r"ロージークロニクル", 0xF2CF22),
    ("kenshusei", "ハロプロ研修生", r"(ハロプロ|Hello! Project\s*)研修生(?!北海道)", 0x8DC657),
    ("kenshusei_hokkaido", "ハロプロ研修生北海道", r"研修生北海道", 0xD8D8D8),
    ("og", "OG・その他", None, 0x6B6570),
]
ALL_GROUPS = [g[1] for g in GROUPS]
COLOR = {g[1]: g[3] for g in GROUPS}
MULTI = 0x1B3270
TYPES = ["コンサート", "バースデー", "FCイベント", "当日券"]


def load_conf():
    try:
        c = json.loads(CONF.read_text("utf-8"))
    except (OSError, ValueError):
        c = {}
    return {"groups": c.get("groups", ALL_GROUPS), "types": c.get("types", TYPES)}


def groups_of(e):
    t = f"{e.get('title', '')} {e.get('cast') or ''}"
    g = [name for _, name, rx, _ in GROUPS if rx and re.search(rx, t)]
    return g or ["OG・その他"]


def phase(e):
    return "当日券" if (e.get("kind") or "").startswith("当日券") else "受付開始"


def type_of(e):
    if phase(e) == "当日券":
        return "当日券"
    t = e.get("title", "")
    if "バースデー" in t:
        return "バースデー"
    if re.search(r"FCイベント|ファンクラブイベント|会員限定イベント", t) or e.get("show_type") == "バースデー/FCイベント":
        return "FCイベント"
    return "FCイベント" if e.get("show_type") == "FCイベント" else "コンサート"


def show_name(t):
    s = re.sub(r"^※[^「『]*?(?=[「『])", "", t).strip()
    pair = {"「": "」", "『": "』"}
    found, depth, start, op = [], 0, -1, ""
    for i, c in enumerate(s):
        if depth == 0 and c in pair:
            op, start, depth = c, i, 1
            continue
        if depth:
            if c == op:
                depth += 1
            elif c == pair[op]:
                depth -= 1
                if depth == 0:
                    found.append((op, s[start + 1:i]))
    g = next((x for x in found if x[0] == "『"), found[-1] if found else None)
    if g:
        return re.sub(r"\s+", " ", g[1]).strip()
    s = re.sub(r"^Hello! Project会員の皆様へ、", "", s)
    s = re.sub(r"★[^★]*★", "", s)
    return re.sub(r"(FC|ファンクラブ)?(NEXT)?先行受付.*$|当日券.*$|開催決定.*$|のお知らせ.*$", "", s).strip()


def ymd(s):
    if not s:
        return ""
    if len(s) > 10:
        return dt.datetime.fromisoformat(s).astimezone(JST).strftime("%Y/%m/%d")
    return s[:10].replace("-", "/")


def embed(e):
    gs = groups_of(e)
    dates = sorted({x["date"] for x in e.get("shows", []) if x.get("date")})
    venues = list(dict.fromkeys(x["venue"] for x in e.get("shows", []) if x.get("venue")))
    kind = e.get("kind") or ""
    tags = type_of(e) + (f"／{kind}" if kind and kind != type_of(e) else "")
    lines = [f"**{'Hello! Project 全グループ' if len(gs) >= 5 else '・'.join(gs)}**　{tags}"]
    if dates:
        d = ymd(dates[0]) + (f" 〜 {ymd(dates[-1])}（{len(dates)}日）" if len(dates) > 1 else "")
        lines.append(f"📅 公演日：{d}")
    if venues:
        lines.append(f"📍 会場：{venues[0]}" + (f" ほか{len(venues) - 1}会場" if len(venues) > 1 else ""))
    if e.get("apply_start") or e.get("apply_end"):
        lines.append(f"📝 申込期間：{ymd(e.get('apply_start')) or '—'} 〜 {ymd(e.get('apply_end')) or '—'}")
    links = []
    if e.get("apply_url"):
        links.append(f"[申込ページ]({e['apply_url']})")
    links.append(f"[お知らせ記事]({e['url']})")
    links.append(f"[一覧を開く]({PAGE})")
    lines.append(" ・ ".join(links))
    return {
        "title": f"【{phase(e)}】{show_name(e.get('title', ''))}"[:256],
        "url": e.get("apply_url") or e["url"],
        "description": "\n".join(lines)[:4000],
        "color": MULTI if len(gs) > 1 else COLOR.get(gs[0], MULTI),
    }


def post(payload):
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        print("DISCORD_WEBHOOK_URL が未設定のため通知しません")
        return False
    payload = {"username": "HP! ライブ情報", "avatar_url": PAGE + "icon.png", "allowed_mentions": {"parse": []}, **payload}
    for i in range(4):
        r = requests.post(url, json=payload, timeout=20)
        if r.status_code == 429:  # レート制限
            time.sleep(float(r.json().get("retry_after", 2)) + 0.5)
            continue
        if r.status_code >= 400:
            print(f"Discord への送信に失敗: {r.status_code} {r.text[:200]}")
            r.raise_for_status()
        return True
    return False


def entries(path):
    try:
        return json.loads(Path(path).read_text("utf-8")).get("entries", [])
    except (OSError, ValueError):
        return None


def cmd_send(old_path, new_path):
    old, new = entries(old_path), entries(new_path)
    if not old or new is None:
        print("比較元のデータがないため通知しません（初回実行）")
        return
    seen = {e["uid"] for e in old}
    conf = load_conf()
    fresh = [e for e in new if e["uid"] not in seen]
    hits = [e for e in fresh if type_of(e) in conf["types"] and set(groups_of(e)) & set(conf["groups"])]
    print(f"新着 {len(fresh)} 件 / 通知対象 {len(hits)} 件")
    if not hits:
        return
    hits.sort(key=lambda e: (e.get("posted") or "", e["uid"]))
    send = hits[:MAX_ITEMS]
    for i in range(0, len(send), 10):  # Discord は1メッセージ10件まで
        chunk = send[i:i + 10]
        content = f"🎫 新しい受付が {len(hits)} 件あります" if i == 0 else ""
        post({"content": content, "embeds": [embed(e) for e in chunk]})
        time.sleep(1)
    if len(hits) > MAX_ITEMS:
        post({"content": f"ほか {len(hits) - MAX_ITEMS} 件は一覧で確認してください：{PAGE}"})


def truthy(v):
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def inject(key, value):
    """ページにすぐ反映されるよう data.json / data.min.json にも書き込む"""
    for name, kw in (("data.json", {"indent": 1}), ("data.min.json", {"separators": (",", ":")})):
        p = DOCS / name
        if p.exists():
            d = json.loads(p.read_text("utf-8"))
            d = {**{k: v for k, v in d.items() if k not in (key, "entries")}, key: value, "entries": d.get("entries", [])}
            p.write_text(json.dumps(d, ensure_ascii=False, **kw), "utf-8")


def save_conf(groups, types):
    conf = {
        "groups": [g for g in ALL_GROUPS if g in groups],
        "types": [t for t in TYPES if t in types],
        "updated_at": dt.datetime.now(JST).isoformat(timespec="minutes"),
    }
    CONF.write_text(json.dumps(conf, ensure_ascii=False, indent=1) + "\n", "utf-8")
    inject("notify", conf)
    gl = "、".join(conf["groups"]) or "なし"
    tl = "・".join(conf["types"]) or "なし"
    stop = "" if conf["groups"] and conf["types"] else "\n※この設定では通知は届きません"
    print(f"通知するグループ: {gl} / 種類: {tl}")
    post({"content": f"⚙️ 通知設定を更新しました\n通知するグループ：{gl}\n通知する種類：{tl}{stop}"})


def cmd_set():
    """Actions の「通知設定」（手動実行）の入力から保存"""
    groups = [name for key, name, _, _ in GROUPS if truthy(os.environ.get(f"IN_{key.upper()}", "false"))]
    save_conf(groups, TYPES)


def save_watch(uids):
    by = {e["uid"]: e for e in entries(DOCS / "data.json") or []}
    uids = [u for u in dict.fromkeys(uids) if re.fullmatch(r"[A-Za-z0-9]{6,40}", u)]
    w = {"uids": uids, "updated_at": dt.datetime.now(JST).isoformat(timespec="minutes")}
    WATCH.write_text(json.dumps(w, ensure_ascii=False, indent=1) + "\n", "utf-8")
    inject("watch", w)
    lines = [f"- {show_name(by[u]['title'])}（締切 {ymd(by[u].get('apply_end')) or '—'}）" for u in uids if u in by]
    print(f"検討中リマインド: {len(uids)} 件")
    body = "\n".join(lines) if lines else "対象なし（リマインドを停止）"
    post({"content": f"⭐ 検討中リマインドを更新しました（{len(uids)}件・毎朝8時・締切{REMIND_DAYS}日前から）\n{body}"[:1990]})


def cmd_set_issue():
    """ページの「GitHubで確定／反映」で作られた Issue 本文から保存"""
    body = os.environ.get("ISSUE_BODY", "")
    done = False
    m = re.search(r"<!--\s*fc-notify\s*(\{.*?\})\s*-->", body, re.S)
    if m:
        v = json.loads(m.group(1))
        save_conf([g for g in v.get("groups", []) if g in ALL_GROUPS], [t for t in v.get("types", []) if t in TYPES])
        done = True
    m = re.search(r"<!--\s*fc-watch\s*(\[.*?\])\s*-->", body, re.S)
    if m:
        save_watch([str(u) for u in json.loads(m.group(1))])
        done = True
    if not done:
        sys.exit("設定が見つかりません（ページのボタンから作成してください）")


def cmd_remind():
    """検討中のライブのうち、締切が REMIND_DAYS 日以内のものを Discord にリマインド"""
    try:
        uids = json.loads(WATCH.read_text("utf-8")).get("uids", [])
    except (OSError, ValueError):
        uids = []
    now = dt.datetime.now(JST)
    hits = []
    for e in entries(DOCS / "data.json") or []:
        if e["uid"] not in uids or not e.get("apply_end"):
            continue
        end = dt.datetime.fromisoformat(e["apply_end"]).astimezone(JST)
        days = (end.date() - now.date()).days
        if end > now and 0 <= days <= REMIND_DAYS:
            hits.append((end, days, e))
    print(f"検討中 {len(uids)} 件 / リマインド対象 {len(hits)} 件")
    if not hits:
        return
    hits.sort(key=lambda x: x[0])
    embeds = []
    for end, days, e in hits:
        em = embed(e)
        left = "本日締切" if days == 0 else "明日締切" if days == 1 else f"締切まであと{days}日"
        em["title"] = f"【{left}】{show_name(e.get('title', ''))}"[:256]
        em["description"] = f"⏰ 締切：{end.strftime('%Y/%m/%d')}\n" + em["description"]
        embeds.append(em)
    for i in range(0, len(embeds), 10):
        post({"content": f"⏰ 締切が近い検討中のライブが {len(hits)} 件あります（申込済みにしたら「GitHubで反映」でリマインドを止められます）" if i == 0 else "",
              "embeds": embeds[i:i + 10]})
        time.sleep(1)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "send":
        cmd_send(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 2 and sys.argv[1] == "set":
        cmd_set()
    elif len(sys.argv) >= 2 and sys.argv[1] == "set-issue":
        cmd_set_issue()
    elif len(sys.argv) >= 2 and sys.argv[1] == "remind":
        cmd_remind()
    else:
        sys.exit(__doc__)
