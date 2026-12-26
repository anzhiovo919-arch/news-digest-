"""生成 H5 日报页、归档页、搜索索引。"""
import json, shutil
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent


def render_site(cfg, digest, data_dir, site_dir):
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    (site_dir / "digest").mkdir(parents=True, exist_ok=True)
    (site_dir / "data").mkdir(parents=True, exist_ok=True)

    (site_dir / "digest" / f"{digest['date']}.html").write_text(
        env.get_template("digest.html.j2").render(d=digest, root="..",cfg=cfg), encoding="utf-8")

    metas, search = [], []
    for p in sorted(data_dir.glob("digest-*.json"), reverse=True):
        d = json.loads(p.read_text(encoding="utf-8"))
        metas.append({"date": d["date"], "title": d["title"], "total": d["total_events"],
                      "sources": d["source_count"], "top": [t["title_zh"] for t in d.get("top", [])[:3]]})
        for cat, evs in d.get("categories", {}).items():
            for ev in evs:
                search.append({"date": d["date"], "key": ev["key"], "title": ev["title_zh"],
                               "summary": ev.get("summary", ""), "category": cat, "sources": ev.get("sources", [])})

    (site_dir / "data" / "search.json").write_text(json.dumps(search, ensure_ascii=False), encoding="utf-8")
    (site_dir / "index.html").write_text(
        env.get_template("index.html.j2").render(metas=metas, cfg=cfg, root=".",cfg=cfg), encoding="utf-8")

    assets = ROOT / "assets"
    if assets.exists():
        shutil.copytree(assets, site_dir / "assets", dirs_exist_ok=True)
