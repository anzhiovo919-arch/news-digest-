"""WxPusher 微信推送。"""
import os
import httpx


def _val(v, env):
    return v if v and not str(v).startswith("${") else os.getenv(env, "")


def compose_message(d, url):
    labels = d["category_labels"]
    lines = [f"# {d['title']}",
             f"> {d['window_start']} – {d['window_end']}（北京时间）· {d['source_count']} 家媒体 · {d['total_events']} 条", ""]
    if d.get("top"):
        lines.append("## 🔥 今日要闻")
        lines += [f"{i}. **{e['title_zh']}**" for i, e in enumerate(d["top"], 1)]
        lines.append("")
    for cat in d["category_order"]:
        evs = d["categories"].get(cat) or []
        if not evs:
            continue
        lines.append(f"## {labels.get(cat, cat)}")
        for e in evs:
            lines.append(f"- **{e['title_zh']}**（{' · '.join(e['sources'])}）")
            if e.get("summary"):
                lines.append(f"  {e['summary']}")
            if e.get("angle"):
                lines.append(f"  *{e['angle']}*")
        lines.append("")
    if d.get("keyword_hits"):
        lines.append("## ⭐ 关键词命中")
        lines += [f"- {e['title_zh']}" for e in d["keyword_hits"]]
        lines.append("")
    if d.get("weekly"):
        lines.append("## 📅 本周要闻回顾")
        lines += [f"- {w['date']} · {w['title']}" for w in d["weekly"]]
        lines.append("")
    if d.get("errors"):
        lines.append(f"⚠️ 抓取异常：{'；'.join(d['errors'])}\n")
    lines.append(f"👉 [查看完整版（含各方侧重与原文链接）]({url})")
    return "\n".join(lines)


def push_wechat(cfg, content, summary, url):
    token = _val(cfg["push"].get("app_token"), "WXPUSHER_APP_TOKEN")
    uid = _val(cfg["push"].get("uid"), "WXPUSHER_UID")
      if not token or not uid:
        raise RuntimeError("缺少 WXPUSHER_APP_TOKEN / WXPUSHER_UID")
    uids = [u.strip() for u in uid.replace("，", ",").split(",") if u.strip()]
    r = httpx.post("https://wxpusher.zjiecode.com/api/send/message",
                   json={"appToken": token, "content": content, "summary": summary[:100],
                         "contentType": 3, "uids": uids, "url": url}, timeout=30)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != 1000:
        raise RuntimeError(f"WxPusher 错误: {data}")
    return data
