#!/usr/bin/env python3
"""
Builds README.md and its cards from profile.config.json (CV content) plus live
GitHub data. Runs every day from .github/workflows/update-profile.yml.

Edit profile.config.json, not README.md: the README is rewritten on every run.
Every card is drawn twice, for GitHub's dark and light themes, and in up to three
sizes, so its text stays readable on a phone, a tablet and a desktop:

  assets/<theme>/<card>.svg     desktop  (README column 760 px and wider)
  assets/<theme>/m/<card>.svg   tablet   (column 470 to 760 px)
  assets/<theme>/s/<card>.svg   phone    (column under 470 px)

The README picks the size with plain width media queries on <source>. The theme is
picked by GitHub's own CSS, which hides links ending in #gh-dark-mode-only or
#gh-light-mode-only. (A <source> that mentions prefers-color-scheme would not work
here: when a visitor picks a theme by hand, GitHub rewrites that whole media query
and the width condition is lost.)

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
TRUNCATED = []  # text that had to be cut with an ellipsis, reported at the end of a run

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

# Sizes by viewport. GitHub's README column is about vw - 82 under 768 px, vw - 385 from
# 768 to 1011 (the profile sidebar sits beside it) and vw - 449 from 1012 (capped near 846).
#   s: column under 470 px   m: 470 to 760 px   desktop: 760 px and wider
MEDIA = {
    "s": "(max-width: 551px), (min-width: 768px) and (max-width: 855px)",
    "m": "(max-width: 1199px)",
}
HERO_W = {"l": 900, "m": 560, "s": 360}

FONTS = {  # key: (file, css family, weight, fallback)
    "sans":    ("Geist-Regular.woff",     "PSans",    400, "Geist, Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "medium":  ("Geist-Medium.woff",      "PSans",    500, "Geist, Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "display": ("Geist-Medium.woff",      "PDisplay", 500, "Geist, Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "mono":    ("GeistMono-Regular.woff", "PMono",    400, "'Geist Mono', Consolas, monospace"),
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
            TRUNCATED.append(f"{text!r} at {size}px in {max_w:.0f}px")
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
        if key == "display" and size >= 20:  # tight tracking only on large display text
            a += f' letter-spacing="{-0.015 * size:.2f}"'
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}, {FONTS[key][3]}" font-weight="{weight}" '
                 f'font-size="{size}" fill="{fill}"{a}{extra}>{esc(s)}</text>')

    def rect(self, x, y, w, h, rx, fill, hair=True, extra=""):
        stroke = f' stroke="{self.t["hair"]}" stroke-opacity="{self.t["hair_o"]}"' if hair else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}"{stroke}{extra}/>')

    def dot(self, x, y, color, r=3.5):
        self.add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}"/>')

    def hairline(self, x1, y, x2):
        self.add(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="{self.t["hair"]}" stroke-opacity="{self.t["hair_o"]}"/>')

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
def days_since(iso):
    return (TODAY - dt.date.fromisoformat(iso[:10])).days if iso else None


def ago(iso):
    d = days_since(iso)
    if d is None:
        return ""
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
    skip = set(CFG.get("exclude_languages", []))  # notebooks count their outputs, not code
    for r in repos:
        for e in (r.get("languages") or {}).get("edges", []):
            if e["node"]["name"] not in skip:
                sizes[e["node"]["name"]] += e["size"]
    total = sum(sizes.values())
    if not total:
        return []
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1])
    out = [(n, s * 100 / total) for n, s in ranked[:4]]
    rest = sum(s for _, s in ranked[4:])
    return out + ([("Other", rest * 100 / total)] if rest else [])


# ----------------------------------------------------------------------------- hero: the one moment
# A looping illustration of the graduation project. Time runs right to left past a
# "now" line: jobs left of it have run, jobs right of it are planned. Every four
# seconds the scheduler picks the job at the head of the queue, the node it chose
# lights up, and the job drops into that node's next free slot.
# Animated with CSS keyframes (they play inside GitHub's <img> tags) so that
# prefers-reduced-motion can hold the picture still.
NODES = ["cpu-0", "cpu-1", "cpu-2", "cpu-3", "gpu-0", "gpu-1"]
TILE = 24      # time units in one repeating tile of the timeline
PERIOD = 12.0  # seconds for one tile to scroll past
# node -> [(start, length, kind)] inside one tile; kind 0..2 = neutral shade, "q" = placed from the queue
JOBS = {
    "cpu-0": [(1, 5.5, 0), (7, 3, 1), (10.6, 7, 2), (18.2, 4.8, 0)],
    "cpu-1": [(0, 3.4, 1), (4, 4, 2), (8.6, 8.4, 0), (17.6, 5.6, 1)],
    "cpu-2": [(0.4, 6.8, 2), (8, 4, "q"), (12.6, 3.2, 1), (16.4, 6.6, 0)],
    "cpu-3": [(0, 2.6, 0), (3.2, 6, 2), (9.8, 5.4, 1), (15.8, 7.6, 0)],
    "gpu-0": [(0, 7.4, 1), (8, 7.4, 2), (16, 5, "q"), (21.6, 1.8, 0)],
    "gpu-1": [(0, 4.6, "q"), (5.2, 11.4, 0), (17.2, 6.2, 2)],
}
NOW = 0.5      # position of the "now" line across the timeline
PANEL_H = 252  # height of the scheduler panel


def _queue_jobs():
    """Queued jobs in the order they are placed: (node, start, length), one every PERIOD/3 seconds."""
    q = [(node, s, l) for node, jobs in JOBS.items() for s, l, k in jobs if k == "q"]
    return sorted(q, key=lambda j: j[1])


def _keyframes(name, frames):
    """frames: [(seconds into the cycle, 'css declarations')] -> one @keyframes rule."""
    return f"@keyframes {name}{{" + "".join(f"{s / PERIOD * 100:.3f}%{{{d}}}" for s, d in frames) + "}"


def panel_height(pw):
    return PANEL_H + (0 if pw >= 400 else 10)  # a narrow panel puts its title on a row of its own


def scheduler_panel(c, t, px, py, pw, lbl):
    """The animated scheduler, drawn into card c with its top-left corner at (px, py)."""
    css = []
    ease = f"cubic-bezier({EASE.replace(' ', ',')})"
    c.rect(px, py, pw, panel_height(pw), 12, t["raised"])
    row_h, gap, split = 18, 10, 10          # split: extra air between the CPU and the GPU nodes
    top = py + 52 + (panel_height(pw) - PANEL_H)
    lane_w = 76                              # queue lane, its own column on the right
    lane_x = px + pw - 16 - lane_w
    gx0, gx1 = px + 72, lane_x - 16          # visible timeline
    unit = (gx1 - gx0) / TILE
    xnow = gx0 + NOW * (gx1 - gx0)

    def row_y(node):
        i = NODES.index(node)
        return top + i * (row_h + gap) + (split if node.startswith("gpu") else 0)

    bottom = row_y(NODES[-1]) + row_h
    c.text(px + 16, py + (30 if pw >= 400 else 28), "ai-cluster-scheduler", "mono", lbl + 0.5, "soft")
    c.text(xnow, top - 12, "now", "mono", lbl, "muted", "middle")
    c.text(lane_x + lane_w / 2, top - 12, "queue", "mono", lbl, "muted", "middle")
    c.text(xnow - 8, bottom + 20, "ran", "mono", lbl, "muted", "end")
    c.text(xnow + 8, bottom + 20, "planned", "mono", lbl, "muted")
    for i, node in enumerate(NODES):
        # the label lights up when the scheduler sends a job to this node
        c.text(px + 16, row_y(node) + 13, node, "mono", lbl, "muted", extra=f' class="n{i}"')

    # faint lanes so empty time still reads as a node with free capacity
    for node in NODES:
        c.add(f'<rect x="{gx0}" y="{row_y(node)}" width="{gx1 - gx0:.1f}" height="{row_h}" rx="4" '
              f'fill="{t["hair"]}" fill-opacity="0.035"/>')

    # the scrolling timeline, drawn twice: run jobs left of now (solid), planned jobs right of it (outlined)
    def tile_jobs(planned):
        out = []
        for copy in (0, 1):
            for node, jobs in JOBS.items():
                y = row_y(node)
                for s, l, k in jobs:
                    x = gx0 + (s + copy * TILE) * unit
                    wj = l * unit - 2
                    if k == "q":
                        # placed by the scheduler: accent while planned, then it runs like any other job
                        fill, extra = (t["accent"], ' fill-opacity="0.85"') if planned else (t["job"][2], "")
                    elif planned:
                        fill = t["job"][k]
                        extra = (f' fill-opacity="0.35" stroke="{t["hair"]}" stroke-opacity="0.16"')
                    else:
                        fill, extra = t["job"][k], ""
                    out.append(f'<rect x="{x:.1f}" y="{y}" width="{wj:.1f}" height="{row_h}" rx="4" fill="{fill}"{extra}/>')
        return "".join(out)

    band_y, band_h = top - 4, bottom - top + 8
    c.add('<defs>'
          f'<linearGradient id="fade" x1="{gx0}" x2="{gx0 + 20}" y1="0" y2="0" gradientUnits="userSpaceOnUse">'
          '<stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff"/></linearGradient>'
          f'<mask id="past" maskUnits="userSpaceOnUse"><rect x="{gx0}" y="{band_y}" width="{xnow - gx0:.1f}" height="{band_h}" fill="url(#fade)"/></mask>'
          f'<clipPath id="plan"><rect x="{xnow:.1f}" y="{band_y}" width="{gx1 - xnow:.1f}" height="{band_h}"/></clipPath>'
          '</defs>')
    c.add(f'<g mask="url(#past)"><g class="tl">{tile_jobs(False)}</g></g>')
    c.add(f'<g clip-path="url(#plan)"><g class="tl">{tile_jobs(True)}</g></g>')
    css.append(f".tl{{animation:tl {PERIOD}s linear infinite}}"
               f"@keyframes tl{{to{{transform:translateX({-TILE * unit:.2f}px)}}}}")
    c.add(f'<line x1="{xnow:.1f}" y1="{top - 6}" x2="{xnow:.1f}" y2="{bottom + 6}" '
          f'stroke="{t["text"]}" stroke-opacity="0.45"/>')

    # the queue lane: three jobs waiting; the head is picked, its node lights up, and it drops into the timeline
    step = PERIOD / 3
    chip_h, chip_gap, pad = 12, 10, 10
    c.rect(lane_x, top - 4, lane_w, 3 * chip_h + 2 * chip_gap + 2 * pad, 8, t["card"])
    slot_y = [top - 4 + pad + i * (chip_h + chip_gap) for i in range(3)]  # head, second, third
    move, pick, fly = 0.6, 1.6, 0.8
    for i, (node, s, l) in enumerate(_queue_jobs()):
        # job i enters the timeline's right edge when the tile has scrolled s units: t = s / TILE * PERIOD
        arrive = (s / TILE) * PERIOD % PERIOD
        delay = f"{arrive - PERIOD:.2f}s"
        cw = min(l * unit, lane_w - 20)
        cx, cy = lane_x + 10, slot_y[i]       # where the chip rests when motion is reduced
        ty = row_y(node) + (row_h - chip_h) / 2
        d = [0, slot_y[2] - cy, slot_y[1] - cy, slot_y[0] - cy]
        tr = lambda dx, dy: f"transform:translate({dx:.1f}px,{dy:.1f}px)"
        css.append(_keyframes(f"q{i}m", [
            (0, tr(0, d[1])), (move, tr(0, d[1])),                    # joins at the back
            (step, tr(0, d[1])), (step + move, tr(0, d[2])),          # moves up
            (2 * step, tr(0, d[2])), (2 * step + move, tr(0, d[3])),  # reaches the head
            (PERIOD - fly, tr(0, d[3])), (PERIOD, tr(gx1 - cx, ty - cy)),  # placed on its node
        ]))
        css.append(_keyframes(f"q{i}o", [(0, "opacity:0"), (move, "opacity:1"),
                                          (PERIOD - 0.25, "opacity:1"), (PERIOD, "opacity:0")]))
        css.append(_keyframes(f"q{i}f", [(0, f"fill:{t['job'][2]}"), (PERIOD - pick, f"fill:{t['job'][2]}"),
                                          (PERIOD - pick + 0.3, f"fill:{t['accent']}"), (PERIOD, f"fill:{t['accent']}")]))
        css.append(f".q{i}{{animation:q{i}m {PERIOD}s {ease} {delay} infinite,"
                   f"q{i}o {PERIOD}s linear {delay} infinite,q{i}f {PERIOD}s linear {delay} infinite}}")
        c.add(f'<rect class="q{i}" x="{cx:.1f}" y="{cy}" width="{cw:.1f}" height="{chip_h}" rx="3" fill="{t["job"][2]}"/>')

        # the chosen node: its label turns accent from the pick until the job has landed
        n = NODES.index(node)
        lit = f"fill:{t['accent']}"
        css.append(_keyframes(f"n{n}", [(0, lit), (1.2, lit), (1.6, f"fill:{t['muted']}"),
                                        (PERIOD - pick, f"fill:{t['muted']}"), (PERIOD - pick + 0.3, lit), (PERIOD, lit)]))
        css.append(f".n{n}{{animation:n{n} {PERIOD}s linear {delay} infinite}}")

    css.append("@media (prefers-reduced-motion:reduce){.tl,[class^=q],[class^=n]{animation:none}}")
    c.add(f"<style>{''.join(css)}</style>")


# sizes of the stacked hero (phone and tablet): name, role, headline, headline line height
HERO_STACK = {360: (32, 16, 16.5, 25), 560: (38, 17, 18, 27)}


def hero_card(theme, w=900):
    t = THEMES[theme]
    role = f'{CFG["role"]}, {CFG["location"].split(",")[0]}'
    if w >= 700:
        # desktop: text left, centred against the scheduler panel on the right
        h = 300
        c = Card(w, h, theme)
        px, py, pw = 424, 24, 452
        scheduler_panel(c, t, px, py, pw, 11)
        lines = wrap(CFG["headline"], "sans", 15, 352, 5)
        block = 40 + 32 + 16 + len(lines) * 24
        y0 = py + (PANEL_H - block) / 2 + 34
        c.text(32, y0, CFG["name"], "display", 40)
        c.text(32, y0 + 32, role, "medium", 16, "soft")
        for i, line in enumerate(lines):
            c.text(32, y0 + 72 + i * 24, line, "sans", 15, "soft")
        return c.render()

    # phone and tablet: text on top, the scheduler panel below it at full width
    name_s, role_s, body_s, lh = HERO_STACK[w]
    lines = wrap(CFG["headline"], "sans", body_s, w - 48, 7)
    y_name = 28 + name_s * 0.8
    y_role = y_name + role_s + 14
    y_body = y_role + 14 + lh
    py = y_body + (len(lines) - 1) * lh + 28
    pad = 12 if w < 500 else 24
    h = int(py + panel_height(w - 2 * pad) + pad)
    c = Card(w, h, theme)
    c.text(24, y_name, CFG["name"], "display", name_s)
    c.text(24, y_role, role, "medium", role_s, "soft")
    for i, line in enumerate(lines):
        c.text(24, y_body + i * lh, line, "sans", body_s, "soft")
    scheduler_panel(c, t, pad, py, w - 2 * pad, 12)
    return c.render()


# ----------------------------------------------------------------------------- project cards
def status_color(t, p):
    return {"Live": t["accent"], "In progress": t["amber"]}.get(p["status"], t["muted"])


def project_card(p, theme):
    """Desktop card: two cards side by side, each at 49% of the README column."""
    t = THEMES[theme]
    w, h = 436, 216
    c = Card(w, h, theme, radius=14, margin=12)
    c.text(24, 36, f'{p["kind"]}, {p["period"]}', "sans", 13, "muted")
    sw = measure(p["status"], "sans", 13)
    c.dot(w - 24 - sw - 12, 31.5, status_color(t, p))
    c.text(w - 24, 36, p["status"], "sans", 13, "soft", "end")
    c.text(24, 68, p["title"], "display", 21)
    for i, line in enumerate(wrap(p["summary"], "sans", 14, w - 48, 2)):
        c.text(24, 94 + i * 20, line, "sans", 14, "soft")
    if p.get("result"):
        c.rect(24, 128, 3, 16, 1.5, t["accent"], hair=False)
        c.text(36, 140.5, wrap(p["result"], "mono", 12.5, w - 60, 1)[0], "mono", 12.5, "text")
    c.text(24, 168, wrap(", ".join(p["stack"]), "sans", 13, w - 48, 1)[0], "sans", 13, "muted")
    c.hairline(24, h - 36, w - 24)
    c.text(24, h - 13, p["footer"], "sans", 13, "muted")
    c.text(w - 24, h - 13, p["cta"], "medium", 13, "accent", "end")
    return c.render()


MID_W, TILE_W = 320, 200


def mid_layout(projects):
    """Tablet card: status and period, title, summary, footer. One height for every card."""
    tl = max(len(wrap(p["title"], "display", 22, MID_W - 40, 2)) for p in projects)
    sl = max(len(wrap(p["summary"], "sans", 15, MID_W - 40, 4)) for p in projects)
    y_title = 70
    h = int(y_title + (tl - 1) * 27 + 30 + (sl - 1) * 22 + 22 + 44)
    return {"tl": tl, "sl": sl, "y_title": y_title, "h": h}


def mid_card(p, theme, L):
    t = THEMES[theme]
    w, h = MID_W, L["h"]
    c = Card(w, h, theme, radius=14, margin=12)
    c.dot(24, 31.5, status_color(t, p))
    c.text(36, 36, p["status"], "sans", 14, "soft")
    c.text(w - 20, 36, p["period"], "sans", 14, "muted", "end")
    title = wrap(p["title"], "display", 22, w - 40, L["tl"])
    for i, line in enumerate(title):
        c.text(20, L["y_title"] + i * 27, line, "display", 22)
    y_sum = L["y_title"] + (len(title) - 1) * 27 + 30
    for i, line in enumerate(wrap(p["summary"], "sans", 15, w - 40, L["sl"])):
        c.text(20, y_sum + i * 22, line, "sans", 15, "soft")
    c.hairline(20, h - 40, w - 20)
    c.text(20, h - 15, p["footer_short"], "sans", 14, "muted")
    c.text(w - 20, h - 15, p["cta"], "medium", 14, "accent", "end")
    return c.render()


def tile_layout(projects):
    """Phone tile: status, title, action. The full text is in "Project details" below the cards."""
    tl = max(len(wrap(p["title"], "display", 20, TILE_W - 36, 3)) for p in projects)
    return {"tl": tl, "h": int(64 + (tl - 1) * 25 + 22 + 40)}


def tile_card(p, theme, L):
    t = THEMES[theme]
    w, h = TILE_W, L["h"]
    c = Card(w, h, theme, radius=12, margin=10)
    c.dot(22, 29.5, status_color(t, p))
    c.text(32, 34, p["status"], "sans", 14, "soft")
    for i, line in enumerate(wrap(p["title"], "display", 20, w - 36, L["tl"])):
        c.text(18, 64 + i * 25, line, "display", 20)
    c.hairline(18, h - 38, w - 18)
    c.text(18, h - 14, p["cta"], "medium", 14.5, "accent")
    return c.render()


# ----------------------------------------------------------------------------- languages
def series_color(t, i):
    """One accent for the leading language, neutral steps for the rest."""
    return [t["accent"], t["muted"], t["job"][2], t["job"][1], t["job"][0]][min(i, 4)]


def languages_card(langs, theme, w=900):
    t = THEMES[theme]
    wide = w >= 700
    title_s, label_s = (14, 12.5) if wide else (15, 14)
    pad = 24 if wide else 20
    measured = f"Measured on {nice_date(TODAY)}"
    if wide:
        by = 52
    else:
        by = 74
    # legend rows: wrap to a new row when a label would pass the right edge
    labels = [(f"{n} {p:.0f}%" if p >= 1 else f"{n} <1%") for n, p in langs]
    rows, x, row = [], pad, []
    for i, label in enumerate(labels):
        lw = measure(label, "sans", label_s) + 14
        if row and x + lw > w - pad:
            rows.append(row)
            row, x = [], pad
        row.append((i, label, x))
        x += lw + (22 if wide else 18)
    if row:
        rows.append(row)
    row_h = 26
    h = int(by + 36 + (len(rows) - 1) * row_h + (16 if wide else 20))
    c = Card(w, h, theme, radius=14)
    c.text(pad, 36, "Code in my public repositories", "medium", title_s)
    if wide:
        c.text(w - pad, 36, measured, "sans", 12.5, "muted", "end")
    else:
        c.text(pad, 58, measured, "sans", 13.5, "muted")
    bx, bw = pad, w - 2 * pad
    c.add(f'<clipPath id="bar"><rect x="{bx}" y="{by}" width="{bw}" height="8" rx="4"/></clipPath><g clip-path="url(#bar)">')
    c.rect(bx, by, bw, 8, 0, t["job"][0], hair=False)
    x = bx
    for i, (name, pct) in enumerate(langs):
        seg = bw * pct / 100
        c.rect(x, by, seg + 0.5, 8, 0, series_color(t, i), hair=False)
        x += seg + 2  # hairline gap between series
    c.add("</g>")
    for r, items in enumerate(rows):
        y = by + 32 + r * row_h
        for i, label, lx in items:
            c.dot(lx + 4, y, series_color(t, i), 4)
            c.text(lx + 14, y + 4.5, label, "sans", label_s, "soft")
    return c.render()


# ----------------------------------------------------------------------------- buttons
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
    """A fixed-size image (the buttons): one picture, theme picked by prefers-color-scheme."""
    size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
    return (f'<a href="{esc(href)}"><picture>'
            f'<source media="(prefers-color-scheme: dark)" srcset="./assets/dark/{name}"/>'
            f'<img src="./assets/light/{name}" alt="{esc(alt)}"{size}/></picture></a>')


def responsive(name, alt, href, width):
    """A card in three sizes. One link per theme; GitHub hides the one that does not match."""
    out = []
    for theme in THEMES:
        sources = "".join(f'<source media="{MEDIA[s]}" srcset="./assets/{theme}/{s}/{name}"/>' for s in ("s", "m"))
        out.append(f'<a href="{esc(href)}#gh-{theme}-mode-only"><picture>{sources}'
                   f'<img src="./assets/{theme}/{name}" alt="{esc(alt)}" width="{width}"/></picture></a>')
    return "".join(out)


def readme(ctx):
    L, P = CFG["links"], ctx["projects"]
    login = CFG["login"]
    repos_url = f"https://github.com/{login}?tab=repositories"

    buttons = []
    if L.get("linkedin"): buttons.append(picture("button-linkedin.svg", "LinkedIn", L["linkedin"], height=44))
    if L.get("email"): buttons.append(picture("button-email.svg", f'Email {L["email"]}', f'mailto:{L["email"]}', height=44))
    buttons_html = "\n  ".join(buttons)

    facts = "\n".join(f"<tr><td><b>{esc(k)}</b></td><td>{esc(v)}</td></tr>" for k, v in CFG["facts"])
    on_gh = (f'<tr><td><b>On GitHub</b></td><td><a href="https://github.com/{login}">'
             f'{plural(ctx["total"], "contribution")}</a> in the last year</td></tr>')

    now = "\n".join(f"- **{k}:** {v}" for k, v in CFG.get("now", []))
    if ctx["latest"]:
        r = ctx["latest"]
        now += f'\n- **Latest push:** [{r["name"]}]({r["url"]}), {ago(r["pushedAt"])}'

    cards = "\n  ".join(responsive(f'project-{p["slug"]}.svg', f'{p["title"]}: {p["summary"]}', p["href"], "49%")
                        for p in P)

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
    skills = "\n".join(f'<tr><td><b>{esc(g)}</b></td><td>{esc(", ".join(items))}</td></tr>' for g, items in CFG["skills"])
    vol = "\n\n".join(f'**{v["role"]}**, {v["org"]}, {v["period"]}  \n{v["detail"]}' for v in CFG.get("volunteering", []))

    return f'''<!-- Generated by scripts/generate_profile.py from profile.config.json. Edit that file, not this one. -->

<p align="center">
  {responsive("hero.svg", f'{CFG["name"]}, {CFG["role"]} in {CFG["location"]}. ' + CFG.get("hero_caption", ""), L.get("linkedin") or L["github"], "100%")}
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

<table>
{skills}
</table>

<p align="center">
  {responsive("languages.svg", "Share of each language in my public repositories", repos_url, "100%")}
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
STALE_DAYS = 60  # a repository untouched this long shows "Public repository", not "updated 5 months ago"


def main():
    login = os.environ.get("GITHUB_LOGIN") or CFG["login"]
    if "--fixture" in sys.argv:
        u = json.loads(Path(sys.argv[sys.argv.index("--fixture") + 1]).read_text(encoding="utf-8"))
    else:
        token = os.environ.get("GITHUB_TOKEN") or sys.exit("GITHUB_TOKEN is not set")
        u = github(login, token)

    skip = {n.lower() for n in CFG.get("exclude_repos", [])} | {login.lower()}
    repos = [r for r in u["repositories"]["nodes"] if r["name"].lower() not in skip and not r.get("isArchived")]
    by_name = {r["name"].lower(): r for r in u["repositories"]["nodes"]}
    cal = u["contributionsCollection"]["contributionCalendar"]

    projects = []
    for p in CFG["projects"]:
        p = dict(p)
        repo = by_name.get((p.get("repo") or "").lower())
        if repo:
            p["repo_url"] = repo["url"]
            stars = f'{plural(repo["stargazerCount"], "star")}, ' if repo["stargazerCount"] else ""
            if days_since(repo["pushedAt"]) > STALE_DAYS:
                p["footer"] = f'{stars}public repository'
            else:
                p["footer"] = f'{stars}updated {ago(repo["pushedAt"])}'
            p["footer"] = p["footer"][0].upper() + p["footer"][1:]
            p["footer_short"] = p["footer"]
            p["cta"], p["href"] = "View code", repo["url"]
        elif p.get("link"):
            p["footer"] = p["footer_short"] = re.sub(r"^https?://|/$", "", p["link"])
            p["cta"], p["href"] = "Open site", p["link"]
        else:
            p["footer"] = "Private repository, demo on request"
            p["footer_short"] = "Private repository"
            p["cta"], p["href"] = "Contact me", CFG["links"].get("linkedin") or CFG["links"]["github"]
        projects.append(p)

    langs = languages(repos)
    if ASSETS.exists():
        shutil.rmtree(ASSETS)  # assets are generated only, so stale cards never linger
    mid_l, tile_l = mid_layout(projects), tile_layout(projects)
    files = {}
    for theme in THEMES:
        for size, w in HERO_W.items():
            sub = "" if size == "l" else f"{size}/"
            files[f"{theme}/{sub}hero.svg"] = hero_card(theme, w)
            files[f"{theme}/{sub}languages.svg"] = languages_card(langs, theme, w)
        for p in projects:
            name = f'project-{p["slug"]}.svg'
            files[f"{theme}/{name}"] = project_card(p, theme)
            files[f"{theme}/m/{name}"] = mid_card(p, theme, mid_l)
            files[f"{theme}/s/{name}"] = tile_card(p, theme, tile_l)
        if CFG["links"].get("linkedin"):
            files[f"{theme}/button-linkedin.svg"] = button_card("linkedin", "LinkedIn", theme)
        if CFG["links"].get("email"):
            files[f"{theme}/button-email.svg"] = button_card("email", CFG["links"]["email"], theme)
    for name, svg in files.items():
        path = ASSETS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg, encoding="utf-8")

    ctx = {"projects": projects, "total": cal["totalContributions"], "latest": repos[0] if repos else None}
    (ROOT / "README.md").write_text(readme(ctx), encoding="utf-8")
    print(f"Wrote {len(files)} cards · {ctx['total']} contributions")
    for t in dict.fromkeys(TRUNCATED):
        print("Cut short:", t)


if __name__ == "__main__":
    main()
