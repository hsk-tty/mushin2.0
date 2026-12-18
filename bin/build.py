#!/usr/bin/env python3
"""Build the site into dist/: one man page.

  /                    HUGO(1): name, experience, rationale, contact
  /404.html            "No manual entry for ..."
  /sitemap.xml, /robots.txt, /version.txt

Reads   content/site.json     structured sections on the home page
        content/rationale.md  RATIONALE section (Markdown)
        templates/*.html      base (head, sticky bar, footer), home
Writes  dist/

Usage   python3 bin/build.py              build once
        python3 bin/build.py --watch      rebuild whenever a source file changes
        python3 bin/build.py --serve      serve dist/ on http://localhost:3000

Standard library only, so it runs anywhere — locally and in CI — with no
pip install. Bad input fails the build instead of silently going live.
"""

import base64
import hashlib
import html
import http.server
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"
CONTENT = ROOT / "content"
DIST = ROOT / "dist"
STAGE = ROOT / ".dist-stage"   # a build renders here first; dist/ only changes if it succeeds
OUT = STAGE
SITE_URL = "https://hugo-sk.com"

STATIC_FILES = ("styles.css", "app.js")
STATIC_DIRS = ("fonts", "pdfs")
WATCHED = ("content", "templates", "styles.css", "app.js", "bin/build.py")

# Runs before first paint: the saved theme (no flash of the wrong palette)
# and the .js flag.
# Its hash goes into the CSP, so any edit here is picked up automatically.
PREPAINT = ('(function(){var d=document.documentElement,t;d.classList.add("js");'
            'try{t=localStorage.getItem("hsk.theme")}catch(e){}'
            'if(t==="light"||t==="dark")d.dataset.theme=t;})();')

FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E"
           "%3Crect width='16' height='16' fill='%231B1B1A'/%3E%3Ctext x='8' y='12.5' "
           "font-family='monospace' font-size='13' font-weight='700' text-anchor='middle' "
           "fill='%23F6F5F1'%3Eh%3C/text%3E%3C/svg%3E")


class BuildError(Exception):
    pass


def esc(s):
    return html.escape(str(s), quote=True)


# ------------------------------------------------------------------- markdown

def _inline(s):
    s = esc(s)
    codes = []

    def keep(m):
        codes.append("<code>" + m.group(1) + "</code>")
        return f"\x00{len(codes) - 1}\x00"

    s = re.sub(r"`([^`]+)`", keep, s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r'<img src="\2" alt="\1" loading="lazy">', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


def markdown(text):
    """Headings, paragraphs, lists, fenced code, quotes, rules, inline code,
    bold/italic, links and images. A quote that starts with `NOTE:`
    (or WARNING:/TIP:) becomes a callout box. A block starting with `<` is
    passed through as raw HTML."""
    out, para, lines, i = [], [], text.splitlines(), 0

    def flush():
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("```"):
            flush()
            lang = s[3:].strip()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            cls = f' class="language-{esc(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>" + esc("\n".join(code)) + "</code></pre>")
        elif not s:
            flush()
        elif s.startswith("<") and not para:
            block = []
            while i < len(lines) and lines[i].strip():
                block.append(lines[i])
                i += 1
            out.append("\n".join(block))
            continue
        elif re.match(r"^#{1,4}\s", s):
            flush()
            level = min(max(len(s) - len(s.lstrip("#")), 2), 4)
            out.append(f"<h{level}>" + _inline(s.lstrip("#").strip()) + f"</h{level}>")
        elif re.match(r"^(-{3,}|\*{3,})$", s):
            flush()
            out.append("<hr>")
        elif s.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            m = re.match(r"^(NOTE|WARNING|TIP):?\s*", quote[0]) if quote else None
            if m:
                quote[0] = quote[0][m.end():]
                out.append(f'<aside class="note"><span class="note-h">{m.group(1)}</span>'
                           + markdown("\n".join(quote)) + "</aside>")
            else:
                out.append("<blockquote>" + markdown("\n".join(quote)) + "</blockquote>")
            continue
        elif re.match(r"^([-*+]|\d+[.)])\s", s):
            flush()
            ordered = bool(re.match(r"^\d", s))
            items = []
            while i < len(lines) and re.match(r"^\s*([-*+]|\d+[.)])\s", lines[i]):
                items.append(re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", lines[i]))
                i += 1
                while i < len(lines) and lines[i].startswith("  ") and lines[i].strip() \
                        and not re.match(r"^\s*([-*+]|\d+[.)])\s", lines[i]):
                    items[-1] += " " + lines[i].strip()
                    i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join("<li>" + _inline(x) + "</li>" for x in items) + f"</{tag}>")
            continue
        else:
            para.append(s)
        i += 1
    flush()
    return "\n".join(out)


def fill(template, values, name):
    """{{key}} placeholders; an unfilled one is a build error, not a blank."""
    def sub(m):
        if m.group(1) not in values:
            raise BuildError(f"{name}: nothing to fill {{{{{m.group(1)}}}}} with")
        return str(values[m.group(1)])
    return re.sub(r"\{\{(\w+)\}\}", sub, template)


# ---------------------------------------------------------------------- model

def load_site():
    path = CONTENT / "site.json"
    try:
        site = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise BuildError(f"content/site.json: {e}")
    for field in ("page", "domain", "handle", "name", "tagline", "degrees", "description", "nav",
                  "experience", "otherWork", "education", "skills", "certifications",
                  "languages", "awards", "cvPdf", "links"):
        if field not in site:
            raise BuildError(f"content/site.json: missing '{field}' (an empty list is fine)")
    for key in ("experience", "otherWork", "education"):
        for e in site[key]:
            for field in ("dates", "org"):
                if not e.get(field):
                    raise BuildError(f"content/site.json: an entry in '{key}' is missing '{field}'")
    for key in ("skills", "certifications", "languages", "awards"):
        for e in site[key]:
            if not e.get("term") or not e.get("desc"):
                raise BuildError(f"content/site.json: an entry in '{key}' needs 'term' and 'desc'")
    return site


def load_rationale():
    path = CONTENT / "rationale.md"
    if not path.is_file():
        raise BuildError("content/rationale.md: file not found")
    return markdown(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- pages

class Site:
    def __init__(self, site):
        self.site = site
        self.base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        digest = hashlib.sha1()
        for f in STATIC_FILES:
            digest.update((ROOT / f).read_bytes())
        self.v = digest.hexdigest()[:8]
        sha = base64.b64encode(hashlib.sha256(PREPAINT.encode()).digest()).decode()
        self.csp = (f"default-src 'self'; script-src 'self' 'sha256-{sha}'; style-src 'self'; "
                    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
                    "base-uri 'self'; form-action 'none'")

    def page(self, path, title, description, main, section, nav_prefix, body_class,
             og_type="website", root=None):
        """Write dist/<path>. `root` is the path back to the site root
        (relative by default; "/" for pages served at any URL, like 404)."""
        if root is None:
            root = "../" * path.count("/")
        url = SITE_URL + "/" + (path[: -len("index.html")] if path.endswith("index.html") else path)
        nav = "".join(f'<a href="{nav_prefix}#{n["id"]}" data-target="{n["id"]}">{esc(n["label"])}</a>'
                      for n in self.site["nav"])
        out = fill(self.base, {
            "root": root, "title": esc(title), "description": esc(description), "url": esc(url),
            "og_type": og_type, "icon": FAVICON, "csp": self.csp, "prepaint": PREPAINT,
            "v": self.v, "page": esc(self.site["page"]), "section": esc(section), "nav": nav,
            "main": main, "body_class": body_class, "domain": esc(self.site["domain"]),
            "updated": date.today().isoformat(), "home": root or "./",
        }, f"{path} (templates/base.html)")
        target = OUT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(out, encoding="utf-8")


def entries(items):
    """Dated entries (jobs, schooling): `dates  org  role`, an optional dim
    note, bullet points, and optional nested roles (several roles at one org)."""
    out = []

    def points(e):
        ps = e.get("points") or []
        return f'<ul class="dash">{"".join(f"<li>{esc(p)}</li>" for p in ps)}</ul>' if ps else ""

    for e in items:
        note = f'<p class="entry-note dim">{esc(e["note"])}</p>' if e.get("note") else ""
        roles = "".join(
            f'<div class="role"><div class="entry-head"><span class="when dim">{esc(r["dates"])}</span>'
            f'<span>{esc(r["role"])}</span></div>{points(r)}</div>'
            for r in e.get("roles") or [])
        role = f'<span>{esc(e["role"])}</span>' if e.get("role") else ""
        out.append(f'<div class="entry"><div class="entry-head"><span class="when dim">{esc(e["dates"])}</span>'
                   f'<b>{esc(e["org"])}</b>{role}</div>{note}{points(e)}{roles}</div>')
    return "\n".join(out)


def pairs(items):
    """`term  description` rows, like the OPTIONS list of a man page."""
    return "\n".join(
        f'<div class="row kv"><b>{esc(e["term"])}</b><span>{esc(e["desc"])}'
        + (f' <span class="dim">{esc(e["note"])}</span>' if e.get("note") else "")
        + "</span></div>"
        for e in items)


def build_home(s, rationale):
    site = s.site
    description = "\n".join(f'<p class="man-body measure">{esc(d)}</p>'
                            for d in site["description"])
    experience = entries(site["experience"]) + (
        f'\n<div><a href="{esc(site["cvPdf"])}">cv.pdf</a> '
        '<span class="dim">this CV as a PDF</span></div>')
    links = "".join(f'<a href="{esc(l["href"])}">{esc(l["label"])}</a>' for l in site["links"])
    main = fill((TEMPLATES / "home.html").read_text(encoding="utf-8"), {
        "handle": esc(site["handle"]), "name": esc(site["name"]), "tagline": esc(site["tagline"]), "degrees": esc(site["degrees"]),
        "description": description, "experience": experience,
        "other_work": entries(site["otherWork"]), "education": entries(site["education"]),
        "skills": pairs(site["skills"]), "certifications": pairs(site["certifications"]),
        "languages": pairs(site["languages"]), "awards": pairs(site["awards"]),
        "rationale": rationale, "links": links,
    }, "templates/home.html")
    s.page("index.html", f"{site['name']} — {site['handle']}(1)",
           f"{site['name']}: {site['tagline']} CV and rationale.", main,
           "Personal Manual", "", "home")


def build_404(s):
    main = '''<section class="man-sec" id="name">
<h2 class="man-h" tabindex="-1">NAME</h2>
<p class="man-body">No manual entry for <code id="missing">this page</code>.</p>
</section>
<section class="man-sec" id="see-also">
<h2 class="man-h" tabindex="-1">SEE ALSO</h2>
<p class="man-body"><a href="/">hugo(1)</a>, the front page: everything on this site is linked from there.</p>
</section>'''
    s.page("404.html", f"No manual entry — {s.site['handle']}(1)", "Page not found.", main,
           "404", "/", "home", root="/")


def build_meta():
    today = date.today().isoformat()
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{SITE_URL}/</loc><lastmod>{today}</lastmod></url>\n"
        "</urlset>\n", encoding="utf-8")
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n",
                                     encoding="utf-8")
    (OUT / "version.txt").write_text(os.environ.get("GIT_SHA", "dev") + "\n", encoding="utf-8")


# ----------------------------------------------------------------------- main

def clean_dist():
    """Empty dist/ but keep the directory: the preview server serves from it."""
    DIST.mkdir(exist_ok=True)
    for child in DIST.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def build():
    """Render everything into .dist-stage/, then swap it into dist/. A build
    that fails half-way leaves the last good dist/ alone, so the preview
    never goes blank."""
    site = load_site()
    rationale = load_rationale()
    s = Site(site)
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir()
    try:
        for f in STATIC_FILES:
            shutil.copy2(ROOT / f, OUT / f)
        for d in STATIC_DIRS:
            shutil.copytree(ROOT / d, OUT / d)
        build_home(s, rationale)
        build_404(s)
        build_meta()
        clean_dist()
        for child in STAGE.iterdir():
            shutil.move(str(child), DIST / child.name)
    finally:
        shutil.rmtree(STAGE, ignore_errors=True)
    print(f"site: built → dist/ (v={s.v})")


class PreviewHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        page = DIST / "404.html"
        if code == 404 and page.is_file():
            body = page.read_bytes()
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        super().send_error(code, message, explain)

    def log_message(self, fmt, *args):
        pass


class PreviewServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def snapshot():
    stamps = {}
    for w in WATCHED:
        p = ROOT / w
        for f in ([p] if p.is_file() else p.rglob("*") if p.is_dir() else []):
            if f.is_file():
                stamps[str(f)] = f.stat().st_mtime
    return stamps


def watch(server=None):
    print("watching for changes; ctrl-c to stop")
    me = Path(__file__).resolve()
    started = me.stat().st_mtime
    last = None
    while True:
        try:
            changed = me.stat().st_mtime != started
        except FileNotFoundError:   # mid branch switch: wait for it to come back
            time.sleep(0.5)
            continue
        if changed:
            # build.py itself changed: restart, so the new code is what runs.
            print("bin/build.py changed; restarting the watcher")
            if server is not None:
                server.server_close()
            os.execv(sys.executable, [sys.executable, str(me)] + sys.argv[1:])
        now = snapshot()
        if now != last:
            last = now
            try:
                build()
            except BuildError as err:
                print(f"build: {err} (dist/ unchanged)", file=sys.stderr)
            except Exception:   # a bug mid-edit shouldn't kill the preview
                traceback.print_exc()
                print("build: crashed (dist/ unchanged); fix it and save again", file=sys.stderr)
        time.sleep(0.5)


def main(argv):
    sys.stdout.reconfigure(line_buffering=True)   # show progress at once, even when piped
    unknown = set(argv) - {"--watch", "--serve"}
    if unknown:
        sys.exit(f"build: unknown option(s) {' '.join(sorted(unknown))}; see the docstring")
    server = None
    if "--serve" in argv:
        port = int(os.environ.get("PORT", "3000"))
        if "--watch" not in argv:
            build()
        server = PreviewServer(("127.0.0.1", port), PreviewHandler)
        if "--watch" not in argv:
            print(f"serving dist/ on http://localhost:{port}; ctrl-c to stop")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print()
            finally:
                server.server_close()
            return
        threading.Thread(target=server.serve_forever, daemon=True).start()
    if "--watch" in argv:
        try:
            watch(server)
        except KeyboardInterrupt:
            print()
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
        return
    build()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except BuildError as err:
        sys.exit(f"build: {err}")
