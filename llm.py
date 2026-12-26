"""跨语言聚类 + 分类 + 中文摘要（OpenAI 兼容接口）。"""
import json, os, re
import httpx

CATS = {"news", "business", "technology", "health", "earth", "society", "sports", "culture"}


def _val(v, env, default):
    return v if v and not str(v).startswith("${") else (os.getenv(env) or default)


def _chat(cfg, messages, max_tokens=None):
    base = str(_val(cfg["llm"].get("base_url"), "LLM_BASE_URL", "https://api.deepseek.com")).rstrip("/")
    key = _val(cfg["llm"].get("api_key"), "LLM_API_KEY", "")
    model = _val(cfg["llm"].get("model"), "LLM_MODEL", "deepseek-chat")
    body = {"model": model, "messages": messages,
            "temperature": cfg["llm"].get("temperature", 0.2),
            "max_tokens": int(max_tokens or cfg["llm"].get("max_tokens", 8000)),
            "response_format": {"type": "json_object"}}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    r = httpx.post(base + "/chat/completions", headers=headers, json=body, timeout=180)
    if r.status_code >= 400:                       # 兼容不支持 json_object 的模型
        body.pop("response_format", None)
        r = httpx.post(base + "/chat/completions", headers=headers, json=body, timeout=180)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _json(txt):
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (txt or "").strip())
    try:
        return json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def _clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _item(it):
    return {"source": it.source, "source_label": it.source_label, "title": it.title,
            "url": it.url, "published_at": it.published_at.isoformat(), "snippet": it.snippet}


def cluster_items(cfg, items):
    payload = [{"id": it.id, "src": it.source_label, "title": it.title[:120], "snip": (it.snippet or "")[:90]} for it in items]
    system = "你是严谨的中文新闻编辑，只输出 JSON，不输出任何解释。"
    user = (
        f"下面是过去24小时来自多家权威媒体的新闻条目，共 {len(payload)} 条。\n"
        "请完成：1) 把报道同一事件的条目合并（包括中英文媒体对同一事件的报道）；"
        "2) 写一个准确中性的中文标题（≤28字）；"
        "3) 归类：news=时政/国际, business=财经, technology=科技, health=健康, earth=环境/气候/地球, society=社会, sports=体育, culture=文化；"
        "4) importance 取 1-5 整数（5=影响最大的头条）。\n"
        "硬性规则：只能使用给定 id；每个 id 最多一次；不确定就分开；不得编造；"
        '只输出 JSON：{"events":[{"title_zh":"...","category":"news","importance":4,"item_ids":["bbc-xxxxxxxxxx"]}]}\n'
        "条目：" + json.dumps(payload, ensure_ascii=False)
    )
    data = _json(_chat(cfg, [{"role": "system", "content": system}, {"role": "user", "content": user}]))
    by_id, used, events = {it.id: it for it in items}, set(), []
    for e in data.get("events", []):
        ids = [i for i in e.get("item_ids", []) if i in by_id and i not in used]
        if not ids:
            continue
        used.update(ids)
        try:
            imp = max(1, min(5, int(e.get("importance", 3))))
        except Exception:
            imp = 3
        events.append({"title_zh": _clean(e.get("title_zh") or by_id[ids[0]].title)[:60],
                       "category": e.get("category") if e.get("category") in CATS else "news",
                       "importance": imp, "items": [_item(by_id[i]) for i in ids]})
    for it in items:                                  # 保障覆盖：未归类条目单独成事件
        if it.id not in used:
            events.append({"title_zh": it.title[:60], "category": it.category or "news",
                           "importance": 2, "items": [_item(it)]})
    return events


def summarize_events(cfg, events):
    for i, ev in enumerate(events, 1):
        ev["key"] = f"e{i}"
    system = "你是严谨的中文新闻摘要编辑，只输出 JSON。"
    for idx in range(0, len(events), 8):
        chunk = events[idx:idx + 8]
        payload = [{"key": ev["key"], "title": ev["title_zh"], "category": ev["category"],
                    "items": [{"src": it["source_label"], "title": it["title"][:100], "snip": (it["snippet"] or "")[:150]} for it in ev["items"]]}
                   for ev in chunk]
        user = (
            '请为每个事件写摘要，只输出 JSON：{"summaries":[{"key":"e1","summary":"...","angle":"..."}]}\n'
            "要求：summary 为中文 80–150 字，只依据所给标题与摘要，不得添加素材中没有的事实/数字/时间/引语，素材不足时只做标题级概述；"
            "angle 仅在事件有≥2家媒体时用≤60字说明各家侧重（如“BBC 侧重…；半岛电视台侧重…”），无法判断则留空；不评价、不推测。\n"
            "事件：" + json.dumps(payload, ensure_ascii=False)
        )
        data = _json(_chat(cfg, [{"role": "system", "content": system}, {"role": "user", "content": user}]))
        smap = {s.get("key"): s for s in data.get("summaries", [])}
        for ev in chunk:
            s = smap.get(ev["key"], {})
            ev["summary"] = _clean(s.get("summary"))[:400] or ev["title_zh"]
            ev["angle"] = _clean(s.get("angle"))[:120]
    return events
