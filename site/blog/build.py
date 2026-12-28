#!/usr/bin/env python3
"""Build the SD-DC blog: site/blog/posts/*.md -> static pages, index, RSS, sitemap, llms.txt and the home page strip.

    uvx --with markdown python site/blog/build.py          # needs python-markdown; ffmpeg for the link-preview crop

Each post is site/blog/posts/<yyyy-mm-dd>-<slug>.md with front matter between --- lines:
    title, date (YYYY-MM-DD), description, image (path under site/, e.g. img/pipe_demo.png), tags (comma list),
    optional image_alt, optional og_crop "x,y,w,h" (pixels in the source image, about 1.9:1).
It becomes site/blog/<yyyy-mm-dd>-<slug>/index.html with og.png (1200x630) beside it. Posts dated after today are
skipped unless --include-future. Everything written is committed; GitHub Pages only uploads site/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import pathlib
import re
import shutil
import subprocess
import tomllib

import markdown

BLOG = pathlib.Path(__file__).resolve().parent
SITE = BLOG.parent
CFG = tomllib.loads((SITE / "sitekit.toml").read_text())["site"]
BASE = CFG["url"].rstrip("/") + "/"          # https://sinkers.github.io/sd-dc/
FEED = BASE + "blog/feed.xml"
AUTHOR = CFG.get("author", "")
OG_W, OG_H = 1200, 630

STRIP_START, STRIP_END = "<!-- blog:latest -->", "<!-- /blog:latest -->"
LLMS_START, LLMS_END = "<!-- blog:llms -->", "<!-- /blog:llms -->"
RSS_LINK = f'<link rel="alternate" type="application/rss+xml" title="SD-DC blog" href="{FEED}">'


# ---------------------------------------------------------------- posts

def parse(path: pathlib.Path) -> dict:
    text = path.read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise SystemExit(f"{path}: no front matter")
    meta = {}
    for line in m.group(1).splitlines():
        if line.strip():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    for k in ("title", "date", "description", "image"):
        if not meta.get(k):
            raise SystemExit(f"{path}: front matter needs {k}")
    slug = path.stem
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+", slug) or not slug.startswith(meta["date"]):
        raise SystemExit(f"{path}: file name must be <date>-<slug>.md and match date {meta['date']}")
    if not (SITE / meta["image"]).exists():
        raise SystemExit(f"{path}: image {meta['image']} not found under site/")
    body = markdown.markdown(text[m.end():], extensions=["fenced_code", "tables", "attr_list"])
    return {**meta, "slug": slug, "date": dt.date.fromisoformat(meta["date"]),
            "tags": [t.strip() for t in meta.get("tags", "").split(",") if t.strip()],
            "url": f"{BASE}blog/{slug}/", "body": body, "src": path}


def og_image(p: dict) -> str:
    """1200x630 link-preview image beside the post (a crop of the figure when og_crop is given)."""
    out = BLOG / p["slug"] / "og.png"
    src = SITE / p["image"]
    crop = p.get("og_crop")
    if crop:   # front matter is x,y,w,h; ffmpeg's crop filter takes w:h:x:y
        x, y, w, h = (int(v) for v in crop.split(","))
    vf = (f"crop={w}:{h}:{x}:{y}," if crop else "") + \
         f"scale={OG_W}:{OG_H}:force_original_aspect_ratio=increase,crop={OG_W}:{OG_H}"
    if shutil.which("ffmpeg"):
        if not out.exists() or out.stat().st_mtime < max(src.stat().st_mtime, p["src"].stat().st_mtime):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-vf", vf, str(out)], check=True)
    if out.exists():
        return f"{p['url']}og.png"
    print(f"  {p['slug']}: no ffmpeg, link preview uses the full figure")
    return BASE + p["image"]


# ---------------------------------------------------------------- pages

CSS = """
:root{--bg:#f6f7f9;--surface:#fff;--ink:#14181f;--muted:#5b6573;--line:#dde1e7;--accent:#1f6fd1;--code:#eef1f5;
--shadow:0 1px 2px rgba(20,24,31,.06),0 4px 16px rgba(20,24,31,.05)}
@media (prefers-color-scheme:dark){:root{--bg:#0e1116;--surface:#161b22;--ink:#e6e9ee;--muted:#9aa4b2;--line:#2a313c;
--accent:#5b9df0;--code:#1d232c;--shadow:0 1px 2px rgba(0,0,0,.4)}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
a{color:var(--accent);text-decoration-thickness:1px;text-underline-offset:2px}
code,pre{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em}
code{background:var(--code);padding:.1em .35em;border-radius:4px;overflow-wrap:anywhere}
pre{background:var(--code);padding:14px 16px;border-radius:8px;overflow-x:auto;line-height:1.5}pre code{background:none;padding:0;overflow-wrap:normal}
header.top{border-bottom:1px solid var(--line);background:var(--surface)}
header.top .wrap{display:flex;align-items:center;gap:20px;height:56px}
.wrap{max-width:760px;margin:0 auto;padding:0 16px}
.brand{font-weight:700;letter-spacing:.02em;color:var(--ink);text-decoration:none}
nav{margin-left:auto;display:flex;gap:18px}nav a{color:var(--muted);text-decoration:none;font-size:15px}nav a:hover{color:var(--ink)}
main{padding:28px 0 48px}h1{font-size:2rem;line-height:1.2;margin:.2em 0 .3em}h2,h3{line-height:1.3;margin-top:1.8em}
.meta{color:var(--muted);font-size:15px}.tags span{display:inline-block;background:var(--code);border-radius:999px;padding:0 10px;margin-right:6px;font-size:13px}
img{max-width:100%;height:auto;border:1px solid var(--line);border-radius:8px;background:#fff}
p>em:only-child{display:block;color:var(--muted);font-size:15px;margin-top:-.6em}
.post-list{list-style:none;padding:0;margin:0}.post-list li{display:flex;gap:16px;padding:18px 0;border-bottom:1px solid var(--line)}
.post-list img{width:168px;aspect-ratio:1200/630;object-fit:cover;flex:none}.post-list h2{margin:0 0 4px;font-size:1.2rem}
.post-list p{margin:4px 0 0}@media (max-width:560px){.post-list li{flex-direction:column}.post-list img{width:100%}}
footer{border-top:1px solid var(--line);color:var(--muted);font-size:14px;padding:18px 0 32px}
"""


def page(*, title, description, url, image, body, head_extra="", og_type="website"):
    e = html.escape
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{url}">
{RSS_LINK}
<meta property="og:site_name" content="{e(CFG['name'])}">
<meta property="og:type" content="{og_type}">
<meta property="og:url" content="{url}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(description)}">
<meta property="og:image" content="{image}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(title)}">
<meta name="twitter:description" content="{e(description)}">
<meta name="twitter:image" content="{image}">
{head_extra}<style>{CSS}</style>
</head>
<body>
<header class="top"><div class="wrap"><a class="brand" href="{BASE}">SD-DC</a>
<nav aria-label="Site"><a href="{BASE}blog/">Blog</a><a href="{FEED}">RSS</a><a href="https://github.com/{CFG['repo']}">GitHub</a></nav></div></header>
<main><div class="wrap">
{body}
</div></main>
<footer><div class="wrap">SD-DC · code under the <a href="https://github.com/{CFG['repo']}/blob/main/LICENSE">MIT licence</a> ·
<a href="{BASE}blog/">all posts</a> · <a href="{FEED}">RSS feed</a></div></footer>
</body>
</html>
"""


def nice(d: dt.date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def write_post(p: dict) -> None:
    e = html.escape
    img = og_image(p)
    ld = {"@context": "https://schema.org", "@type": "BlogPosting", "headline": p["title"],
          "description": p["description"], "datePublished": p["date"].isoformat(), "image": img,
          "url": p["url"], "mainEntityOfPage": p["url"], "keywords": p["tags"],
          "author": {"@type": "Person", "name": AUTHOR},
          "publisher": {"@type": "Organization", "name": CFG["name"], "url": BASE}}
    head = (f'<meta property="article:published_time" content="{p["date"].isoformat()}">\n'
            + "".join(f'<meta property="article:tag" content="{e(t)}">\n' for t in p["tags"])
            + f'<script type="application/ld+json">{json.dumps(ld)}</script>\n')
    tags = "".join(f"<span>{e(t)}</span>" for t in p["tags"])
    body = (f'<article><p class="meta"><a href="{BASE}blog/">Blog</a> · <time datetime="{p["date"]}">{nice(p["date"])}</time>'
            f' · {e(AUTHOR)}</p>\n<h1>{e(p["title"])}</h1>\n<p class="meta tags">{tags}</p>\n{p["body"]}\n</article>')
    out = BLOG / p["slug"] / "index.html"
    out.write_text(page(title=p["title"], description=p["description"], url=p["url"], image=img, body=body,
                        head_extra=head, og_type="article"))


def write_index(posts: list[dict]) -> None:
    e = html.escape
    items = "".join(
        f'<li><a href="{p["slug"]}/"><img src="{p["slug"]}/og.png" alt="" loading="lazy"></a><div>'
        f'<h2><a href="{p["slug"]}/">{e(p["title"])}</a></h2><p class="meta"><time datetime="{p["date"]}">{nice(p["date"])}</time></p>'
        f'<p>{e(p["description"])}</p></div></li>\n' for p in posts) or "<li>No posts yet.</li>"
    body = (f'<h1>SD-DC blog</h1><p class="meta">Notes on building open data centre design tools an AI agent can call. '
            f'One post a week. <a href="feed.xml">RSS</a>.</p>\n<ul class="post-list">\n{items}</ul>')
    desc = "Weekly notes on SD-DC: open data centre design tools an AI agent can call, with checks that decide."
    img = f"{posts[0]['url']}og.png" if posts else BASE + CFG["image"]
    (BLOG / "index.html").write_text(page(title="SD-DC blog", description=desc, url=BASE + "blog/", image=img, body=body))


def write_feed(posts: list[dict]) -> None:
    e = html.escape
    now = email.utils.format_datetime(dt.datetime.now(dt.timezone.utc))
    items = "".join(f"""  <item>
    <title>{e(p['title'])}</title>
    <link>{p['url']}</link>
    <guid isPermaLink="true">{p['url']}</guid>
    <pubDate>{email.utils.format_datetime(dt.datetime.combine(p['date'], dt.time(0), dt.timezone.utc))}</pubDate>
    <description>{e(p['description'])}</description>
    <content:encoded><![CDATA[{absolute(p['body'], p['url'])}]]></content:encoded>
{''.join(f'    <category>{e(t)}</category>{chr(10)}' for t in p['tags'])}  </item>
""" for p in posts)
    (BLOG / "feed.xml").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>SD-DC blog</title>
  <link>{BASE}blog/</link>
  <atom:link href="{FEED}" rel="self" type="application/rss+xml"/>
  <description>Weekly notes on SD-DC: open data centre design tools an AI agent can call.</description>
  <language>en-au</language>
  <lastBuildDate>{now}</lastBuildDate>
{items}</channel>
</rss>
""")


def absolute(body: str, url: str) -> str:
    """Relative src/href made absolute so feed readers resolve them."""
    from urllib.parse import urljoin
    return re.sub(r'(src|href)="(?!https?:|#|mailto:)([^"]+)"', lambda m: f'{m[1]}="{urljoin(url, m[2])}"', body)


# ---------------------------------------------------------------- site files outside blog/

def write_sitemap(posts: list[dict]) -> None:
    f = SITE / "sitemap.xml"
    old = dict(re.findall(r"<loc>([^<]+)</loc><lastmod>([^<]+)</lastmod>", f.read_text())) if f.exists() else {}
    urls = {u: m for u, m in old.items() if not u.startswith(BASE + "blog/")}
    urls.setdefault(BASE, dt.date.today().isoformat())
    if posts:   # the home page shows the latest posts, so it changes when one is added
        urls[BASE] = max(urls[BASE], max(p["date"] for p in posts).isoformat())
        urls[BASE + "blog/"] = max(p["date"] for p in posts).isoformat()
    for p in posts:
        urls[p["url"]] = p["date"].isoformat()
    rows = "".join(f"  <url><loc>{u}</loc><lastmod>{m}</lastmod></url>\n" for u, m in urls.items())
    f.write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n<!-- generated by sitekit; blog entries by site/blog/build.py -->\n'
                 f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{rows}</urlset>\n')


def splice(text: str, start: str, end: str, block: str, before: str) -> str:
    """Replace the marked block, or insert it before the first `before`."""
    new = f"{start}\n{block}\n{end}"
    if start in text:
        return re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: new, text, flags=re.S)
    i = text.index(before)
    return text[:i] + new + "\n\n" + text[i:]


def write_llms(posts: list[dict]) -> None:
    f = SITE / "llms.txt"
    rows = "\n".join(f"- [{p['title']}]({p['url']}) ({p['date']}): {p['description']}" for p in posts)
    block = f"## Blog\n\nWeekly posts on how the tools work. Feed: {FEED}\n\n{rows or '- No posts yet.'}"
    f.write_text(splice(f.read_text(), LLMS_START, LLMS_END, block, "<!-- generated by sitekit -->"))


def write_home(posts: list[dict]) -> None:
    f = SITE / "index.html"
    t = f.read_text()
    if RSS_LINK not in t:
        t = t.replace("</head>", RSS_LINK + "\n</head>", 1)
    if '<a href="blog/">Blog</a>' not in t:
        t = t.replace('<a href="https://github.com/sinkers/sd-dc">GitHub</a>\n    </nav>',
                      '<a href="blog/">Blog</a>\n      <a href="https://github.com/sinkers/sd-dc">GitHub</a>\n    </nav>', 1)
    e = html.escape
    cards = "".join(f'      <li><a href="blog/{p["slug"]}/"><img src="blog/{p["slug"]}/og.png" alt="" loading="lazy">'
                    f'<b>{e(p["title"])}</b></a><span>{nice(p["date"])} · {e(p["description"])}</span></li>\n'
                    for p in posts[:3])
    block = f"""<section id="blog" class="blog-strip">
  <div class="wrap">
    <h2>Latest posts</h2>
    <ul>
{cards or '      <li>No posts yet.</li>\n'}    </ul>
    <p><a href="blog/">All posts</a> · <a href="blog/feed.xml">RSS</a></p>
  </div>
  <style>
  .blog-strip{{padding:36px 0;border-top:1px solid var(--line)}}
  .blog-strip ul{{list-style:none;padding:0;margin:0;display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(260px,1fr))}}
  .blog-strip li{{background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden;box-shadow:var(--shadow)}}
  .blog-strip li a{{display:block;color:var(--ink);text-decoration:none}}
  .blog-strip img{{display:block;width:100%;aspect-ratio:1200/630;object-fit:cover;border-bottom:1px solid var(--line)}}
  .blog-strip b{{display:block;padding:10px 14px 0}}.blog-strip li span{{display:block;padding:4px 14px 12px;color:var(--muted);font-size:14px}}
  </style>
</section>"""
    f.write_text(splice(t, STRIP_START, STRIP_END, block, "</main>"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--include-future", action="store_true", help="also publish posts dated after today")
    a = ap.parse_args()
    today = dt.date.today()
    posts = sorted((parse(f) for f in (BLOG / "posts").glob("*.md")), key=lambda p: (p["date"], p["slug"]), reverse=True)
    skipped = [p["slug"] for p in posts if p["date"] > today and not a.include_future]
    posts = [p for p in posts if p["slug"] not in skipped]
    for d in BLOG.iterdir():   # remove pages whose source is gone or not yet due
        if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+", d.name) and d.name not in {p["slug"] for p in posts}:
            shutil.rmtree(d)
    for p in posts:
        (BLOG / p["slug"]).mkdir(exist_ok=True)
        write_post(p)
    write_index(posts)
    write_feed(posts)
    write_sitemap(posts)
    write_llms(posts)
    write_home(posts)
    print(f"blog: {len(posts)} published" + (f", {len(skipped)} not yet due: {', '.join(skipped)}" if skipped else ""))


if __name__ == "__main__":
    main()
