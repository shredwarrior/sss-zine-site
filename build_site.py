"""
Build a complete, uploadable multi-page version of the SSS zine.

Strategy: the site is a self-contained SPA that renders every article
client-side from an inline data array (no network fetches). For each listed
article we load the real SPA, let it render that piece, then save the fully
rendered page to /t/{id}/index.html. Each saved page therefore ships:

  * the real rendered article HTML (so crawlers and first paint get content),
  * the site's own styles and scripts (so all client-side behaviour — audio,
    language toggle, footnotes, figures — keeps working unchanged),
  * a tiny head shim that maps the /t/{id}/ path to the SPA's #/t/{id} route,
    so the page boots straight to its own article,
  * SEO head tags (title, description, canonical, Open Graph).

Figure paths are rewritten to root-absolute so they resolve both in the
prerendered markup and when the SPA re-renders them from /t/{id}/.

The homepage (root index.html) is copied unchanged. agnes is unlisted in the
data, so it gets no page and stays reachable only by its direct hash link.

Usage:   python build_site.py          (from this repo, with Playwright + venv)
Output:  ./dist/  — the full site, ready to upload as one bundle.
"""

import hashlib
import html
import re
import shutil
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parent
DIST = REPO / "dist"
SITE = "https://systemforsubsonicskills.com"
VERIFY = "google8wV3KqzolU004Bx0j1CVt5zIgZFBakIHqraUOhEziLA.html"

ASSET_DIRS = ["anikin_fig_eng", "hangsi_fig", "rohit_fig", "print"]
FIG_DIRS = ["anikin_fig_eng", "hangsi_fig", "rohit_fig"]

# Injected on each article page: derive the SPA hash route from the folder path
# so the page renders its own article on load.
PATH_SHIM = (
    "<script>(function(){var m=location.pathname.match(/\\/t\\/([\\w-]+)\\/?/);"
    "if(m){if(!location.hash){location.hash='#/t/'+m[1];}"
    "addEventListener('load',function(){if(location.hash==='#/t/'+m[1]){"
    "history.replaceState(history.state,'',location.pathname+location.search);}});}"
    "})();</script>"
)

# Injected on every page: the SPA renders table-of-contents links as #/t/{id}
# hash routes and re-renders them on navigation. This keeps them pointing at the
# real standalone pages (/t/{id}/) both at first paint and after each re-render,
# so the site behaves as a connected multi-page site.
# Every in-page SPA route link (#/…) is rewritten to a root-absolute target so
# navigation works from inside a /t/{id}/ subdirectory instead of appending to
# it: pieces -> /t/{id}/, home (#/) -> /, anything else (e.g. #/about) -> /#/…
# so it loads the root SPA at that route. Footnote/jump anchors use #id (no
# slash) and JS handlers, so a[href^="#/"] never touches them.
LINK_FIX = (
    "<script>(function(){var t;"
    "function fix(){document.querySelectorAll('a[href^=\"#/\"]').forEach(function(a){"
    "var h=a.getAttribute('href');var m=h.match(/^#\\/t\\/([\\w-]+)/);"
    "if(m){a.setAttribute('href','/t/'+m[1]+'/');}"
    "else if(h==='#/'){a.setAttribute('href','/');}"
    "else{a.setAttribute('href','/'+h);}});}"
    "function sched(){clearTimeout(t);t=setTimeout(fix,0);}"
    "document.addEventListener('DOMContentLoaded',fix);"
    "new MutationObserver(sched).observe(document.documentElement,{childList:true,subtree:true});"
    "sched();})();</script>"
)

GA_ID = "G-LGKZNY58BL"
GA_SNIPPET = (
    '<script async src="https://www.googletagmanager.com/gtag/js?id=%s"></script>'
    "<script>window.dataLayer=window.dataLayer||[];"
    "function gtag(){dataLayer.push(arguments);}"
    "gtag('js',new Date());gtag('config','%s');</script>"
) % (GA_ID, GA_ID)

REWRITE_LINKS_JS = """() => {
    document.querySelectorAll('a[href^="#/"]').forEach(a => {
        const h = a.getAttribute('href');
        const m = h.match(/^#\\/t\\/([\\w-]+)/);
        if (m) a.setAttribute('href', '/t/' + m[1] + '/');
        else if (h === '#/') a.setAttribute('href', '/');
        else a.setAttribute('href', '/' + h);
    });
}"""


def strip_tags(s):
    return re.sub(r"<[^>]+>", "", s or "").strip()


def meta_head(title, desc, canonical):
    t = html.escape(title, quote=True)
    d = html.escape(desc, quote=True)[:300]
    return (
        '<meta name="description" content="%s">'
        '<link rel="canonical" href="%s">'
        '<meta name="robots" content="index,follow">'
        '<meta property="og:type" content="article">'
        '<meta property="og:title" content="%s">'
        '<meta property="og:description" content="%s">'
        '<meta property="og:url" content="%s">'
    ) % (d, canonical, t, d, canonical)


def absolutize_assets(doc):
    """Make figure references root-absolute so they resolve from /t/{id}/."""
    for d in FIG_DIRS:
        doc = re.sub(r'(["\'(])' + re.escape(d) + r'/', r"\g<1>/" + d + "/", doc)
    return doc


def inject_ga(doc):
    """Insert the GA4 tag as inert text after the first <head>, so it is never
    executed during the build (which would bake in GA's own injected tags)."""
    m = re.search(r"<head[^>]*>", doc, re.I)
    if not m:
        return doc
    i = m.end()
    return doc[:i] + GA_SNIPPET + doc[i:]


ASSET_THRESHOLD = 2000  # bytes; smaller inline blocks (e.g. the path shim) stay inline


def externalize(doc):
    """Move large inline <style>/<script> blocks into content-hashed files under
    /assets/ and reference them, so every page shares one cached copy. Returns
    (new_doc, {relpath: bytes}). Order and global-scope execution are preserved
    because each block becomes a classic external script/stylesheet in place."""
    assets = {}

    def stash(text, kind):
        h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        rel = "assets/%s/%s.%s" % (kind, h, "css" if kind == "css" else "js")
        assets[rel] = text.encode("utf-8")
        return rel

    out = []
    i = 0
    low = doc.lower()
    n = len(doc)
    while i < n:
        lt = doc.find("<", i)
        if lt == -1:
            out.append(doc[i:])
            break
        out.append(doc[i:lt])
        matched = False
        for tag, closing, kind in (("<style", "</style>", "css"),
                                    ("<script", "</script>", "js")):
            if low.startswith(tag, lt):
                open_end = doc.index(">", lt) + 1
                open_tag = doc[lt:open_end]
                if tag == "<script" and re.search(r"\ssrc\s*=", open_tag):
                    close = low.index(closing, open_end) + len(closing)
                    out.append(doc[lt:close])
                    i = close
                    matched = True
                    break
                close_start = low.index(closing, open_end)
                body = doc[open_end:close_start]
                close = close_start + len(closing)
                if len(body) >= ASSET_THRESHOLD:
                    rel = stash(body, kind)
                    if kind == "css":
                        out.append('<link rel="stylesheet" href="/%s">' % rel)
                    else:
                        out.append('<script src="/%s"></script>' % rel)
                else:
                    out.append(doc[lt:close])
                i = close
                matched = True
                break
        if not matched:
            out.append("<")
            i = lt + 1
    return "".join(out), assets


def discover_articles(page):
    return page.evaluate(
        """() => {
            let arr = null;
            for (const k of ['DATA','PIECES','pieces','data','ITEMS'])
                if (Array.isArray(window[k])) { arr = window[k]; break; }
            if (!arr && typeof byId === 'object') arr = Object.values(byId);
            return (arr || []).map(d => ({id: d.id, unlisted: !!d.unlisted}));
        }"""
    )


def article_meta(page, aid):
    return page.evaluate(
        """id => {
            const d = byId[id] || {};
            const pick = o => o ? (o.en || o.ko || '') : '';
            return {title: pick(d.title), bio: pick(d.bio),
                    name: pick(d.name), docTitle: document.title};
        }""",
        aid,
    )


def build_page(page, aid):
    page.goto((REPO / "index.html").as_uri() + "#/t/%s" % aid,
              wait_until="networkidle")
    page.wait_for_timeout(1200)

    m = article_meta(page, aid)
    title = m["docTitle"] or (m["name"] + ", " + m["title"])
    desc = strip_tags(m["bio"]) or strip_tags(m["title"])
    canonical = "%s/t/%s/" % (SITE, aid)

    page.evaluate(
        """args => {
            const [shim, linkfix, metaHtml] = args;
            const head = document.head || document.documentElement;
            head.insertAdjacentHTML('afterbegin', shim + linkfix + metaHtml);
        }""",
        [PATH_SHIM, LINK_FIX, meta_head(title, desc, canonical)],
    )
    page.evaluate(REWRITE_LINKS_JS)

    doc = absolutize_assets(page.content())
    doc, assets = externalize(doc)
    doc = inject_ga(doc)
    out = DIST / "t" / aid / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return {"id": aid, "title": title, "bytes": len(doc.encode("utf-8")),
            "assets": assets}


def write_assets(assets):
    for rel, data in assets.items():
        path = DIST / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)


def copy_statics():
    DIST.mkdir(exist_ok=True)
    if (REPO / VERIFY).exists():
        shutil.copy2(REPO / VERIFY, DIST / VERIFY)
    for d in ASSET_DIRS:
        src = REPO / d
        if src.exists():
            shutil.copytree(src, DIST / d, dirs_exist_ok=True)


def build_home(page):
    """Prerender the homepage (TOC) so the root URL is indexable too."""
    page.goto((REPO / "index.html").as_uri(), wait_until="networkidle")
    page.wait_for_timeout(1000)
    title = page.evaluate("() => document.title") or "System for Subsonic Skills"
    desc = ("System for Subsonic Skills (SSS) — a bilingual zine on voice, "
            "sound, and listening.")
    page.evaluate(
        """args => {
            const [head_html, metaHtml] = args;
            const head = document.head || document.documentElement;
            head.insertAdjacentHTML('afterbegin', head_html + metaHtml);
        }""",
        [LINK_FIX,
         meta_head(title, desc, SITE + "/").replace(
             '<meta property="og:type" content="article">',
             '<meta property="og:type" content="website">')],
    )
    page.evaluate(REWRITE_LINKS_JS)
    doc = absolutize_assets(page.content())
    doc, assets = externalize(doc)
    doc = inject_ga(doc)
    (DIST / "index.html").write_text(doc, encoding="utf-8")
    return len(doc.encode("utf-8")), assets


def write_readme(ids):
    lines = [
        "SSS — full static site bundle",
        "=============================",
        "",
        "This folder is the COMPLETE website. Upload everything here to the site",
        "root (the folder that currently holds index.html), preserving structure.",
        "",
        "Layout",
        "------",
        "  index.html                 Homepage (prerendered + live SPA)",
        "  t/<id>/index.html          One independent, indexable page per article",
        "  assets/                    Shared JS/CSS (cached across all pages)",
        "  anikin_fig_eng/ hangsi_fig/ rohit_fig/   Figures",
        "  print/                     Print editions",
        "  sitemap.xml  robots.txt    Crawl files",
        "  google...html              Search Console verification",
        "",
        "Articles in this build: " + ", ".join(ids),
        "(agnes is intentionally omitted: it is unlisted in the source data.)",
        "",
        "Google Analytics (GA4 %s) is already embedded in every page." % GA_ID,
        "",
        "After uploading",
        "---------------",
        "  1. Open https://systemforsubsonicskills.com/sitemap.xml to confirm it is live.",
        "  2. Google Search Console -> verify via the google...html file.",
        "  3. Search Console -> Sitemaps -> submit sitemap.xml.",
        "  4. URL Inspection -> request indexing for the homepage and a few /t/ pages.",
        "",
        "Rebuilding after a content change",
        "---------------------------------",
        "  The pages are generated from index.html by build_site.py:",
        "      python build_site.py",
        "  Re-run it whenever article content changes, then re-upload dist/.",
        "",
    ]
    (DIST / "README-upload.txt").write_text("\n".join(lines), encoding="utf-8")


def write_robots():
    (DIST / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n\nSitemap: %s/sitemap.xml\n" % SITE,
        encoding="utf-8",
    )


def write_sitemap(ids):
    urls = [(SITE + "/", "weekly", "1.0")]
    for aid in ids:
        urls.append(("%s/t/%s/" % (SITE, aid), "monthly", "0.8"))
    urls.append((SITE + "/print/anikin_en_quarter.html", "yearly", "0.3"))
    urls.append((SITE + "/print/anikin_ko_quarter.html", "yearly", "0.3"))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, freq, pri in urls:
        lines += ["  <url>", "    <loc>%s</loc>" % loc,
                  "    <changefreq>%s</changefreq>" % freq,
                  "    <priority>%s</priority>" % pri, "  </url>"]
    lines.append("</urlset>")
    (DIST / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    if DIST.exists():
        shutil.rmtree(DIST)
    copy_statics()
    made = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.goto((REPO / "index.html").as_uri(), wait_until="networkidle")
        page.wait_for_timeout(800)
        arts = discover_articles(page)
        listed = [a["id"] for a in arts if a["id"] and not a["unlisted"]]
        print("articles:", ", ".join("%s%s" % (a["id"], "*" if a["unlisted"] else "")
                                      for a in arts))
        all_assets = {}
        hb, ha = build_home(page)
        all_assets.update(ha)
        print("  /  (%.2f MB page)  homepage" % (hb / 1e6))
        for aid in listed:
            info = build_page(page, aid)
            all_assets.update(info["assets"])
            made.append(aid)
            print("  t/%s/  (%.2f MB page)  %s" % (aid, info["bytes"] / 1e6, info["title"]))
        b.close()
    write_assets(all_assets)
    write_robots()
    write_sitemap(made)
    write_readme(made)
    asset_mb = sum(len(v) for v in all_assets.values()) / 1e6
    print("shared assets: %d files, %.2f MB total" % (len(all_assets), asset_mb))
    print("sitemap: %d article urls -> dist/" % len(made))


if __name__ == "__main__":
    main()
