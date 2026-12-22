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
import base64, datetime as dt, io, json, os, shutil, sys, urllib.request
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
        "job": ["#262e3a", "#2d3644", "#35404f"], "cpu": "#5b6b82",
    },
    "light": {
        "card": "#f6f8fa", "raised": "#eef1f5", "hair": "#14181f", "hair_o": 0.10,
        "text": "#14181f", "soft": "#4b5565", "muted": "#6b7487",
        "accent": "#0d7d6f", "amber": "#9a6700",
        "job": ["#dde2e9", "#d2d8e0", "#c5ccd6"], "cpu": "#94a1b3",
    },
}
EASE = "cubic-bezier(0.23,1,0.32,1)"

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
    # a hyphenated word too wide for a line may break after its hyphens
    words = []
    for word in (text or "").split():
        parts = word.replace("-", "-\0").split("\0") if measure(word, key, size) > max_w else [word]
        words += [(part, i > 0) for i, part in enumerate(parts) if part]
    lines, cur = [], ""
    for word, glued in words:
        trial = cur + word if glued else f"{cur} {word}".strip()
        if measure(trial, key, size) <= max_w:
            cur = trial
            continue
        if cur:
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
    def __init__(self, w, h, theme, frame=True, radius=16, margin=0, left=0, right=0):
        self.w, self.h, self.t = w, h, THEMES[theme]
        self.margin = margin  # transparent space under the card, so stacked cards breathe
        self.left, self.right = left, right  # transparent gutters, so a pair of 50% cards keeps the page's edges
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
            # no fresh timestamp in the font, or every daily run would rewrite every card
            tt = TTFont(ROOT / "fonts" / FONTS[key][0], recalcTimestamp=False)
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
        tw, th = self.left + self.w + self.right, self.h + self.margin
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{tw}" height="{th}" viewBox="0 0 {tw} {th}" role="img">\n'
                f'<defs><style>{self._fontface()}</style></defs>\n<g transform="translate({self.left} 0)">\n{frame}\n'
                + "\n".join(self.parts) + "\n</g>\n</svg>\n")


# ----------------------------------------------------------------------------- GitHub data
QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false) {
      nodes {
        name url isArchived
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) { edges { size node { name } } }
      }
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
def nice_date(d):
    return f"{d.strftime('%b')} {d.day}, {d.year}"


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


# ----------------------------------------------------------------------------- hero: one real run
# media/scheduler-run.json is one benchmark workload (35 jobs, seed in the file) replayed with
# the trained agent and with first come, first served. The panel plays it back: a job drops onto
# the machine the agent chose and fills as it runs, while the chart below counts the jobs still
# waiting under each policy. Every block and every step of both lines is recorded, none is drawn by hand.
# CSS keyframes play inside GitHub's <img> tags; without motion the finished schedule is shown.
RUN = json.loads((ROOT / "media" / "scheduler-run.json").read_text(encoding="utf-8"))
LEAD, SWEEP, HOLD, FADE = 0.3, 8.0, 3.7, 0.5  # seconds: before the run, the run, the finished picture, the reset
LOOP = LEAD + SWEEP + HOLD + FADE


def panel_sizes(pw):
    """(row height, row gap, chart height, y of the first row, y of the chart), all inside the panel."""
    narrow = pw < 400
    row, gap, chart = (13, 4, 46) if narrow else ((18, 5, 66) if pw > 480 else (16, 5, 56))
    top = 66 if narrow else 48
    lanes = 6 * row + 5 * gap + 6  # 6: extra air between the CPU and the GPU rows
    return row, gap, chart, top, top + lanes + (50 if narrow else 36)


def panel_height(pw):
    *_, chart, _, y_chart = panel_sizes(pw)
    return y_chart + chart + 16


def scheduler_panel(c, t, px, py, pw, fs):
    row, gap, chart, top, y_chart = panel_sizes(pw)
    pad, narrow = 16 if pw < 400 else 20, pw < 400
    gx0, gx1 = px + pad + 38, px + pw - pad
    end = max(RUN["agent"]["makespan"], RUN["fifo"]["makespan"])
    unit = (gx1 - gx0) / end
    c.rect(px, py, pw, panel_height(pw), 12, t["raised"])
    pct = lambda s: f"{s / LOOP * 100:.2f}%"
    css = []

    # header: what this is, and what the two colours mean
    c.text(px + pad, py + 28, "My RL agent, early version", "medium", fs, "text")
    key_y = py + (48 if narrow else 28)
    keys = [("CPU job", t["cpu"]), ("GPU job", t["accent"])]
    x = px + pad if narrow else gx1 - sum(measure(k, "sans", fs) + 16 for k, _ in keys) - 14
    for label, ink in keys:
        c.rect(x, key_y - 9, 10, 10, 3, ink, hair=False)
        c.text(x + 16, key_y, label, "sans", fs, "soft")
        x += 16 + measure(label, "sans", fs) + 14

    row_y = lambda m: py + top + m * (row + gap) + (6 if m >= 4 else 0)
    for m in range(6):
        c.add(f'<rect x="{gx0}" y="{row_y(m)}" width="{gx1 - gx0:.1f}" height="{row}" rx="4" fill="{t["hair"]}" fill-opacity="0.04"/>')
    c.text(px + pad, row_y(0) + row * 0.5 + 4.5, "CPU", "sans", fs, "muted")
    c.text(px + pad, row_y(4) + row * 0.5 + 4.5, "GPU", "sans", fs, "muted")

    cy, base = py + y_chart, py + y_chart + chart
    c.text(px + pad, cy - 12 - (18 if narrow else 0), "Jobs waiting", "sans", fs, "soft")
    keys = [("first come, first served", t["muted"]), ("my agent", t["text"])]
    x = px + pad if narrow else gx1 - sum(measure(k, "sans", fs) + 20 for k, _ in keys) - 14
    for label, ink in keys:
        c.add(f'<path d="M{x:.1f} {cy - 16}h14" stroke="{ink}" stroke-width="2.5" stroke-linecap="round"/>')
        c.text(x + 20, cy - 12, label, "sans", fs, "soft")
        x += 20 + measure(label, "sans", fs) + 14
    c.add(f'<path d="M{gx0} {base + 0.5}H{gx1}" stroke="{t["hair"]}" stroke-opacity="0.14"/>')

    # a job lands as an outline the moment it is placed...
    c.add('<g class="a z">')
    blocks = []
    seen = defaultdict(int)
    for n, (m, kind, start, stop) in enumerate(RUN["agent"]["jobs"]):
        ink = t["accent"] if kind == "gpu" else t["cpu"]
        box = f'x="{gx0 + start * unit + 0.75:.1f}" y="{row_y(m)}" width="{(stop - start) * unit - 1.5:.1f}" height="{row}" rx="{min(4, (stop - start) * unit / 3):.1f}" fill="{ink}"'
        at = LEAD + start / end * SWEEP - 0.3 + 0.05 * seen[start]
        seen[start] += 1
        css.append(f"@keyframes j{n}{{0%,{pct(at)}{{opacity:0;transform:translateY(-9px)}}{pct(at + 0.45)},100%{{opacity:1;transform:none}}}}"
                   f".j{n}{{animation:j{n} {LOOP}s {EASE} infinite}}")
        c.add(f'<rect class="a j{n}" {box} fill-opacity="0.26"/>')
        blocks.append(f"<rect {box}/>")

    # ...and fills as time passes. The chart of waiting jobs is uncovered by the same sweep.
    most = max(RUN["fifo"]["waiting"] + RUN["agent"]["waiting"])
    lines = []
    for who, ink, area, width in (("fifo", t["muted"], 0.16, 1.5), ("agent", t["text"], 0.20, 2)):
        d, last = "", None
        for step, v in enumerate(RUN[who]["waiting"] + [0]):
            if v != last:
                y = base - v / most * chart
                d += f"M{gx0} {y:.1f}" if last is None else f"H{gx0 + step * unit:.1f}V{y:.1f}"
                last = v
        d += f"H{gx1:.1f}"
        lines.append(f'<path d="{d}V{base}H{gx0}Z" fill="{ink}" fill-opacity="{area}"/>'
                     f'<path d="{d}" fill="none" stroke="{ink}" stroke-width="{width}" stroke-linejoin="round"/>')
    # The window (.w) slides right while its contents (.i) slide back, so they stand still as they are uncovered.
    y0, wide = py + top - 6, gx1 - gx0
    c.add(f'<defs><clipPath id="plot"><rect x="{gx0 - 1}" y="{y0}" width="{wide + 2:.1f}" height="{base - y0 + 1}"/></clipPath></defs>')
    c.add(f'<g clip-path="url(#plot)"><g class="a w"><g clip-path="url(#plot)"><g class="a i">{"".join(blocks)}{"".join(lines)}</g></g></g></g></g>')
    c.add(f'<g class="a p"><path d="M{gx1:.1f} {y0}V{row_y(5) + row + 5}M{gx1:.1f} {cy - 5}V{base}" stroke="{t["text"]}" stroke-opacity="0.6" stroke-width="1.25"/></g>')
    for name, sign in (("w", -1), ("i", 1)):
        css.append(f"@keyframes {name}{{0%,{pct(LEAD)}{{transform:translateX({sign * (wide + 2):.2f}px)}}{pct(LEAD + SWEEP)},100%{{transform:none}}}}"
                   f".{name}{{animation:{name} {LOOP}s linear infinite}}")
    css.append(f"@keyframes z{{0%,{pct(LOOP - FADE)}{{opacity:1}}100%{{opacity:0}}}}.z{{animation:z {LOOP}s linear infinite}}")
    css.append(f"@keyframes p{{0%{{transform:translateX({-wide:.2f}px);opacity:0}}{pct(LEAD)}{{transform:translateX({-wide:.2f}px);opacity:1}}"
               f"{pct(LEAD + SWEEP)}{{transform:none;opacity:1}}{pct(LEAD + SWEEP + 0.3)},100%{{transform:none;opacity:0}}}}"
               f".p{{opacity:0;animation:p {LOOP}s linear infinite}}")
    return css


# sizes of the stacked hero (phone and tablet): name, role, headline, headline line height
HERO_STACK = {360: (38, 16, 16.5, 25), 560: (50, 19, 19, 29)}


def hero_card(theme, w=900):
    t = THEMES[theme]
    role = f'{CFG["role"]}, {CFG["location"].split(",")[0]}'
    if w >= 700:  # desktop: text left, centred against the panel on the right
        pw, pad, x = 484, 20, 36
        px, py = w - pw - pad, pad
        name_s, role_s, body_s, lh = 54, 17, 16.5, 26
        lines = wrap(CFG["headline"], "sans", body_s, px - x - 28, 6)
        h = panel_height(pw) + 2 * pad
        block = name_s * 0.72 + 38 + 40 + (len(lines) - 1) * lh
        y_name = (h - block) / 2 + name_s * 0.72
        y_role, y_body = y_name + 38, y_name + 78
    else:  # phone and tablet: text on top, the panel below it at full width
        name_s, role_s, body_s, lh = HERO_STACK[w]
        pad, x = (12, 24) if w < 500 else (20, 28)
        pw, px = w - 2 * pad, pad
        lines = wrap(CFG["headline"], "sans", body_s, w - 2 * x, 7)
        y_name = 30 + name_s * 0.8
        y_role = y_name + role_s + 14
        y_body = y_role + 14 + lh
        py = int(y_body + (len(lines) - 1) * lh + 28)
        h = py + panel_height(pw) + pad
    c = Card(w, h, theme)
    css = scheduler_panel(c, t, px, py, pw, 13)

    # the text rises in once, one line after the other
    enter = lambda i: f' class="a r" style="animation-delay:{i * 0.07:.2f}s"'
    c.text(x, y_name, CFG["name"], "display", name_s, extra=enter(0))
    c.text(x, y_role, role, "medium", role_s, "accent", extra=enter(1))
    for i, line in enumerate(lines):
        c.text(x, y_body + i * lh, line, "sans", body_s, "soft", extra=enter(2 + i))
    css.append(f"@keyframes r{{from{{opacity:0;transform:translateY(10px)}}}}.r{{animation:r .6s {EASE} backwards}}"
               "@media (prefers-reduced-motion:reduce){.a{animation:none!important}}")
    c.add(f"<style>{''.join(css)}</style>")
    return c.render()


# ----------------------------------------------------------------------------- project pictures
# Every project card opens with a picture of the project itself: a real screenshot from
# media/ or a drawing of its real numbers. Each draws into the box (0, 0, w, h) of card c;
# size is "l", "m" or "s", and a phone tile ("s") is too small for labels.

def picture_file(c, w, h, name, size):
    """media/<name>-<size>.webp, embedded: an SVG inside an <img> cannot load other files."""
    data = base64.b64encode((ROOT / "media" / f"{name}-{size}.webp").read_bytes()).decode()
    c.add(f'<image width="{w}" height="{h}" preserveAspectRatio="xMidYMid slice" href="data:image/webp;base64,{data}"/>')


def picture_waits(c, w, h, data, size):
    """Bars: average job wait per scheduling policy, the trained agent in the accent."""
    t, small = c.t, size == "s"
    pad = 16 if small else 22
    top = 14 if small else (52 if size == "l" else 40)
    pitch = (h - top - (14 if small else 16)) / len(data["rows"])
    bar_h = pitch * (0.62 if small else 0.55)
    x0 = pad if small else pad + 96
    span = w - pad - x0 - (0 if small else 34)
    most = max(v for _, v in data["rows"])
    if not small:
        c.text(pad, 32 if size == "l" else 26, data["title"], "sans", 13, "soft")
    for i, (name, v) in enumerate(data["rows"]):
        y = top + i * pitch
        c.rect(x0, y + (pitch - bar_h) / 2, span * v / most, bar_h, 3, t["accent"] if i == 0 else t["job"][2], hair=False)
        if not small:
            base = y + pitch / 2 + 4.5
            c.text(pad, base, name, "medium" if i == 0 else "sans", 13, "text" if i == 0 else "soft")
            c.text(x0 + span * v / most + 8, base, f"{v:.1f}", "medium" if i == 0 else "sans", 13, "text" if i == 0 else "soft")


def picture_dots(c, w, h, data, size):
    """One dot per customer who left: caught by default, caught after tuning, missed."""
    t, small = c.t, size == "s"
    pad = 16 if small else 22
    counts = [n for _, n in data["groups"]]
    rows = 11
    cols = -(-sum(counts) // rows)
    pitch = (w - 2 * pad) / cols
    top = (h - rows * pitch) / 2 if small else (48 if size == "l" else 38)
    r = pitch * 0.34
    at = [(pad + (i // rows + 0.5) * pitch, top + (i % rows + 0.5) * pitch) for i in range(sum(counts))]
    styles = [f'stroke="{t["accent"]}" stroke-opacity="0.42"', f'stroke="{t["accent"]}"', f'stroke="{t["amber"]}"']
    start = 0
    for n, style in zip(counts, styles):
        d = "".join(f"M{x:.1f} {y:.1f}h0" for x, y in at[start:start + n])
        c.add(f'<path d="{d}" {style} stroke-width="{2 * r:.2f}" stroke-linecap="round"/>')
        start += n
    if small:
        return
    c.text(pad, 32 if size == "l" else 26, data["title"], "sans", 13, "soft")
    x, y = pad, h - (15 if size == "l" else 12)
    groups = data["groups"] if size == "l" else data["groups_short"]
    inks = [(t["accent"], 0.42), (t["accent"], 1), (t["amber"], 1)] if size == "l" else [(t["accent"], 1), (t["amber"], 1)]
    for (label, n), (ink, o) in zip(groups, inks):
        c.add(f'<circle cx="{x + 4}" cy="{y - 4.5}" r="4" fill="{ink}" fill-opacity="{o}"/>')
        label = f"{n} {label}"
        c.text(x + 13, y, label, "sans", 13, "soft")
        x += 13 + measure(label, "sans", 13) + 16


# graph.txt from the project, replayed with its own rules: a traveler rests DWELL seconds on
# every node, an edge of weight w takes w * STEP seconds, and a node holds one traveler.
GRAPH_EDGES = {(0, 1): 10, (0, 2): 3, (1, 3): 2, (2, 1): 4, (2, 3): 8, (3, 4): 5}
GRAPH_AT = {0: (0.10, 0.50), 1: (0.40, 0.24), 2: (0.34, 0.78), 3: (0.66, 0.50), 4: (0.90, 0.50)}
TRAVELERS = [(0, 4), (1, 4), (2, 3)]
DWELL, STEP = 1.0, 0.3


def shortest(a, b):
    best, todo = {}, [(0, [a])]
    while todo:
        cost, path = min(todo)
        todo.remove((cost, path))
        if path[-1] == b:
            return path
        if best.setdefault(path[-1], cost) < cost:
            continue
        todo += [(cost + w, path + [v]) for (u, v), w in GRAPH_EDGES.items() if u == path[-1] and v not in path]


def replay():
    """For each traveler, [(arrives, leaves, node)]. First to reach a node takes it; the next one waits outside."""
    paths = [shortest(a, b) for a, b in TRAVELERS]
    stops = [[(0.0, DWELL, p[0])] for p in paths]
    free = {p[0]: DWELL for p in paths}  # when each node is next empty
    while any(len(s) < len(p) for s, p in zip(stops, paths)):
        reach = [(stops[i][-1][1] + STEP * GRAPH_EDGES[(p[len(stops[i]) - 1], p[len(stops[i])])], i)
                 for i, p in enumerate(paths) if len(stops[i]) < len(p)]
        at, i = min(reach)
        node = paths[i][len(stops[i])]
        at = max(at, free.get(node, 0))
        stops[i].append((at, at + DWELL, node))
        free[node] = at + DWELL
    return stops


def picture_graph(c, w, h, data, size):
    t, small = c.t, size == "s"
    r, dot = (8, 5) if small else ((12, 7.5) if size == "l" else (11, 7))
    xy = {n: (w * x, h * y) for n, (x, y) in GRAPH_AT.items()}
    for (a, b), weight in GRAPH_EDGES.items():
        (x1, y1), (x2, y2) = xy[a], xy[b]
        d = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        ux, uy = (x2 - x1) / d, (y2 - y1) / d
        ex, ey = x2 - ux * (r + 4), y2 - uy * (r + 4)
        c.add(f'<path d="M{x1 + ux * r:.1f} {y1 + uy * r:.1f}L{ex:.1f} {ey:.1f}'
              f'M{ex - ux * 6 - uy * 3.5:.1f} {ey - uy * 6 + ux * 3.5:.1f}L{ex:.1f} {ey:.1f}L{ex - ux * 6 + uy * 3.5:.1f} {ey - uy * 6 - ux * 3.5:.1f}" '
              f'fill="none" stroke="{t["muted"]}" stroke-opacity="0.6" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>')
        if not small:
            c.text((x1 + x2) / 2, (y1 + y2) / 2 + 4.5, weight, "mono", 12, "soft", "middle",
                   extra=f' stroke="{t["raised"]}" stroke-width="7" stroke-linejoin="round" paint-order="stroke"')
    for n, (x, y) in xy.items():
        c.add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{t["card"]}" stroke="{t["muted"]}" stroke-width="1.5"/>')
        if not small:
            c.text(x, y + (r + 17 if n == 2 else -r - 8), n, "mono", 12, "soft", "middle")

    stops = replay()
    fade = 0.4
    end = max(s[-1][1] for s in stops) + 0.6
    loop = end + fade
    css, inks = [], [t["accent"], t["amber"], t["text"]]
    still = 1.45  # the moment shown when motion is reduced: all three are between nodes
    for i, s in enumerate(stops):
        frames, rest = [], None
        for k, (arrive, leave, node) in enumerate(s):
            x, y = xy[node]
            frames.append((arrive, x, y))
            frames.append((leave if k + 1 < len(s) else end + fade, x, y))
            if k + 1 < len(s):
                nx, ny = xy[s[k + 1][2]]
                travel = STEP * GRAPH_EDGES[(node, s[k + 1][2])]
                if s[k + 1][0] > leave + travel + 0.01:  # node taken: stop at its edge until it is free
                    d = ((nx - x) ** 2 + (ny - y) ** 2) ** 0.5
                    q = 1 - (r + dot + 3) / d
                    frames.append((leave + travel * q, x + (nx - x) * q, y + (ny - y) * q))
                    frames.append((s[k + 1][0] - travel * (1 - q), x + (nx - x) * q, y + (ny - y) * q))
        for (ta, xa, ya), (tb, xb, yb) in zip(frames, frames[1:]):
            if ta <= still <= tb and rest is None:
                q = (still - ta) / (tb - ta) if tb > ta else 0
                rest = (xa + (xb - xa) * q, ya + (yb - ya) * q)
        pct = lambda s_: f"{s_ / loop * 100:.2f}%"
        gone = s[-1][1]  # done: fades out and leaves the node to the next one
        css.append(f"@keyframes f{i}{{0%{{opacity:0}}{pct(fade)}{{opacity:1}}{pct(gone - fade)}{{opacity:1}}{pct(gone)}{{opacity:0}}100%{{opacity:0}}}}"
                   f".t{i} circle{{animation:f{i} {loop:.2f}s linear infinite}}")
        css.append(f"@keyframes t{i}{{" + "".join(f"{pct(a)}{{transform:translate({x:.1f}px,{y:.1f}px)}}" for a, x, y in frames) + "}")
        css.append(f".t{i}{{transform:translate({rest[0]:.1f}px,{rest[1]:.1f}px);animation:t{i} {loop:.2f}s linear infinite}}")
        c.add(f'<g class="t{i}"><circle r="{dot}" fill="{inks[i]}"/></g>')
    css.append("@media (prefers-reduced-motion:reduce){[class^=t],[class^=t] circle{animation:none}}")
    c.add(f"<style>{''.join(css)}</style>")


def picture_stack(c, w, h, data, size):
    """No picture given: the tools it is built with, set large."""
    fs, pad = {"l": (26, 22), "m": (22, 18), "s": (15, 14)}[size]
    for i, line in enumerate(wrap(", ".join(data["stack"]), "display", fs, w - 2 * pad, 3)):
        c.text(pad, pad + fs + i * fs * 1.3, line, "display", fs, "muted")


def draw_picture(c, p, theme, w, h, size):
    pic = p.get("picture") or {"type": "stack", "stack": p["stack"]}
    c.add(f'<clipPath id="pic"><path d="M1 {h}V{c.radius}A{c.radius - 1} {c.radius - 1} 0 0 1 {c.radius} 1H{w - c.radius}'
          f'A{c.radius - 1} {c.radius - 1} 0 0 1 {w - 1} {c.radius}V{h}Z"/></clipPath><g clip-path="url(#pic)">')
    c.rect(0, 0, w, h, 0, c.t["raised"], hair=False)
    if pic["type"] == "file":
        picture_file(c, w, h, pic["file"].replace("{theme}", theme), size)
    else:
        {"waits": picture_waits, "dots": picture_dots, "graph": picture_graph, "stack": picture_stack}[pic["type"]](c, w, h, pic, size)
    c.add("</g>")
    c.hairline(1, h, w - 1)


# ----------------------------------------------------------------------------- project cards
# Two cards share a row at 50% each; the space between them is inside the SVGs.
# w: card width, gap: space between two cards, title/body: font sizes, lines: longest summary (0 = none)
CARD = {
    "l": {"w": 436, "gap": 16, "pad": 22, "title": 20, "body": 14, "lh": 21, "lines": 3, "foot": 13},
    "m": {"w": 320, "gap": 12, "pad": 18, "title": 20, "body": 15, "lh": 22, "lines": 5, "foot": 14},
    "s": {"w": 200, "gap": 10, "pad": 14, "title": 18, "body": 0, "lh": 0, "lines": 0, "foot": 14.5},
}


def status_color(t, p):
    return {"Live": t["accent"], "In progress": t["amber"]}.get(p["status"], t["muted"])


def title_lines(p, size):
    s = CARD[size]
    room = s["w"] - 2 * s["pad"]
    if size == "l":  # the status sits on the title's first line
        room -= measure(p["status"], "sans", 13) + 20
    return wrap(p["title"], "display", s["title"], room, 3)


def summary_lines(p, size):
    s = CARD[size]
    return wrap(p["summary"], "sans", s["body"], s["w"] - 2 * s["pad"], s["lines"]) if s["lines"] else []


def card_layout(projects, size):
    """One height for every card of a size, from the card with the most text."""
    s = CARD[size]
    pic = s["w"] // 2
    y_title = pic + s["title"] + 16
    text = max((len(title_lines(p, size)) - 1) * s["title"] * 1.22
               + (s["lh"] * len(summary_lines(p, size)) + 7 if s["lines"] else 0) for p in projects)
    return {"pic": pic, "y_title": y_title, "h": int(y_title + text + 18 + 40)}


def project_card(p, theme, size, L, side):
    t, s = THEMES[theme], CARD[size]
    w, h, pad = s["w"], L["h"], s["pad"]
    c = Card(w, h, theme, radius=14 if size != "s" else 12, margin=8,
             left=s["gap"] // 2 if side else 0, right=0 if side else s["gap"] // 2)
    draw_picture(c, p, theme, w, L["pic"], size)
    title = title_lines(p, size)
    for i, line in enumerate(title):
        c.text(pad, L["y_title"] + i * s["title"] * 1.22, line, "display", s["title"])
    if size == "l":
        c.text(w - pad, L["y_title"], p["status"], "sans", 13, "soft", "end")
        c.dot(w - pad - measure(p["status"], "sans", 13) - 11, L["y_title"] - 4.5, status_color(t, p))
    if s["lines"]:
        y = L["y_title"] + (len(title) - 1) * s["title"] * 1.22 + s["lh"] + 7
        for i, line in enumerate(summary_lines(p, size)):
            c.text(pad, y + i * s["lh"], line, "sans", s["body"], "soft")
    c.hairline(pad, h - 40, w - pad)
    if size == "s":
        c.text(pad, h - 15, p["cta"], "medium", s["foot"], "accent")
        return c.render()
    c.text(w - pad, h - 15, p["cta"], "medium", s["foot"], "accent", "end")
    room = w - 2 * pad - measure(p["cta"], "medium", s["foot"]) - 16
    stack = list(p["stack"])
    while len(stack) > 1 and measure(", ".join(stack), "sans", s["foot"]) > room:
        stack.pop()  # the full list is in "Project details"
    c.text(pad, h - 15, ", ".join(stack), "sans", s["foot"], "muted")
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


def button_card(kind, label, theme, main=False):
    t = THEMES[theme]
    w = int(measure(label, "medium", 14) + 64)
    c = Card(w, 44, theme, frame=False)
    c.rect(0.5, 0.5, w - 1, 43, 10, t["text"] if main else t["raised"], hair=not main)
    c.add(f'<g transform="translate(18 14) scale(0.667)" fill="{t["card"] if main else t["soft"]}"><path d="{ICONS[kind]}"/></g>')
    c.text(44, 27, label, "medium", 14, "card" if main else "text")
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


def table(rows):
    return "<table>\n" + "\n".join(f"<tr><td><b>{esc(k).replace(' ', '&nbsp;')}</b></td><td>{v}</td></tr>" for k, v in rows) + "\n</table>"


def readme(projects):
    L = CFG["links"]
    buttons = []
    if L.get("email"): buttons.append(picture("button-email.svg", f'Email {L["email"]}', f'mailto:{L["email"]}', height=44))
    if L.get("linkedin"): buttons.append(picture("button-linkedin.svg", "LinkedIn", L["linkedin"], height=44))
    buttons_html = "\n  ".join(buttons)

    # no space between the cards: two at 50% fill a row exactly, so their edges line up with the hero
    cards = "".join(responsive(f'project-{p["slug"]}.svg', f'{p["title"]}: {p["summary"]} {p.get("picture", {}).get("alt", "")}'.strip(), p["href"], "50%")
                    for p in projects)

    details = []
    for p in projects:
        links = []
        if p.get("link"): links.append(f'[{p.get("link_label", "Live site")}]({p["link"]})')
        if p.get("repo_url") or p.get("code"): links.append(f'[{p.get("code_label", "Code")}]({p.get("repo_url") or p["code"]})')
        meta = f'{p["kind"]}, {", ".join(p["stack"])}, {p["period"]}' + (f' · {" · ".join(links)}' if links else "")
        bullets = "\n".join(f"- {b}" for b in p["bullets"])
        details.append(f'#### {p["title"]}\n{meta}\n\n{bullets}')

    skills = table((g, esc(", ".join(items))) for g, items in CFG["skills"])
    background = table((k, esc(v)) for k, v in CFG["background"])

    return f"""<!-- Generated by scripts/generate_profile.py from profile.config.json. Edit that file, not this one. -->

<p>
  {responsive("hero.svg", f'{CFG["name"]}, {CFG["role"]} in {CFG["location"]}. ' + CFG.get("hero_caption", ""), L.get("linkedin") or L["github"], "100%")}
</p>

<p>
  {buttons_html}
</p>

{CFG["summary"]}

## Projects

<p>
  {cards}
</p>

<details>
<summary><b>What I built in each project</b></summary>

{(chr(10) * 2).join(details)}

</details>

## Skills

{skills}

<p>
  {responsive("languages.svg", "Share of each language in my public repositories", f'https://github.com/{CFG["login"]}?tab=repositories', "100%")}
</p>

## Background

{background}
"""


# ----------------------------------------------------------------------------- main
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

    projects = []
    for p in CFG["projects"]:
        p = dict(p)
        repo = by_name.get((p.get("repo") or "").lower())
        if repo:
            p["repo_url"] = repo["url"]
        if repo or not p.get("link"):
            cta, p["href"] = "View code", p.get("repo_url") or p.get("code") or CFG["links"]["github"]
        else:
            cta, p["href"] = "Open site", p["link"]
        p.setdefault("cta", cta)
        projects.append(p)

    langs = languages(repos)
    if ASSETS.exists():
        shutil.rmtree(ASSETS)  # assets are generated only, so stale cards never linger
    layouts = {size: card_layout(projects, size) for size in CARD}
    files = {}
    for theme in THEMES:
        for size, w in HERO_W.items():
            sub = "" if size == "l" else f"{size}/"
            files[f"{theme}/{sub}hero.svg"] = hero_card(theme, w)
            files[f"{theme}/{sub}languages.svg"] = languages_card(langs, theme, w)
        for i, p in enumerate(projects):
            for size, L in layouts.items():
                sub = "" if size == "l" else f"{size}/"
                files[f'{theme}/{sub}project-{p["slug"]}.svg'] = project_card(p, theme, size, L, i % 2)
        if CFG["links"].get("linkedin"):
            files[f"{theme}/button-linkedin.svg"] = button_card("linkedin", "LinkedIn", theme)
        if CFG["links"].get("email"):
            files[f"{theme}/button-email.svg"] = button_card("email", CFG["links"]["email"], theme, main=True)
    for name, svg in files.items():
        path = ASSETS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg, encoding="utf-8", newline="\n")

    (ROOT / "README.md").write_text(readme(projects), encoding="utf-8", newline="\n")
    print(f"Wrote {len(files)} cards")
    sys.stdout.reconfigure(errors="replace")  # a Windows console may not have every letter
    for t in dict.fromkeys(TRUNCATED):
        print("Cut short:", t)


if __name__ == "__main__":
    main()
