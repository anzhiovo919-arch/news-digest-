"""10 家媒体采集适配器：RSS + 页面抓取。"""
import hashlib, re, sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser, httpx
from bs4 import BeautifulSoup
from dateutil import parser as dtparser

TZ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


@dataclass
class Item:
    source: str
    source_label: str
    title: str
    url: str
    published_at: datetime
    snippet: str = ""
    lang: str = "zh"
    category: str = "news"

    @property
    def id(self):
        return f"{self.source}-{hashlib.md5(self.url.encode()).hexdigest()[:10]}"


def clean_text(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", s).strip()


SUFFIX = re.compile(r"\s*[-_|—]\s*(央视网|新京报|新华网|中国新闻网|人民网|BBC|Al Jazeera|Reuters|AP News|The Guardian).*$")


def clean_title(s):
    return SUFFIX.sub("", clean_text(s)).strip()


def parse_dt(v):
    if not v:
        return None
    v = str(v).strip().replace("年", "-").replace("月", "-").replace("日", " ").replace("/", "-")
    try:
        dt = dtparser.parse(v, fuzzy=True)
    except Exception:
        return None
    return (dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt).astimezone(TZ)


def resp_text(r):
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = "utf-8"
    return r.text


def date_from_url(url):
    for pat in (r"/(\d{4})/(\d{2})/(\d{2})/", r"/(\d{4})/(\d{2})-(\d{2})/", r"/(\d{4})(\d{2})(\d{2})/"):
        m = re.search(pat, url)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=TZ)
            except ValueError:
                pass
    return None


def fetch_meta(client, url):
    try:
        r = client.get(url, timeout=20); r.raise_for_status()
        html = resp_text(r)
        soup = BeautifulSoup(html, "lxml")
        title = (soup.find("meta", attrs={"property": "og:title"}) or {}).get("content") \
            or (soup.title.string if soup.title and soup.title.string else "")
        desc = ""
        for attrs in ({"property": "og:description"}, {"name": "description"}):
            tag = soup.find("meta", attrs=attrs)
            if tag and tag.get("content"):
                desc = tag["content"]; break
        dt = None
        for pat in (r'"datePublished"\s*:\s*"([^"]+)"', r'"dateModified"\s*:\s*"([^"]+)"',
                    r'"(?:publishTime|pubDate|publish_time)"\s*:\s*"([^"]+)"',
                    r'(20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}日?[ T]?\d{1,2}:\d{2}(?::\d{2})?)'):
            m = re.search(pat, html)
            if m:
                dt = parse_dt(m.group(1))
                if dt:
                    break
        return {"title": clean_title(title), "desc": clean_text(desc), "dt": dt}
    except Exception:
        return {}


def collect_rss(client, feeds, source, label, lang):
    items = []
    for f in feeds:
        url, cat = (f["url"], f.get("category", "news")) if isinstance(f, dict) else (f, "news")
        try:
            r = client.get(url); r.raise_for_status()
            for e in feedparser.parse(r.content).entries:
                title, link = clean_title(e.get("title", "")), (e.get("link") or "").strip()
                if not title or not link:
                    continue
                dt = None
                for k in ("published_parsed", "updated_parsed"):
                    if e.get(k):
                        dt = datetime(*e[k][:6], tzinfo=timezone.utc).astimezone(TZ); break
                if dt is None:
                    dt = datetime.now(TZ)
                if source in ("reuters", "ap"):
                    title = re.sub(r"\s*[-–—]\s*(Reuters|Associated Press|AP News|AP)\s*$", "", title)
                snip = clean_text(e.get("summary", "") or e.get("description", ""))
                items.append(Item(source, label, title, link, dt, snip[:300], lang, cat))
        except Exception as ex:
            print(f"[warn] {label} feed failed {url}: {ex}", file=sys.stderr)
    return items


def collect_html(client, pages, pattern, source, label, max_items=12):
    found, rx = {}, re.compile(pattern)
    for page in pages:
        if len(found) >= max_items:
            break
        try:
            r = client.get(page); r.raise_for_status()
            soup = BeautifulSoup(resp_text(r), "lxml")
        except Exception:
            continue
        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("javascript:", "#")):
                continue
            url = urljoin(page, href).split("?")[0]
            if not rx.search(url):
                continue
            title = clean_title(a.get("title") or a.get_text(" ", strip=True))
            if len(title) < 6 or url in found:
                continue
            found[url] = title
            if len(found) >= max_items:
                break
    items = []
    for url, title in found.items():
        meta = fetch_meta(client, url)
        dt = meta.get("dt") or date_from_url(url) or datetime.now(TZ)
        final = meta.get("title") if len(meta.get("title", "")) > len(title) else title
        items.append(Item(source, label, final, url, dt, (meta.get("desc") or "")[:300], "zh", "news"))
    return items


def collect_people(client, cfg):
    today = datetime.now(TZ).date()
    items, rx = [], re.compile(r"paper\.people\.com\.cn/rmrb/pc/content/\d{6}/\d{2}/content_\d+\.html")
    for node in cfg["sources"]["people"].get("nodes", ["01"]):
        page = f"http://paper.people.com.cn/rmrb/pc/layout/{today:%Y%m}/{today:%d}/node_{node}.html"
        try:
            r = client.get(page); r.raise_for_status()
            soup = BeautifulSoup(resp_text(r), "lxml")
        except Exception:
            continue
        for a in soup.find_all("a", href=True):
            url = urljoin(page, a["href"].strip()).split("?")[0]
            if not rx.search(url):
                continue
            title = clean_title(a.get_text(" ", strip=True))
            if len(title) < 6 or any(i.url == url for i in items):
                continue
            items.append(Item("people", "人民日报", title, url,
                              datetime(today.year, today.month, today.day, 5, 0, tzinfo=TZ), "", "zh", "news"))
            if len(items) >= 12:
                break
    for it in items[:8]:
        meta = fetch_meta(client, it.url)
        if meta.get("desc"):
            it.snippet = meta["desc"][:300]
    return items


def collect_chinanews(client, cfg):
    conf = cfg["sources"]["chinanews"]
    items = collect_rss(client, [{"url": u} for u in conf.get("rss", [])], "chinanews", "中国新闻网", "zh")
    if len(items) < 8:
        items += collect_html(client, conf.get("pages", []),
                              r"chinanews\.com\.cn/[a-z]{2,6}/\d{4}/\d{2}-\d{2}/\d+\.shtml",
                              "chinanews", "中国新闻网", 12)
    return items


def collect_all(cfg, start, end):
    client = httpx.Client(follow_redirects=True, timeout=30,
                          headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    s, errors, raw = cfg["sources"], [], []

    def run(name, fn):
        try:
            got = fn(); raw.extend(got); print(f"[src] {name}: {len(got)}")
        except Exception as ex:
            errors.append(f"{name} 抓取失败({type(ex).__name__})")
            print(f"[src] {name} ERROR: {ex}", file=sys.stderr)

    run("BBC", lambda: collect_rss(client, s["bbc"]["feeds"], "bbc", "BBC", "en"))
    run("半岛电视台", lambda: collect_rss(client, s["aljazeera"]["feeds"], "aljazeera", "半岛电视台", "en"))
    run("卫报", lambda: collect_rss(client, s["theguardian"]["feeds"], "theguardian", "卫报", "en"))
    run("路透社", lambda: collect_rss(client, s["reuters"]["feeds"], "reuters", "路透社", "en"))
    run("美联社", lambda: collect_rss(client, s["ap"]["feeds"], "ap", "美联社", "en"))
    run("人民日报", lambda: collect_people(client, cfg))
    run("央视网", lambda: collect_html(client, s["cctv"]["pages"],
                                      r"news\.cctv\.com/\d{4}/\d{2}/\d{2}/ARTI[0-9A-Za-z]+\.shtml",
                                      "cctv", "央视网", 14))
    run("新京报", lambda: collect_html(client, s["bjnews"]["pages"],
                                      r"bjnews\.com\.cn/detail/\d+\.html", "bjnews", "新京报", 12))
    run("新华社", lambda: collect_html(client, s["xinhua"]["pages"],
                                      r"news\.cn/(?:[a-z0-9\-]+/)?\d{8}/[0-9a-f]{32}/c\.html",
                                      "xinhua", "新华社", 14))
    run("中国新闻网", lambda: collect_chinanews(client, cfg))

    limits, buckets = cfg.get("limits", {}), {}
    for it in raw:
        key = (it.source, re.sub(r"[\W_]+", "", it.title).lower())
        buckets.setdefault(it.source, {}).setdefault(key, it)

    items = []
    for source, bucket in buckets.items():
        vals = [it for it in bucket.values() if start <= it.published_at < end]
        vals.sort(key=lambda x: x.published_at, reverse=True)
        items.extend(vals[: limits.get(source, 15)])
    items.sort(key=lambda x: x.published_at, reverse=True)
    return items, errors, len(raw)
