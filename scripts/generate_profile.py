#!/usr/bin/env python3
"""
Builds README.md and its cards from profile.config.json (CV content) plus live
GitHub data. Runs every day from .github/workflows/update-profile.yml.

Edit profile.config.json, not README.md: the README is rewritten on every run.
Every card is drawn twice, for GitHub's dark and light themes.

  GITHUB_TOKEN   token for the GraphQL API (the workflow passes it in)
  GITHUB_LOGIN   the profile owner (defaults to "login" in the config)

Offline test:  python scripts/generate_profile.py --fixture sample.json
Requires: fonttools  (pip install fonttools)

Visual direction follows unslop by Damir Sokolovsky (@heydamir), CC BY 4.0.
"""
import base64, datetime as dt, io, json, os, re, shutil, sys, urllib.request
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CFG = json.loads((ROOT / "profile.config.json").read_text(encoding="utf-8"))
TODAY = dt.datetime.now(dt.timezone.utc).date()

# ----------------------------------------------------------------------------- tokens
# One neutral ink ramp per theme, close to GitHub's own surfaces, and one accent.
THEMES = {
    "dark": {
        "card": "#11161d", "raised": "#171d26", "hair": "#e9edf2", "hair_o": 0.09,
        "text": "#e9edf2", "soft": "#a3adbb", "muted": "#7c8696",
        "accent": "#5fd6c4", "amber": "#d9ad55",
        "job": ["#262e3a", "#2d3644", "#35404f"], "slot": "#5fd6c4",
    },
    "light": {
        "card": "#f6f8fa", "raised": "#eef1f5", "hair": "#14181f", "hair_o": 0.10,
        "text": "#14181f", "soft": "#4b5565", "muted": "#6b7487",
        "accent": "#0d7d6f", "amber": "#9a6700",
        "job": ["#dde2e9", "#d2d8e0", "#c5ccd6"], "slot": "#0d7d6f",
    },
}
EASE = "0.22 1 0.36 1"

FONTS = {  # key: (file, css family, weight, fallback)
    "sans":    ("Inter-Regular.woff",       "PSans",    400, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "medium":  ("Inter-Medium.woff",        "PSans",    500, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "display": ("InterDisplay-Medium.woff", "PDisplay", 500, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "mono":    ("DejaVuSansMono.woff",      "PMono",    400, "'DejaVu Sans Mono', Consolas, monospace"),
}
_fonts = {}


def font(key):
    if key not in _fonts:
        tt = TTFont(ROOT / "fonts" / FONTS[key][0])
        _fonts[key] = (tt.getBestCmap(), tt["hmtx"].metrics, tt["head"].unitsPerEm)
    return _fonts[key]


def measure(text, key, size):
    cmap, hmtx, upm = font(key)
    return sum(hmtx[cmap[ord(ch)]][0] if ord(ch) in cmap else upm * 0.55 for ch in text) * size / upm


def wrap(text, key, size, max_w, max_lines):
    words, lines, cur = (text or "").split(), [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if measure(trial, key, size) <= max_w:
            cur = trial
            continue
        lines.append(cur)
        cur = word
        if len(lines) == max_lines:
            last = lines[-1]
            while measure(last + "…", key, size) > max_w and " " in last:
                last = last.rsplit(" ", 1)[0]
            lines[-1] = last.rstrip(",;:") + "…"
            return lines
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def esc(s):
    return escape(str(s if s is not None else ""), {'"': "&quot;"})


# ----------------------------------------------------------------------------- card builder
class Card:
    def __init__(self, w, h, theme, frame=True, radius=16, margin=0):
        self.w, self.h, self.t = w, h, THEMES[theme]
        self.margin = margin  # transparent space under the card, so stacked cards breathe
        self.frame, self.radius = frame, radius
        self.parts, self.used = [], defaultdict(set)

    def add(self, s):
        self.parts.append(s)

    def text(self, x, y, s, key="sans", size=14, role="text", anchor=None, extra=""):
        fam, weight = FONTS[key][1], FONTS[key][2]
        self.used[key].update(str(s))
        fill = self.t.get(role, role)
        a = f' text-anchor="{anchor}"' if anchor else ""
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}, {FONTS[key][3]}" font-weight="{weight}" '
                 f'font-size="{size}" fill="{fill}"{a}{extra}>{esc(s)}</text>')

    def rect(self, x, y, w, h, rx, fill, hair=True, extra=""):
        stroke = f' stroke="{self.t["hair"]}" stroke-opacity="{self.t["hair_o"]}"' if hair else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}"{stroke}{extra}/>')

    def dot(self, x, y, color, r=3.5):
        self.add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}"/>')

    def _fontface(self):
        css = []
        for key, chars in self.used.items():
            opts = ft_subset.Options()
            opts.flavor = "woff"
            opts.layout_features = ["kern"]
            tt = TTFont(ROOT / "fonts" / FONTS[key][0])
            sub = ft_subset.Subsetter(opts)
            sub.populate(text="".join(chars) + " ")
            sub.subset(tt)
            buf = io.BytesIO()
            tt.flavor = "woff"
            tt.save(buf)
            css.append(f"@font-face{{font-family:{FONTS[key][1]};font-weight:{FONTS[key][2]};"
                       f"src:url(data:font/woff;base64,{base64.b64encode(buf.getvalue()).decode()}) format('woff')}}")
        return "".join(css)

    def render(self):
        frame = ""
        if self.frame:
            frame = (f'<rect x="0.5" y="0.5" width="{self.w-1}" height="{self.h-1}" rx="{self.radius}" fill="{self.t["card"]}" '
                     f'stroke="{self.t["hair"]}" stroke-opacity="{self.t["hair_o"] + 0.03}"/>')
        th = self.h + self.margin
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{th}" viewBox="0 0 {self.w} {th}" role="img">\n'
                f'<defs><style>{self._fontface()}</style></defs>\n{frame}\n' + "\n".join(self.parts) + "\n</svg>\n")


# ----------------------------------------------------------------------------- GitHub data
QUERY = """
query($login: String!) {
  user(login: $login) {
    name login
    followers { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name url description stargazerCount pushedAt isArchived
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) { totalSize edges { size node { name } } }
      }
    }
    contributionsCollection {
      totalCommitContributions totalPullRequestContributions
      contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } }
    }
  }
}"""


def github(login, token):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": login}}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-readme-generator"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    if data.get("errors"):
        sys.exit(f"GraphQL error: {data['errors']}")
    return data["data"]["user"]


# ----------------------------------------------------------------------------- derived values
def ago(iso):
    if not iso:
        return ""
    d = (TODAY - dt.date.fromisoformat(iso[:10])).days
    if d <= 0: return "today"
    if d == 1: return "yesterday"
    if d < 30: return f"{d} days ago"
    if d < 60: return "a month ago"
    if d < 365: return f"{d // 30} months ago"
    return f"{d // 365} year{'s' if d >= 730 else ''} ago"


def nice_date(d):
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def fmt(n):
    return f"{n:,}"


def plural(n, word, many=None):
    return f"{fmt(n)} {word if n == 1 else (many or word + 's')}"


def languages(repos):
    sizes = defaultdict(int)
    for r in repos:
        for e in (r.get("languages") or {}).get("edges", []):
            sizes[e["node"]["name"]] += e["size"]
    total = sum(sizes.values())
    if not total:
        return []
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1])
    out = [(n, s * 100 / total) for n, s in ranked[:4]]
    rest = sum(s for _, s in ranked[4:])
    return out + ([("Other", rest * 100 / total)] if rest else [])


def activity(days):
    seq = [d["contributionCount"] for d in days if dt.date.fromisoformat(d["date"]) <= TODAY]
    return sum(1 for c in seq if c)


# ----------------------------------------------------------------------------- hero: the one moment
# An illustration of the graduation project: jobs placed on CPU and GPU nodes over
# time, with one job moving from the queue into a free slot when the card loads.
NODES = ["cpu-0", "cpu-1", "cpu-2", "cpu-3", "gpu-0", "gpu-1"]
JOBS = {  # node -> [(start, length, shade)] on a 0..24 time axis
    "cpu-0": [(0, 7, 0), (7.4, 3, 1), (10.8, 9, 2), (20.2, 3.8, 0)],
    "cpu-1": [(0, 4, 1), (4.4, 10, 0), (14.8, 2.4, 2), (17.6, 6.4, 1)],
    "cpu-2": [(0, 12, 2), (12.4, 5, 0), (17.8, 2, 1)],
    "cpu-3": [(0, 3, 0), (3.4, 6, 2), (9.8, 2.6, 1), (12.8, 11.2, 0)],
    "gpu-0": [(0, 9, 1), (9.4, 14.6, 2)],
    "gpu-1": [(0, 13, 0)],
}
SLOT = ("gpu-1", 13.4, 7.2)          # where the queued job lands
QUEUE = [3.4, 5.2, 2.4]              # lengths of jobs still waiting


def hero_card(theme):
    t = THEMES[theme]
    w, h = 900, 304
    c = Card(w, h, theme)
    # text block, left
    x = 32
    c.text(x, 84, CFG["name"], "display", 40)
    c.text(x, 116, f'{CFG["role"]}, {CFG["location"].split(",")[0]}', "medium", 16, "soft")
    for i, line in enumerate(wrap(CFG["headline"], "sans", 15, 352, 5)):
        c.text(x, 156 + i * 24, line, "sans", 15, "soft")

    # scheduler panel, right
    px, py, pw, ph = 424, 24, 452, 236
    c.rect(px, py, pw, ph, 12, t["raised"])
    c.text(px + 16, py + 26, "ai-cluster-scheduler", "mono", 11.5, "soft")
    c.text(px + pw - 16, py + 26, "queue", "mono", 11.5, "muted", "end")
    gx0, gx1 = px + 72, px + pw - 84          # timeline span
    unit = (gx1 - gx0) / 24
    row_h, gap, top = 20, 9, py + 48

    def row_y(node):
        return top + NODES.index(node) * (row_h + gap)

    # hairline time grid
    for k in range(0, 25, 6):
        gx = gx0 + k * unit
        c.add(f'<line x1="{gx:.1f}" y1="{top - 6}" x2="{gx:.1f}" y2="{top + 6*(row_h+gap) - gap + 6}" '
              f'stroke="{t["hair"]}" stroke-opacity="{t["hair_o"]}" stroke-dasharray="2 4"/>')
    for node in NODES:
        y = row_y(node)
        c.text(px + 16, y + 14, node, "mono", 11, "muted")
        for start, length, shade in JOBS[node]:
            bx = gx0 + start * unit
            d = 0.08 + start / 24 * 0.6
            c.add(f'<rect x="{bx:.1f}" y="{y}" width="{length*unit - 1:.1f}" height="{row_h}" rx="4" fill="{t["job"][shade]}">'
                  f'<animate attributeName="opacity" values="0;0;1" keyTimes="0;{d/(d+0.3):.3f};1" dur="{d+0.3:.2f}s" fill="freeze"/></rect>')

    # free slot outline, then the queued job moving into it
    node, start, length = SLOT
    sx, sy, sw = gx0 + start * unit, row_y(node), length * unit - 1
    c.add(f'<rect x="{sx:.1f}" y="{sy}" width="{sw:.1f}" height="{row_h}" rx="4" fill="none" stroke="{t["slot"]}" '
          f'stroke-opacity="0.6" stroke-dasharray="3 3"><animate attributeName="opacity" values="1;1;0" keyTimes="0;0.9;1" '
          f'dur="1.9s" fill="freeze"/></rect>')
    qx = px + pw - 16 - 52
    qy = top
    for i, ql in enumerate(QUEUE):
        c.rect(qx, qy + (i + 1) * (row_h + gap), 52 * ql / 6, row_h, 4, t["job"][i % 3], hair=False)
    dx, dy = qx - sx, qy - sy
    c.add(f'<g><rect x="{sx:.1f}" y="{sy}" width="{sw:.1f}" height="{row_h}" rx="4" fill="{t["accent"]}"/>'
          f'<animateTransform attributeName="transform" type="translate" values="{dx:.1f} {dy:.1f};{dx:.1f} {dy:.1f};0 0" '
          f'keyTimes="0;0.55;1" keySplines="0 0 1 1;{EASE}" calcMode="spline" dur="1.9s" fill="freeze"/></g>')
    c.text(px, h - 14, CFG.get("hero_caption", ""), "sans", 12, "muted")
    return c.render()


# ----------------------------------------------------------------------------- other cards
def project_card(p, theme):
    t = THEMES[theme]
    w, h = 436, 192
    c = Card(w, h, theme, radius=14, margin=12)
    c.text(24, 36, f'{p["kind"]}, {p["period"]}', "sans", 12.5, "muted")
    status_col = {"Live": t["accent"], "In progress": t["amber"]}.get(p["status"], t["muted"])
    sw = measure(p["status"], "sans", 12.5)
    c.dot(w - 24 - sw - 12, 31.5, status_col)
    c.text(w - 24, 36, p["status"], "sans", 12.5, "soft", "end")
    c.text(24, 70, p["title"], "display", 21)
    for i, line in enumerate(wrap(p["summary"], "sans", 13.5, w - 48, 2)):
        c.text(24, 96 + i * 20, line, "sans", 13.5, "soft")
    c.text(24, 140, ", ".join(p["stack"]), "sans", 12.5, "muted")
    c.add(f'<line x1="24" y1="{h-40}" x2="{w-24}" y2="{h-40}" stroke="{t["hair"]}" stroke-opacity="{t["hair_o"]}"/>')
    c.text(24, h - 16, p["footer"], "sans", 12.5, "muted")
    c.text(w - 24, h - 16, p["cta"], "medium", 12.5, "accent", "end")
    return c.render()


def wide_project_card(p, theme):
    """Full-width card for a featured project: text on the left, its figures on the right.
    Keeps the project grid even when the number of projects is odd."""
    t = THEMES[theme]
    w, h = 900, 192
    c = Card(w, h, theme, radius=14, margin=12)
    lw = 452  # text column
    c.text(24, 36, f'{p["kind"]}, {p["period"]}', "sans", 12.5, "muted")
    c.text(24, 70, p["title"], "display", 21)
    for i, line in enumerate(wrap(p["summary"], "sans", 13.5, lw - 24, 2)):
        c.text(24, 96 + i * 20, line, "sans", 13.5, "soft")
    c.text(24, 140, ", ".join(p["stack"]), "sans", 12.5, "muted")

    # figures panel, right: one row per figure, drawn like the hero's job bars
    fig = p.get("figures") or {}
    rows = fig.get("rows", [])
    px, py, pw, ph = lw + 24, 20, w - lw - 48, 124
    c.rect(px, py, pw, ph, 12, t["raised"])
    c.text(px + 16, py + 26, fig.get("title", ""), "mono", 11.5, "soft")
    status_col = {"Live": t["accent"], "In progress": t["amber"]}.get(p["status"], t["muted"])
    sw = measure(p["status"], "sans", 12.5)
    c.dot(px + pw - 16 - sw - 12, py + 21.5, status_col)
    c.text(px + pw - 16, py + 26, p["status"], "sans", 12.5, "soft", "end")
    if rows:
        top_val = max(v for _, v in rows)
        lead = max(range(len(rows)), key=lambda i: rows[i][1])
        bx0, bx1 = px + 56, px + pw - 48
        for i, (label, val) in enumerate(rows):
            y = py + 44 + i * 24
            c.text(px + 16, y + 12, label, "mono", 11, "muted")
            bw = max(4, (bx1 - bx0) * val / top_val)
            fill = t["accent"] if i == lead else t["job"][2]
            c.add(f'<rect x="{bx0:.1f}" y="{y}" width="{bw:.1f}" height="16" rx="4" fill="{fill}">'
                  f'<animate attributeName="width" values="0;{bw:.1f}" dur="{0.5 + i * 0.15:.2f}s" '
                  f'calcMode="spline" keySplines="{EASE}" fill="freeze"/></rect>')
            c.text(px + pw - 16, y + 12, str(val), "mono", 11, "soft", "end")

    c.add(f'<line x1="24" y1="{h-40}" x2="{w-24}" y2="{h-40}" stroke="{t["hair"]}" stroke-opacity="{t["hair_o"]}"/>')
    c.text(24, h - 16, p["footer"], "sans", 12.5, "muted")
    c.text(w - 24, h - 16, p["cta"], "medium", 12.5, "accent", "end")
    return c.render()


def series_color(t, i):
    """One accent for the leading language, neutral steps for the rest."""
    return [t["accent"], t["muted"], t["job"][2], t["job"][1], t["job"][0]][min(i, 4)]


def languages_card(langs, theme):
    t = THEMES[theme]
    w, h = 900, 104
    c = Card(w, h, theme, radius=14)
    c.text(24, 36, "Code in my public repositories", "medium", 14)
    c.text(w - 24, 36, f"Measured on {nice_date(TODAY)}", "sans", 12.5, "muted", "end")
    bx, by, bw = 24, 52, w - 48
    c.add(f'<clipPath id="bar"><rect x="{bx}" y="{by}" width="{bw}" height="8" rx="4"/></clipPath><g clip-path="url(#bar)">')
    c.rect(bx, by, bw, 8, 0, t["job"][0], hair=False)
    x = bx
    for i, (name, pct) in enumerate(langs):
        seg = bw * pct / 100
        fill = series_color(t, i)
        c.rect(x, by, seg + 0.5, 8, 0, fill, hair=False)
        x += seg + 2  # hairline gap between series
    c.add("</g>")
    x = bx
    for i, (name, pct) in enumerate(langs):
        label = f"{name} {pct:.1f}%" if pct < 10 else f"{name} {pct:.0f}%"
        c.dot(x + 4, by + 32, series_color(t, i), 4)
        c.text(x + 14, by + 36.5, label, "sans", 12.5, "soft")
        x += measure(label, "sans", 12.5) + 36
    return c.render()


ICONS = {
    "github": "M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.1.79-.25.79-.56v-2c-3.2.7-3.87-1.37-3.87-1.37-.52-1.33-1.28-1.69-1.28-1.69-1.04-.71.08-.7.08-.7 1.15.08 1.76 1.18 1.76 1.18 1.03 1.76 2.69 1.25 3.35.96.1-.75.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.69 0-1.26.45-2.28 1.18-3.09-.12-.29-.51-1.46.11-3.04 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.58.23 2.75.11 3.04.74.81 1.18 1.83 1.18 3.09 0 4.42-2.69 5.39-5.26 5.68.41.36.78 1.06.78 2.14v3.17c0 .31.21.67.8.56A11.5 11.5 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z",
    "linkedin": "M20.45 20.45h-3.56v-5.57c0-1.33-.03-3.04-1.85-3.04-1.86 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28ZM5.34 7.43a2.06 2.06 0 1 1 0-4.13 2.06 2.06 0 0 1 0 4.13ZM7.12 20.45H3.56V9h3.56v11.45ZM22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0Z",
    "email": "M2 4h20a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm0 2v.5l10 6.25L22 6.5V6H2Zm20 2.85-9.47 5.92a1 1 0 0 1-1.06 0L2 8.85V18h20V8.85Z",
}


def button_card(kind, label, theme):
    t = THEMES[theme]
    w = int(measure(label, "medium", 14) + 64)
    c = Card(w, 44, theme, frame=False)
    c.rect(0.5, 0.5, w - 1, 43, 10, t["raised"])
    c.add(f'<g transform="translate(18 14) scale(0.667)" fill="{t["soft"]}"><path d="{ICONS[kind]}"/></g>')
    c.text(44, 27, label, "medium", 14)
    return c.render()


# ----------------------------------------------------------------------------- README
def picture(name, alt, href, width=None, height=None):
    size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
    return (f'<a href="{esc(href)}"><picture>'
            f'<source media="(prefers-color-scheme: dark)" srcset="./assets/dark/{name}"/>'
            f'<img src="./assets/light/{name}" alt="{esc(alt)}"{size}/></picture></a>')


def readme(ctx):
    L, P = CFG["links"], ctx["projects"]
    login = CFG["login"]
    repos_url = f"https://github.com/{login}?tab=repositories"

    buttons = []
    if L.get("linkedin"): buttons.append(picture("button-linkedin.svg", "LinkedIn", L["linkedin"], height=44))
    if L.get("email"): buttons.append(picture("button-email.svg", f'Email {L["email"]}', f'mailto:{L["email"]}', height=44))
    buttons_html = "\n  ".join(buttons)

    facts = "\n".join(f"<tr><td><b>{esc(k)}</b></td><td>{esc(v)}</td></tr>" for k, v in CFG["facts"])
    on_gh = (f'<tr><td><b>On GitHub</b></td><td><a href="{repos_url}">{plural(ctx["repos"], "public repository", "public repositories")}</a>, '
             f'{plural(ctx["total"], "contribution")} and {plural(ctx["active"], "active day")} in the last year</td></tr>')

    now = "\n".join(f"- **{k}:** {v}" for k, v in CFG.get("now", []))
    if ctx["latest"]:
        r = ctx["latest"]
        now += f'\n- **Latest push:** [{r["name"]}]({r["url"]}), {ago(r["pushedAt"])}'

    cards = "\n  ".join(picture(f'project-{p["slug"]}.svg', f'{p["title"]}: {p["summary"]}', p["href"],
                                width="98.5%" if p.get("wide") else "49%") for p in P)

    details = []
    for p in P:
        links = []
        if p.get("link"): links.append(f'[{p.get("link_label", "Live site")}]({p["link"]})')
        if p.get("repo_url") or p.get("code"): links.append(f'[Code]({p.get("repo_url") or p["code"]})')
        meta = f'{p["kind"]}, {", ".join(p["stack"])}, {p["period"]}' + (f' · {" · ".join(links)}' if links else "")
        bullets = "\n".join(f"- {b}" for b in p.get("bullets", [])) or f'- {p["summary"]}'
        details.append(f'#### {p["title"]}\n{meta}\n\n{bullets}')

    edu = CFG["education"]
    edu_lines = "\n".join(f"- **{k}:** {v}" for k, v in edu["highlights"])
    skills_head = " | ".join(g for g, _ in CFG["skills"])
    skills_row = " | ".join(", ".join(items) for _, items in CFG["skills"])
    vol = "\n\n".join(f'**{v["role"]}**, {v["org"]}, {v["period"]}  \n{v["detail"]}' for v in CFG.get("volunteering", []))

    return f'''<!-- Generated by scripts/generate_profile.py from profile.config.json. Edit that file, not this one. -->

<p align="center">
  {picture("hero.svg", f'{CFG["name"]}, {CFG["role"]} in {CFG["location"]}. ' + CFG.get("hero_caption", ""), L.get("linkedin") or L["github"], width="100%")}
</p>

<p align="center">
  {buttons_html}
</p>

## About

{CFG["summary"]}

<table>
{facts}
{on_gh}
</table>

## Right now

{now}

## Projects

<p align="center">
  {cards}
</p>

<details>
<summary>Project details</summary>

{(chr(10) * 2).join(details)}

</details>

## Education

**{edu["degree"]}**, {edu["school"]}, {edu["period"]}

{edu_lines}

## Skills

| {skills_head} |
|{"---|" * len(CFG["skills"])}
| {skills_row} |

<p align="center">
  {picture("languages.svg", "Share of each language in my public repositories", repos_url, width="100%")}
</p>

## Volunteering

{vol}

---

<p align="center">{CFG["closing"]}</p>

<p align="center">
  {buttons_html}
</p>

<p align="center"><sub>The numbers on this page refresh every day from GitHub. Last update {nice_date(TODAY)}</sub></p>
'''


# ----------------------------------------------------------------------------- main
def main():
    login = os.environ.get("GITHUB_LOGIN") or CFG["login"]
    if "--fixture" in sys.argv:
        u = json.loads(Path(sys.argv[sys.argv.index("--fixture") + 1]).read_text())
    else:
        token = os.environ.get("GITHUB_TOKEN") or sys.exit("GITHUB_TOKEN is not set")
        u = github(login, token)

    skip = {n.lower() for n in CFG.get("exclude_repos", [])} | {login.lower()}
    repos = [r for r in u["repositories"]["nodes"] if r["name"].lower() not in skip and not r.get("isArchived")]
    by_name = {r["name"].lower(): r for r in u["repositories"]["nodes"]}
    cal = u["contributionsCollection"]["contributionCalendar"]
    days = [d for wk in cal["weeks"] for d in wk["contributionDays"]]

    projects = []
    for p in CFG["projects"]:
        p = dict(p)
        repo = by_name.get((p.get("repo") or "").lower())
        if repo:
            p["repo_url"] = repo["url"]
            stars = f'{plural(repo["stargazerCount"], "star")}, ' if repo["stargazerCount"] else ""
            p["footer"] = f'{stars}updated {ago(repo["pushedAt"])}'.capitalize() if not stars else f'{stars}updated {ago(repo["pushedAt"])}'
            p["cta"], p["href"] = "View code", repo["url"]
        elif p.get("link"):
            p["footer"] = re.sub(r"^https?://|/$", "", p["link"])
            p["cta"], p["href"] = "Open site", p["link"]
        else:
            p["footer"] = "Private repository, demo on request"
            p["cta"], p["href"] = "Contact me", CFG["links"].get("linkedin") or CFG["links"]["github"]
        projects.append(p)

    langs = languages(repos)
    if ASSETS.exists():
        shutil.rmtree(ASSETS)  # assets are generated only, so stale cards never linger
    files = {}
    for theme in THEMES:
        files[f"{theme}/hero.svg"] = hero_card(theme)
        files[f"{theme}/languages.svg"] = languages_card(langs, theme)
        for p in projects:
            draw = wide_project_card if p.get("wide") else project_card
            files[f'{theme}/project-{p["slug"]}.svg'] = draw(p, theme)
        if CFG["links"].get("linkedin"):
            files[f"{theme}/button-linkedin.svg"] = button_card("linkedin", "LinkedIn", theme)
        if CFG["links"].get("email"):
            files[f"{theme}/button-email.svg"] = button_card("email", CFG["links"]["email"], theme)
    for name, svg in files.items():
        path = ASSETS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg, encoding="utf-8")

    ctx = {"projects": projects, "repos": u["repositories"]["totalCount"], "total": cal["totalContributions"],
           "active": activity(days), "latest": repos[0] if repos else None}
    (ROOT / "README.md").write_text(readme(ctx), encoding="utf-8")
    print(f"Wrote {len(files)} cards · {ctx['total']} contributions · {ctx['active']} active days")


if __name__ == "__main__":
    main()
