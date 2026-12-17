"""
Generate static, crawlable "shadow" pages for each zine article.

The live site is a hash-route SPA (…/#/t/{id}) so Google only sees the
homepage. These shadow pages are plain HTML files, one per article, each
with a real URL, a unique <title>/description, a canonical tag, the
article's real text, and a link into the live SPA. They are pure add-ons:
nothing here edits or depends on index.html at runtime.

Usage:  python make_shadow_pages.py
Output: ./a/{id}.html  and a refreshed ./sitemap.xml
"""

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "index.html"
OUT_DIR = ROOT / "a"
SITE = "https://systemforsubsonicskills.com"

# Articles we expose. agnes is unlisted in the data, so we leave it hidden.
WANTED = ["hangsi", "ghost2", "anikin", "aditya", "boryeon", "rohit"]

# Articles whose full text also lives as real, crawlable print pages.
PRINT_PAGES = {
    "anikin": [
        ("English (print edition)", "/print/anikin_en_quarter.html"),
        ("한국어 (인쇄판)", "/print/anikin_ko_quarter.html"),
    ],
}


def read_js_string(src, pos):
    """Read one JS string literal (single or double quoted) starting at the
    quote char at `src[pos]`. Returns (text, index_after_closing_quote)."""
    quote = src[pos]
    i = pos + 1
    out = []
    while i < len(src):
        c = src[i]
        if c == "\\":
            out.append(src[i + 1])
            i += 2
            continue
        if c == quote:
            return "".join(out), i + 1
        out.append(c)
        i += 1
    return "".join(out), i


def find_block(src, article_id):
    """Return the substring of the article object for a given id, from its
    `id:'...'` up to the start of the next `id:'...'` (or a bit past the end)."""
    start = src.index("id:'%s'" % article_id)
    nxt = re.search(r"\n\s*id:'[A-Za-z0-9_\-]+'", src[start + 5:])
    end = start + 5 + nxt.start() if nxt else start + 60000
    return src[start:end]


def get_pair(block, field):
    """Extract {ko:'…', en:'…'} for a top-level field. Returns {'ko':.., 'en':..}."""
    m = re.search(field + r"\s*:\s*\{", block)
    if not m:
        return {"ko": "", "en": ""}
    region = block[m.end():]
    out = {}
    for lang in ("ko", "en"):
        lm = re.search(r"\b%s\s*:\s*['\"]" % lang, region)
        if not lm:
            out[lang] = ""
            continue
        text, _ = read_js_string(region, lm.end() - 1)
        out[lang] = text
    return out


def match_bracket(src, open_pos):
    """Given the index of an opening '[' , return index just after its match,
    respecting quoted strings (so brackets inside strings don't count)."""
    depth = 0
    i = open_pos
    while i < len(src):
        c = src[i]
        if c in "'\"":
            _, i = read_js_string(src, i)
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


ASSET_RE = re.compile(r"\.(png|jpe?g|svg|gif|webp|mp3|wav|m4a|aac|mp4|webm|pdf)\b", re.I)


def is_asset_or_token(text):
    """True for strings that are asset paths or terse layout tokens, not prose."""
    t = text.strip()
    if not t:
        return True
    if ASSET_RE.search(t):
        return True
    if "/" in t and " " not in t:
        return True
    return False


def strings_in(segment):
    """String *values* in a segment, in order. Object keys (a string
    immediately followed by ':') and asset paths are skipped, so object
    shapes like {"h":"…"}, {"verse":[…]}, {"img":"…"} contribute only prose."""
    out = []
    i = 0
    while i < len(segment):
        c = segment[i]
        if c in "'\"":
            text, j = read_js_string(segment, i)
            rest = segment[j:]
            stripped = rest.lstrip()
            is_key = stripped.startswith(":")
            if not is_key and not is_asset_or_token(text):
                out.append(text)
            i = j
            continue
        i += 1
    return out


def get_body(block):
    """Pull the ko/en paragraph strings out of body:{ ko:[...], en:[...] }.
    Handles both quoted ("ko":) and unquoted (ko:) keys. Objects such as
    {verse:[…]}/{gap:'…'} simply contribute their strings, which is fine for
    indexable text."""
    m = re.search(r"body\s*:\s*\{", block)
    if not m:
        return {"ko": [], "en": []}
    out = {"ko": [], "en": []}
    for lang in ("ko", "en"):
        km = re.search(r"['\"]?%s['\"]?\s*:\s*\[" % lang, block[m.end():])
        if not km:
            continue
        open_pos = m.end() + km.end() - 1  # index of the '['
        end = match_bracket(block, open_pos)
        out[lang] = strings_in(block[open_pos + 1:end - 1])
    return out


def strip_tags_to_text(s):
    return re.sub(r"<[^>]+>", "", s).strip()


def is_prose(s):
    """Keep real paragraphs; drop terse labels like 'v1', '식', footnote digits."""
    t = strip_tags_to_text(s)
    if len(t) < 4:
        return False
    if re.fullmatch(r"v?\d+", t):
        return False
    return True


def paras(items):
    return "\n".join(
        "    <p>%s</p>" % p for p in items if is_prose(p)
    )


PAGE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_en} · SSS</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{site}/a/{id}.html">
<meta property="og:type" content="article">
<meta property="og:title" content="{title_en} · SSS">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{site}/a/{id}.html">
<style>
  body{{margin:0;padding:2rem 1.25rem;max-width:720px;margin:0 auto;
    font:16px/1.65 -apple-system,BlinkMacSystemFont,sans-serif;color:#111;background:#fff}}
  h1{{font-size:1.5rem;line-height:1.3;margin:0 0 .25rem}}
  h2{{font-size:1.05rem;margin:2rem 0 .5rem;color:#333}}
  .meta{{color:#666;margin:0 0 1.5rem}}
  .read{{display:inline-block;margin:1.5rem 0;padding:.6rem 1rem;
    border:1px solid #111;border-radius:6px;text-decoration:none;color:#111}}
  section{{margin-bottom:2rem}}
  a{{color:#06c}}
</style>
</head>
<body>
  <h1>{title_en}</h1>
  <p class="meta">{name_en} — {role_en}</p>
  <a class="read" href="{site}/#/t/{id}">Read in the zine →</a>

  <section>
    <h2>About</h2>
    <p>{bio_en}</p>
  </section>
{body_en_block}

  <hr>

  <section lang="ko">
    <h1>{title_ko}</h1>
    <p class="meta">{name_ko} — {role_ko}</p>
    <h2>소개</h2>
    <p>{bio_ko}</p>
  </section>
{body_ko_block}
{print_block}
  <p><a href="{site}/#/t/{id}">→ 지네에서 전체 보기 / Open the full piece in the zine</a></p>
</body>
</html>
"""


def esc(s):
    return html.escape(s, quote=True)


def attr(s):
    return esc(strip_tags_to_text(s))[:300]


def main():
    src = INDEX.read_text(encoding="utf-8")
    OUT_DIR.mkdir(exist_ok=True)
    made = []
    hub_rows = []
    for aid in WANTED:
        block = find_block(src, aid)
        name = get_pair(block, "name")
        role = get_pair(block, "role")
        title = get_pair(block, "title")
        bio = get_pair(block, "bio")
        body = get_body(block)

        body_en_block = ""
        if body["en"]:
            body_en_block = '\n  <section>\n    <h2>Text</h2>\n%s\n  </section>' % paras(body["en"])
        body_ko_block = ""
        if body["ko"]:
            body_ko_block = '\n  <section lang="ko">\n    <h2>본문</h2>\n%s\n  </section>' % paras(body["ko"])

        print_block = ""
        if aid in PRINT_PAGES:
            links = "\n".join(
                '    <li><a href="%s%s">%s</a></li>' % (SITE, href, esc(label))
                for label, href in PRINT_PAGES[aid]
            )
            print_block = (
                '\n  <section>\n    <h2>Full text / 전문</h2>\n    <ul>\n%s\n    </ul>\n  </section>'
                % links
            )

        page = PAGE.format(
            lang="en",
            site=SITE,
            id=aid,
            title_en=esc(title["en"]) or aid,
            title_ko=esc(title["ko"]),
            name_en=esc(name["en"]),
            name_ko=esc(name["ko"]),
            role_en=esc(role["en"]),
            role_ko=esc(role["ko"]),
            bio_en=bio["en"],
            bio_ko=bio["ko"],
            desc=attr(bio["en"]) or attr(title["en"]),
            body_en_block=body_en_block,
            body_ko_block=body_ko_block,
            print_block=print_block,
        )
        (OUT_DIR / ("%s.html" % aid)).write_text(page, encoding="utf-8")
        made.append(aid)
        hub_rows.append(
            '  <li><a href="%s/a/%s.html">%s</a> — %s</li>'
            % (SITE, aid, esc(title["en"]) or aid, esc(name["en"]))
        )
        print("wrote a/%s.html  (body paras: en=%d ko=%d)"
              % (aid, len(body["en"]), len(body["ko"])))

    write_hub(hub_rows)
    write_sitemap(made)


def write_hub(rows):
    page = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Articles · SSS — System for Subsonic Skills</title>
<meta name="description" content="Readable article pages from System for Subsonic Skills (SSS).">
<link rel="canonical" href="{site}/a/">
<style>
  body{{margin:0 auto;max-width:720px;padding:2rem 1.25rem;
    font:16px/1.65 -apple-system,BlinkMacSystemFont,sans-serif;color:#111;background:#fff}}
  a{{color:#06c}} li{{margin:.5rem 0}}
</style>
</head>
<body>
  <h1>System for Subsonic Skills — Articles</h1>
  <p>Readable versions of each piece. <a href="{site}/">Open the zine →</a></p>
  <ul>
{rows}
  </ul>
</body>
</html>
""".format(site=SITE, rows="\n".join(rows))
    (OUT_DIR / "index.html").write_text(page, encoding="utf-8")
    print("wrote a/index.html")


def write_sitemap(ids):
    urls = [(SITE + "/", "weekly", "1.0"), (SITE + "/a/", "weekly", "0.6")]
    for aid in ids:
        urls.append(("%s/a/%s.html" % (SITE, aid), "monthly", "0.8"))
    urls.append((SITE + "/print/anikin_en_quarter.html", "yearly", "0.3"))
    urls.append((SITE + "/print/anikin_ko_quarter.html", "yearly", "0.3"))

    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, freq, pri in urls:
        lines.append("  <url>")
        lines.append("    <loc>%s</loc>" % loc)
        lines.append("    <changefreq>%s</changefreq>" % freq)
        lines.append("    <priority>%s</priority>" % pri)
        lines.append("  </url>")
    lines.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote sitemap.xml  (%d urls)" % len(urls))


if __name__ == "__main__":
    main()
