#!/usr/bin/env python3
"""build：抓取→聚类→摘要→渲染；push：微信推送。"""
import argparse, json, os, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from sources import collect_all
from llm import cluster_items, summarize_events
from render import render_site
from push import compose_message, push_wechat

TZ = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent
DATA, SITE = ROOT / "data", ROOT / "site"

LABELS = {"news": "时政国际", "business": "财经", "technology": "科技", "health": "健康",
          "earth": "环境与地球", "society": "社会", "sports": "体育", "culture": "文化"}
ORDER = ["news", "business", "technology", "health", "earth", "society", "sports", "culture"]


def load_config():
    raw = os.path.expandvars((ROOT / "config.yaml").read_text(encoding="utf-8"))
    return yaml.safe_load(raw)


def select_events(cfg, events):
    caps, max_n = cfg["select"]["per_category"], cfg["select"]["max_items"]
    for ev in events:
        ev["n_sources"] = len({it["source"] for it in ev["items"]})
    events.sort(key=lambda e: (-e["importance"], -e["n_sources"]))
    chosen, counts = [], {}
    for ev in events:
        c = ev["category"]
        if counts.get(c, 0) >= caps.get(c, 3):
            continue
        chosen.append(ev); counts[c] = counts.get(c, 0) + 1
        if len(chosen) >= max_n:
            break
    return chosen


def decorate(events):
    for ev in events:
        srcs, latest = [], None
        for it in ev["items"]:
            if it["source_label"] not in srcs:
                srcs.append(it["source_label"])
            if it["published_at"]:
                dt = datetime.fromisoformat(it["published_at"])
                latest = dt if (latest is None or dt > latest) else latest
        ev["sources"] = srcs
        ev["latest_time"] = latest.strftime("%m-%d %H:%M") if latest else ""


def build(cfg, end_mode):
    if os.getenv("WAIT_FOR_END") == "1":                     # 定时任务：等到 08:00 再抓
        target = datetime.now(TZ).replace(hour=8, minute=0, second=0, microsecond=0)
        while datetime.now(TZ) < target:
            time.sleep(10)
    now = datetime.now(TZ)
    if end_mode == "now":
        end = now
    else:
        end = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if now < end:
            end -= timedelta(days=1)
    start = end - timedelta(hours=24)
    print(f"窗口: {start.isoformat()} ~ {end.isoformat()}")

    items, errors, raw_count = collect_all(cfg, start, end)
    if not items:
        raise SystemExit("没有抓到任何资讯，请检查网络/源配置")

    events = select_events(cfg, summarize_events(cfg, cluster_items(cfg, items)))
    decorate(events)

    cats = {c: [] for c in ORDER}
    for ev in events:
        cats[ev["category"]].append(ev)
    top = sorted(events, key=lambda e: (-e["importance"], -len(e["sources"])))[:5]

    kws = [k for k in cfg.get("keywords", []) if k]
    hits = [ev for ev in events if any(k.lower() in (ev["title_zh"] + " " + ev["summary"]).lower() for k in kws)]

    weekend = now.weekday() >= 5
    weekly = []
    if weekend:
        for i in range(1, 7):
            dd = (now.date() - timedelta(days=i)).isoformat()
            fp = DATA / f"digest-{dd}.json"
            if fp.exists():
                prev = json.loads(fp.read_text(encoding="utf-8"))
                if prev.get("top"):
                    weekly.append({"date": dd, "title": prev["top"][0]["title_zh"]})

    digest = {
        "date": now.date().isoformat(),
        "title": ("周末合刊" if weekend else "每日简报") + f" · {now.month}月{now.day}日",
        "weekend": weekend, "generated_at": now.isoformat(timespec="minutes"),
        "window_start": start.strftime("%m-%d %H:%M"), "window_end": end.strftime("%m-%d %H:%M"),
        "raw_count": raw_count, "total_events": len(events),
        "source_count": len({it["source"] for ev in events for it in ev["items"]}),
        "top": [{"key": e["key"], "title_zh": e["title_zh"]} for e in top],
        "categories": cats, "category_order": ORDER, "category_labels": LABELS,
        "keyword_hits": [{"key": e["key"], "title_zh": e["title_zh"], "sources": e["sources"]} for e in hits],
        "keywords": kws, "weekly": weekly, "errors": errors,
    }
    DATA.mkdir(exist_ok=True)
    (DATA / f"digest-{digest['date']}.json").write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")
    render_site(cfg, digest, DATA, SITE)
    print(f"完成：{digest['date']}，{len(events)} 条事件，{digest['source_count']} 家媒体")


def push(cfg, force, edition):
    state_path = DATA / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    today = datetime.now(TZ).date().isoformat()
    p = DATA / f"digest-{today}.json"
    if not p.exists():
        files = sorted(DATA.glob("digest-*.json"))
        if not files:
            raise SystemExit("没有可推送的日报")
        p = files[-1]
    d = json.loads(p.read_text(encoding="utf-8"))
    date = d["date"]

    if edition == "extra" and not cfg["push"].get("allow_extra"):
        print("extra 推送未开启（push.allow_extra=false），跳过"); return
    if state.get("last_sent_date") == date and not force:
        print(f"{date} 已发送过，跳过（--force 可重发）"); return

    url = cfg["site"]["base_url"].rstrip("/") + f"/digest/{date}.html"
    summary = f"{date} 简报：" + "；".join(e["title_zh"] for e in d.get("top", [])[:2])
    resp = push_wechat(cfg, compose_message(d, url), summary, url)
    try:
        msg_id = resp["data"][0].get("messageId")
    except Exception:
        msg_id = None
    state.update({"last_sent_date": date, "message_id": msg_id, "edition": edition,
                  "sent_at": datetime.now(TZ).isoformat(timespec="seconds")})
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"推送成功：{date} messageId={msg_id}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="build", choices=["build", "push"])
    ap.add_argument("--end", default=os.getenv("WINDOW_END", "08:00"))
    ap.add_argument("--force", action="store_true", default=os.getenv("FORCE") == "1")
    ap.add_argument("--edition", default=os.getenv("EDITION", "morning"))
    a = ap.parse_args()
    cfg = load_config()
    build(cfg, a.end) if a.cmd == "build" else push(cfg, a.force, a.edition)
