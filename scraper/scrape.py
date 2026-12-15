"""Hello! Project FC（upfc.jp）のニュース一覧から、チケット受付の記事だけを抜き出して
docs/data.json に書き出す。@ufi_fc の X 投稿はこの記事へのリンクなので、元記事を直接読む。

使い方: python scraper/scrape.py [--pages N] [--refresh-days D]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.upfc.jp/helloproject/"
LIST_URL = BASE + "news_list.php?@pg={pg}&@tbl={tbl}"
DETAIL_URL = BASE + "news_detail.php?@uid={uid}"
TABLES = {"concert": "コンサート", "event": "イベント"}
JST = dt.timezone(dt.timedelta(hours=9))
OUT = Path(__file__).resolve().parent.parent / "docs" / "data.json"
NOTIFY = OUT.with_name("notify.json")
WATCHF = OUT.with_name("watch.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (personal FC ticket list; low-frequency)"}
WAIT = 1.5  # 1リクエストごとの待ち秒数（サイトに負荷をかけない）

# タイトルに含まれていれば「受付のお知らせ」とみなす
INCLUDE = re.compile(r"受付|先行|当日券|開催決定|販売のお知らせ|抽選")
# 受付ではない記事
EXCLUDE = re.compile(r"リセール|払い戻し|払戻|配信|グッズ|中止|延期|変更のお知らせ|当選発表|結果")

BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "table", "ul", "ol", "dt", "dd"}
DATE_RE = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日")
TIME_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})|(\d{1,2})\s*時(?:\s*(\d{1,2})\s*分)?")


# ---------------------------------------------------------------- 取得
def get(session: requests.Session, url: str) -> str:
    for attempt in range(3):
        try:
            r = session.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            r.encoding = "utf-8"
            time.sleep(WAIT)
            return r.text
        except requests.RequestException as e:
            print(f"  retry {attempt + 1}: {url} ({e})", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"failed: {url}")


def parse_list(html: str, tbl: str) -> list[dict]:
    """一覧ページの指定タブ（concert / event）の記事を返す。"""
    soup = BeautifulSoup(html, "lxml")
    ctg = {"concert": "ctg02", "event": "ctg01"}[tbl]
    box = soup.select_one(f'.news_list_wrap[data-category="{ctg}"]') or soup
    items = []
    for a in box.select("ul.news_ul li a"):
        href = a.get("href", "")
        m = re.search(r"news_detail\.php\?@uid=([A-Za-z0-9]+)", href)
        if not m:
            continue
        date_p = a.select_one(".news__date")
        title_p = a.select_one(".news__txt")
        if not (date_p and title_p):
            continue
        posted = re.search(r"\d{4}\.\d{2}\.\d{2}", date_p.get_text())
        items.append({
            "uid": m.group(1),
            "title": title_p.get_text(strip=True),
            "posted": posted.group(0).replace(".", "-") if posted else None,
        })
    return items


def is_application(title: str) -> bool:
    return bool(INCLUDE.search(title)) and not EXCLUDE.search(title)


# ---------------------------------------------------------------- 本文の解析
def article(html: str):
    soup = BeautifulSoup(html, "lxml")
    art = soup.select_one(".contents_detail_inner")
    if art is None:
        return "", None
    for br in art.find_all("br"):
        br.replace_with("\n")
    for t in art.find_all(BLOCK):
        t.insert_before("\n")
        t.insert_after("\n")
    lines = [l.strip() for l in art.get_text("").replace("　", " ").split("\n")]
    return "\n".join(l for l in lines if l), art


def labeled(text: str, *labels: str) -> str | None:
    """「■申込期間：...」のような見出し付きの値を、改行で分かれていてもまとめて返す。"""
    for label in labels:
        m = re.search(rf"(?:^|\n)[■●◆・]?\s*{label}\s*[：:]\s*\n?(.+?)(?=\n[■●◆【＜]|\n※|\Z)", text, re.S)
        if m:
            # 値は見出しの直後の1行（見出しと値が改行で分かれている場合はその次の行）
            v = m.group(1).strip().split("\n")[0].strip()
            if v:
                return v[:300]
    return None


def to_dt(y: int, mo: int, d: int, tm: tuple[int, int] | None) -> dt.datetime:
    h, mi = tm or (23, 59)
    if h >= 24:
        return dt.datetime(y, mo, d, 23, 59, tzinfo=JST) + dt.timedelta(hours=h - 23, minutes=-59 + mi)
    return dt.datetime(y, mo, d, h, mi, tzinfo=JST)


def parse_datetimes(s: str, base_year: int) -> list[dt.datetime]:
    """'2026年12月8日（火）18時～12月22日（火）12時' → [開始, 終了]。年の省略・年またぎに対応。"""
    out: list[dt.datetime] = []
    year = base_year
    matches = list(DATE_RE.finditer(s))
    for i, m in enumerate(matches):
        y = int(m.group(1)) if m.group(1) else year
        mo, d = int(m.group(2)), int(m.group(3))
        if not m.group(1) and out and (mo, d) < (out[-1].month, out[-1].day):
            y = out[-1].year + 1
        year = y
        seg_end = matches[i + 1].start() if i + 1 < len(matches) else len(s)
        seg = s[m.end():seg_end]
        tm = None
        t = TIME_RE.search(seg)
        if t:
            tm = (int(t.group(1)), int(t.group(2))) if t.group(1) else (int(t.group(3)), int(t.group(4) or 0))
        try:
            out.append(to_dt(y, mo, d, tm))
        except ValueError:
            pass
    return out


def iso(d: dt.datetime | None) -> str | None:
    return d.isoformat(timespec="minutes") if d else None


def classify(title: str, category: str) -> tuple[str, str]:
    """(受付種別, 公演種別)"""
    if "当日券予約" in title:
        kind = "当日券予約"
    elif "当日券" in title:
        kind = "当日券"
    elif "NEXT" in title:
        kind = "NEXT先行"
    elif m := re.search(r"(\d)次受付", title):
        kind = f"FC{m.group(1)}次受付"
    elif "追加受付" in title:
        kind = "追加受付"
    elif "先々行" in title:
        kind = "先々行"
    else:
        kind = "FC先行"
    if "バースデー" in title:
        show = "バースデー"
    elif re.search(r"FCイベント|ファンクラブイベント|会員限定イベント|トーク", title):
        show = "FCイベント"
    elif category == "コンサート" or re.search(r"コンサート|ライブ|Live|LIVE|ツアー|Tour", title):
        show = "コンサート"
    else:
        show = "イベント"
    return kind, show


PREFS = ("北海道 青森 岩手 宮城 秋田 山形 福島 茨城 栃木 群馬 埼玉 千葉 東京 神奈川 新潟 富山 石川 福井 山梨 長野 "
         "岐阜 静岡 愛知 三重 滋賀 京都 大阪 兵庫 奈良 和歌山 鳥取 島根 岡山 広島 山口 徳島 香川 愛媛 高知 福岡 "
         "佐賀 長崎 熊本 大分 宮崎 鹿児島 沖縄").split()
_P = "|".join(sorted(PREFS, key=len, reverse=True))  # 「東京」を「京都」より先に当てる
PREF_RE = re.compile(rf"[（(【]\s*({_P})[都道府県]?|({_P})[都道府県]")


def find_pref(text: str | None) -> str | None:
    """会場欄の「（東京）」「（大阪府大阪市…）」「兵庫県立…」などから都道府県を取り出す。"""
    if not text:
        return None
    m = PREF_RE.search(text)
    return (m.group(1) or m.group(2)) if m else None


def extract_shows(text: str, base_year: int) -> tuple[list[dict], list[str]]:
    """公演情報ブロック（注意事項より前）から日程・開場/開演・会場を拾う。"""
    head = re.split(r"【注意事項】|【受付方法】|【ご注意】|【チケット", text)[0]
    lines = head.split("\n")
    shows: list[dict] = []
    raw: list[str] = []
    venue_default = labeled(head, "会場")
    pref_default = find_pref(venue_default)
    if venue_default:
        venue_default = re.sub(r"[（(][^）)]{12,}[）)]", "", venue_default).strip()
    in_sched = False
    for ln in lines:
        is_sched_label = re.search(r"日程|公演日時|公演日", ln)
        has_date = DATE_RE.search(ln)
        has_time = re.search(r"開場|開演", ln)
        if is_sched_label:
            in_sched = True
        if not (is_sched_label or (in_sched and (has_date or has_time)) or (has_date and has_time)):
            if in_sched and re.match(r"[●■◆]", ln):
                in_sched = False
            continue
        raw.append(ln)
        if has_date:
            ds = parse_datetimes(ln, base_year)
            if not ds:
                continue
            # 「【東京】2027年3月3日（水）NHKホール 開場17:30」形式の会場
            rest = DATE_RE.split(ln)[-1]
            rest = re.sub(r"^[（(][^)）]*[)）]", "", rest)
            rest = re.split(r"開場|開演|\d{1,2}[:：]\d{2}", rest)[0].strip(" 　/／、,")
            pref = re.search(r"【([^】]+)】", ln)
            venue = re.sub(r"[（(][^）)]{12,}[）)]", "", rest).strip() or None
            if venue and pref and pref.group(1) not in venue:
                venue = f"{venue}（{pref.group(1)}）"
            pref = find_pref(ln) if venue else None
            shows.append({"date": ds[0].date().isoformat(), "venue": venue or venue_default,
                          "pref": pref or (pref_default if not venue else find_pref(venue)), "times": []})
        if has_time and shows and not ln.startswith("※"):
            op = re.search(r"開場\s*(\d{1,2})\s*[:：]\s*(\d{2})", ln) or re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})\s*開場", ln)
            st = re.search(r"開演\s*(\d{1,2})\s*[:：]\s*(\d{2})", ln) or re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})\s*開演", ln)
            if not (op or st):
                continue
            shows[-1]["times"].append({
                "open": f"{int(op.group(1)):02d}:{op.group(2)}" if op else None,
                "start": f"{int(st.group(1)):02d}:{st.group(2)}" if st else None,
            })
    # 重複除去
    seen, uniq = set(), []
    for s in shows:
        key = (s["date"], s["venue"], json.dumps(s["times"]))
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return uniq, raw[:12]


def parse_detail(html: str, item: dict, category: str) -> dict:
    text, art = article(html)
    base_year = int((item.get("posted") or "2026")[:4])
    kind, show = classify(item["title"], category)

    period_s = labeled(text, "申込期間", "受付期間", "予約受付期間")
    period = parse_datetimes(period_s, base_year) if period_s else []
    deadline_s = labeled(text, "申込締切", "受付締切")
    if not period and deadline_s:
        period = [None] + parse_datetimes(deadline_s, base_year)[:1]

    shows, sched_raw = extract_shows(text, base_year)
    lottery_s = labeled(text, "当選・落選確認期間", "当落確認期間", "当選発表")
    pay_s = labeled(text, "入金締切日", "入金締切")
    price_s = labeled(text, "チケット料金", "チケット代金")
    if not price_s:
        m = re.search(r"【チケット代金】\n(.+)", text)
        price_s = m.group(1) if m else None
    m = re.search(r"(?:^|\n)[●■◆]?\s*出演者?\s*[：:]\s*\n?(.+)", text)
    cast_s = m.group(1).strip()[:120] if m else None

    apply_url = None
    images = []
    if art is not None:
        for a in art.find_all("a", href=True):
            if "event_info.php" in a["href"]:
                apply_url = urllib.parse.urljoin(BASE, a["href"])
                break
        if not apply_url:  # 外部プレイガイドでの受付（「お申込みはこちらから」のリンク）
            for a in art.find_all("a", href=True):
                parent = a.find_parent(["p", "div", "li"])
                if "こちら" in a.get_text() and parent and "申込" in parent.get_text() and a["href"].startswith("http"):
                    apply_url = a["href"]
                    break
        for img in art.find_all("img", src=True):
            src = img["src"]
            if "説明文" in urllib.parse.unquote(src):
                continue
            images.append(urllib.parse.urljoin(BASE, src))

    m = re.search(r"[『「]([^』」]{2,60})[』」]", item["title"])
    keyword = (m.group(1) if m else item["title"]).strip()
    x_search = "https://x.com/search?" + urllib.parse.urlencode({"q": f"from:ufi_fc {keyword[:40]}", "f": "live"})

    pay_d = parse_datetimes(pay_s, base_year) if pay_s else []
    lottery_d = parse_datetimes(lottery_s, base_year) if lottery_s else []
    return {
        "uid": item["uid"],
        "title": item["title"],
        "posted": item.get("posted"),
        "category": category,
        "kind": kind,
        "show_type": show,
        "cast": cast_s,
        "apply_start": iso(period[0]) if len(period) >= 1 and period[0] else None,
        "apply_end": iso(period[-1]) if len(period) >= 2 else None,
        "apply_text": period_s or deadline_s,
        "lottery_start": iso(lottery_d[0]) if lottery_d else None,
        "lottery_text": lottery_s,
        "payment_deadline": iso(pay_d[0]) if pay_d else None,
        "price": price_s,
        "shows": shows,
        "schedule_text": sched_raw,
        "images": images[:3],
        "url": DETAIL_URL.format(uid=item["uid"]),
        "apply_url": apply_url,
        "x_search_url": x_search,
    }


# ---------------------------------------------------------------- メイン
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=2, help="各タブの何ページ目まで読むか（1ページ約15件）")
    ap.add_argument("--refresh-days", type=int, default=21, help="この日数以内の記事は毎回読み直す（更新対応）")
    ap.add_argument("--keep-days", type=int, default=180, help="この日数より古い掲載日の記事はデータから外す")
    ap.add_argument("--from-dir", help="（テスト用）保存済み HTML を読む")
    args = ap.parse_args()

    old = {}
    if OUT.exists():
        old = {e["uid"]: e for e in json.loads(OUT.read_text("utf-8")).get("entries", [])}

    now = dt.datetime.now(JST)
    s = requests.Session()
    found: dict[str, tuple[dict, str]] = {}
    for tbl, cat in TABLES.items():
        for pg in range(1, args.pages + 1):
            html = get(s, LIST_URL.format(pg=pg, tbl=tbl))
            items = parse_list(html, tbl)
            print(f"list {tbl} p{pg}: {len(items)} items")
            for it in items:
                if is_application(it["title"]):
                    found.setdefault(it["uid"], (it, cat))

    entries = dict(old)
    for uid, (it, cat) in found.items():
        posted = dt.date.fromisoformat(it["posted"]) if it.get("posted") else now.date()
        fresh = (now.date() - posted).days <= args.refresh_days
        if uid in old and not fresh and old[uid].get("title") == it["title"]:
            continue
        try:
            html = get(s, DETAIL_URL.format(uid=uid))
            entries[uid] = parse_detail(html, it, cat)
            print(f"  detail {uid} {it['title'][:40]}")
        except Exception as e:  # 1件の失敗で全体を止めない
            print(f"  ! {uid}: {e}", file=sys.stderr)

    cutoff = (now - dt.timedelta(days=args.keep_days)).date().isoformat()
    kept = [e for e in entries.values() if (e.get("posted") or "9999") >= cutoff]
    kept.sort(key=lambda e: (e.get("posted") or "", e["uid"]), reverse=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    changed = not old or [*old.values()] != kept
    prev = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    payload = {
        "source": BASE + "news_list.php",
        # updated_at: 内容が変わった時刻 / checked_at: 最後に確認した時刻（毎回更新）
        "updated_at": now.isoformat(timespec="minutes") if changed else prev.get("updated_at"),
        "checked_at": now.isoformat(timespec="minutes"),
        # Discord通知の設定（ページの「通知設定」表示用）
        "notify": json.loads(NOTIFY.read_text("utf-8")) if NOTIFY.exists() else None,
        "watch": json.loads(WATCHF.read_text("utf-8")) if WATCHF.exists() else None,
        "entries": kept,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), "utf-8")
    # 外部から読み込む用の軽量版（改行・不要項目なし）
    slim_keys = ("lottery_text", "schedule_text")
    slim = dict(payload, entries=[{k: v for k, v in e.items() if k not in slim_keys} for e in kept])
    OUT.with_name("data.min.json").write_text(json.dumps(slim, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"{'changed' if changed else 'no change'}: {len(kept)} entries -> {OUT}")

if __name__ == "__main__":
    main()
