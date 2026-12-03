#!/usr/bin/env python3
"""
Builds the profile README and its cards from profile.config.json (your CV content)
plus live GitHub data. Runs every day from .github/workflows/update-profile.yml.

Edit profile.config.json, not README.md: the README is rewritten on every run.

  GITHUB_TOKEN   token for the GraphQL API (the workflow passes it in)
  GITHUB_LOGIN   the profile owner (defaults to "login" in the config)

Offline test:  python scripts/generate_profile.py --fixture sample.json
Requires: fonttools  (pip install fonttools)
"""
import base64, datetime as dt, io, json, os, re, sys, urllib.request
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CFG = json.loads((ROOT / "profile.config.json").read_text(encoding="utf-8"))
TODAY = dt.datetime.now(dt.timezone.utc).date()

# ----------------------------------------------------------------------------- design tokens
C = {
    "bg1": "#0c2a27",      # deep lagoon
    "bg2": "#0a1e26",      # ink teal
    "panel": "#081a1b",
    "line": "#5fd6c4",     # sea glass (borders, accents)
    "accent": "#5fd6c4",
    "text": "#e8f5f2",     # foam
    "soft": "#b4d3cd",     # mist
    "muted": "#86aaa3",    # kelp
    "sand": "#e9c46a",     # warm highlight for live values
}
SERIES = ["#5fd6c4", "#e9c46a", "#8fb8ff", "#f19c79", "#c3a6ff", "#9ad17a"]
HEAT = ["#123430", "#1f5c53", "#2f8f80", "#4cc3ae", "#a8eadd"]

FONTS = {  # key: (file, css family, weight, fallback stack)
    "sans":    ("Inter-Regular.woff",     "PSans",    400, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "semi":    ("Inter-SemiBold.woff",    "PSans",    600, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "display": ("InterDisplay-Bold.woff", "PDisplay", 700, "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"),
    "mono":    ("DejaVuSansMono.woff",    "PMono",    400, "'DejaVu Sans Mono', Consolas, monospace"),
}
_font_cache = {}


def font(key):
    if key not in _font_cache:
        tt = TTFont(ROOT / "fonts" / FONTS[key][0])
        _font_cache[key] = (tt, tt.getBestCmap(), tt["hmtx"].metrics, tt["head"].unitsPerEm)
    return _font_cache[key]


def measure(text, key, size):
    tt, cmap, hmtx, upm = font(key)
    w = 0
    for ch in text:
        g = cmap.get(ord(ch))
        w += hmtx[g][0] if g in hmtx else upm * 0.55
    return w * size / upm


def wrap(text, key, size, max_w, max_lines):
    words, lines, cur = (text or "").split(), [], ""
    for i, word in enumerate(words):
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
            lines[-1] = last.rstrip(",;:·") + "…"
            return lines
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def esc(s):
    return escape(str(s if s is not None else ""), {'"': "&quot;"})


# ----------------------------------------------------------------------------- card builder
class Card:
    def __init__(self, w, h, frame=True):
        self.w, self.h, self.frame = w, h, frame
        self.parts, self.used = [], defaultdict(set)

    def add(self, s):
        self.parts.append(s)

    def text(self, x, y, s, key="sans", size=14, fill=None, anchor=None, extra="", inner=""):
        fam, weight = FONTS[key][1], FONTS[key][2]
        self.used[key].update(str(s))
        a = f' text-anchor="{anchor}"' if anchor else ""
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}, {FONTS[key][3]}" font-weight="{weight}" '
                 f'font-size="{size}" fill="{fill or C["text"]}"{a} {extra}>{esc(s)}{inner}</text>')

    def chip(self, x, y, label, size=12.5, key="semi", fill=None, stroke=None, color=None, h=26):
        w = measure(label, key, size) + 24
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" rx="{h/2}" fill="{fill or "#0e2f2b"}" '
                 f'stroke="{stroke or C["line"]}" stroke-opacity="0.35"/>')
        self.text(x + w / 2, y + h / 2 + size * 0.36, label, key, size, color or C["soft"], "middle")
        return w

    def panel(self, x, y, w, h, rx=12):
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{C["panel"]}" '
                 f'fill-opacity="0.55" stroke="{C["line"]}" stroke-opacity="0.18"/>')

    def _fontface(self):
        css = []
        for key, chars in self.used.items():
            path = ROOT / "fonts" / FONTS[key][0]
            opts = ft_subset.Options()
            opts.flavor = "woff"
            opts.layout_features = ["kern"]
            tt = TTFont(path)
            sub = ft_subset.Subsetter(opts)
            sub.populate(text="".join(chars) + " ")
            sub.subset(tt)
            buf = io.BytesIO()
            tt.flavor = "woff"
            tt.save(buf)
            b64 = base64.b64encode(buf.getvalue()).decode()
            css.append(f"@font-face{{font-family:{FONTS[key][1]};font-weight:{FONTS[key][2]};"
                       f"src:url(data:font/woff;base64,{b64}) format('woff');}}")
        return "\n".join(css)

    def render(self):
        w, h = self.w, self.h
        frame = ""
        if self.frame:
            frame = f'''<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="18" fill="url(#bg)"/>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="18" fill="url(#halo)"/>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="18" fill="none" stroke="{C["line"]}" stroke-opacity="0.3"/>'''
        return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">
<defs>
<style>{self._fontface()}</style>
<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{C["bg1"]}"/><stop offset="1" stop-color="{C["bg2"]}"/></linearGradient>
<radialGradient id="halo" cx="0.12" cy="0" r="0.9"><stop offset="0" stop-color="{C["accent"]}" stop-opacity="0.13"/><stop offset="1" stop-color="{C["accent"]}" stop-opacity="0"/></radialGradient>
<filter id="soft" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
</defs>
{frame}
{chr(10).join(self.parts)}
</svg>
'''


# ----------------------------------------------------------------------------- GitHub data
QUERY = """
query($login: String!) {
  user(login: $login) {
    name login bio location avatarUrl
    followers { totalCount } following { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name url description stargazerCount forkCount pushedAt isArchived
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) { totalSize edges { size node { name } } }
      }
    }
    contributionsCollection {
      totalCommitContributions totalPullRequestContributions totalIssueContributions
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


def avatar_uri(url):
    if not url:
        return None
    try:
        sep = "&" if "?" in url else "?"
        req = urllib.request.Request(f"{url}{sep}s=180", headers={"User-Agent": "profile-readme-generator"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return f"data:{r.headers.get_content_type()};base64," + base64.b64encode(r.read()).decode()
    except Exception as e:
        print("avatar skipped:", e)
        return None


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
    return f"{n/1000:.1f}k" if n >= 10000 else f"{n:,}"


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def languages(repos):
    sizes = defaultdict(int)
    for r in repos:
        for e in (r.get("languages") or {}).get("edges", []):
            sizes[e["node"]["name"]] += e["size"]
    total = sum(sizes.values())
    if not total:
        return []
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1])
    out = [(n, s * 100 / total) for n, s in ranked[:5]]
    rest = sum(s for _, s in ranked[5:])
    return out + ([("Other", rest * 100 / total)] if rest else [])


def streaks(days):
    seq = [(dt.date.fromisoformat(d["date"]), d["contributionCount"]) for d in days]
    seq = [s for s in seq if s[0] <= TODAY]
    longest = run = 0
    for _, c in seq:
        run = run + 1 if c else 0
        longest = max(longest, run)
    rev = list(reversed(seq))
    if rev and not rev[0][1]:
        rev = rev[1:]  # today may not have activity yet
    current = 0
    for _, c in rev:
        if not c:
            break
        current += 1
    active = sum(1 for _, c in seq if c)
    best = max(seq, key=lambda s: s[1]) if seq else (TODAY, 0)
    return current, longest, active, best


# ----------------------------------------------------------------------------- cards
def header_card(u, avatar):
    c = Card(900, 250)
    cx, cy, r = 112, 125, 62
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{r+7}" fill="none" stroke="{C["line"]}" stroke-opacity="0.25"/>')
    if avatar:
        c.add(f'<clipPath id="av"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>'
              f'<image href="{avatar}" xlink:href="{avatar}" x="{cx-r}" y="{cy-r}" width="{2*r}" height="{2*r}" '
              f'clip-path="url(#av)" preserveAspectRatio="xMidYMid slice"/>')
    else:
        c.add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#0e2f2b"/>')
        initials = "".join(p[0] for p in CFG["name"].split()[:2]).upper()
        c.text(cx, cy + 15, initials, "display", 40, C["text"], "middle")
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{C["line"]}" stroke-opacity="0.7" stroke-width="1.5"/>')

    x = 212
    c.text(x, 92, CFG.get("name") or u["name"], "display", 44)
    c.text(x, 122, f'{CFG["role"]}  ·  {CFG["location"]}', "semi", 16, C["accent"])
    for i, line in enumerate(wrap(CFG["headline"], "sans", 15, 900 - x - 44, 2)):
        c.text(x, 152 + i * 22, line, "sans", 15, C["soft"])
    cx2 = x
    for chip in CFG.get("header_chips", []):
        cx2 += c.chip(cx2, 190, chip) + 8
    return c.render()


FONT5x7 = {
 "A":["01110","10001","10001","11111","10001","10001","10001"],"B":["11110","10001","10001","11110","10001","10001","11110"],
 "C":["01111","10000","10000","10000","10000","10000","01111"],"D":["11110","10001","10001","10001","10001","10001","11110"],
 "E":["11111","10000","10000","11110","10000","10000","11111"],"F":["11111","10000","10000","11110","10000","10000","10000"],
 "G":["01111","10000","10000","10011","10001","10001","01111"],"H":["10001","10001","10001","11111","10001","10001","10001"],
 "I":["11111","00100","00100","00100","00100","00100","11111"],"J":["00111","00010","00010","00010","00010","10010","01100"],
 "K":["10001","10010","10100","11000","10100","10010","10001"],"L":["10000","10000","10000","10000","10000","10000","11111"],
 "M":["10001","11011","10101","10101","10001","10001","10001"],"N":["10001","11001","10101","10011","10001","10001","10001"],
 "O":["01110","10001","10001","10001","10001","10001","01110"],"P":["11110","10001","10001","11110","10000","10000","10000"],
 "Q":["01110","10001","10001","10001","10101","10010","01101"],"R":["11110","10001","10001","11110","10100","10010","10001"],
 "S":["01111","10000","10000","01110","00001","00001","11110"],"T":["11111","00100","00100","00100","00100","00100","00100"],
 "U":["10001","10001","10001","10001","10001","10001","01110"],"V":["10001","10001","10001","10001","10001","01010","00100"],
 "W":["10001","10001","10001","10101","10101","10101","01010"],"X":["10001","10001","01010","00100","01010","10001","10001"],
 "Y":["10001","10001","01010","00100","00100","00100","00100"],"Z":["11111","00001","00010","00100","01000","10000","11111"],
 " ":["00000"]*7,
}


def terminal_card(status):
    c = Card(900, 236)
    for i, col in enumerate(["#ff5f57", "#febc2e", "#28c840"]):
        c.add(f'<circle cx="{30 + i*20}" cy="28" r="6" fill="{col}" fill-opacity="0.85"/>')
    c.text(450, 33, CFG["terminal_title"], "mono", 12.5, C["muted"], "middle")
    c.add(f'<line x1="1" y1="50" x2="899" y2="50" stroke="{C["line"]}" stroke-opacity="0.18"/>')
    text = "".join(ch for ch in CFG["name"].upper() if ch in FONT5x7)[:14]
    px, gap, lgap = 9.0, 2.2, 13
    lw = 5 * (px + gap) + lgap
    scale = min(1.0, 820 / (len(text) * lw))
    px, gap, lw = px * scale, gap * scale, lw * scale
    x0 = (900 - (len(text) * lw - lgap * scale)) / 2
    cells = []
    for i, ch in enumerate(text):
        for r, row in enumerate(FONT5x7[ch]):
            for k, bit in enumerate(row):
                if bit == "1":
                    d = i * 0.12 + r * 0.02
                    cells.append(f'<rect x="{x0 + i*lw + k*(px+gap):.1f}" y="{70 + r*(px+gap):.1f}" width="{px:.1f}" height="{px:.1f}" rx="1.6">'
                                 f'<animate attributeName="opacity" values="0;0;1" keyTimes="0;{d/(d+0.3):.3f};1" dur="{d+0.3:.2f}s" fill="freeze"/></rect>')
    c.add(f'<g fill="{C["accent"]}">{"".join(cells)}</g>')
    c.text(36, 186, "$ " + CFG["terminal_command"], "mono", 13.5, C["soft"])
    c.text(36, 210, status, "mono", 13.5, C["sand"],
           inner=f'<tspan fill="{C["accent"]}"> ▌<animate attributeName="opacity" values="1;0;1" dur="1.1s" repeatCount="indefinite"/></tspan>')
    return c.render()


def now_card(items):
    c = Card(900, 158)
    c.text(30, 40, "Right now", "semi", 15, C["text"])
    c.text(870, 40, f"Updated {nice_date(TODAY)}", "sans", 12.5, C["muted"], "end")
    bw = (900 - 60 - 2 * 14) / 3
    for i, (label, title, sub, live) in enumerate(items):
        x = 30 + i * (bw + 14)
        c.panel(x, 58, bw, 76)
        c.add(f'<rect x="{x+14:.1f}" y="74" width="3" height="44" rx="1.5" fill="{C["sand"] if live else C["accent"]}"/>')
        c.text(x + 30, 80, label, "sans", 12.5, C["muted"])
        c.text(x + 30, 103, wrap(title, "semi", 17, bw - 44, 1)[0], "semi", 17, C["text"])
        c.text(x + 30, 123, wrap(sub, "sans", 12.5, bw - 44, 1)[0], "sans", 12.5, C["soft"])
    return c.render()


def project_card(p, idx):
    w, h = 440, 212
    c = Card(w, h)
    color = SERIES[idx % len(SERIES)]
    c.add(f'<rect x="1" y="26" width="3" height="{h-52}" rx="1.5" fill="{color}"/>')
    c.text(26, 38, f'{p["kind"]}  ·  {p["period"]}', "sans", 12.5, C["muted"])
    status_col = {"Live": C["sand"], "In progress": "#8fb8ff"}.get(p["status"], C["accent"])
    sw = measure(p["status"], "semi", 11.5) + 26
    c.add(f'<rect x="{w-22-sw:.1f}" y="22" width="{sw:.1f}" height="22" rx="11" fill="{status_col}" fill-opacity="0.12" '
          f'stroke="{status_col}" stroke-opacity="0.5"/><circle cx="{w-22-sw+11:.1f}" cy="33" r="3" fill="{status_col}"/>')
    c.text(w - 22 - sw / 2 + 5, 37.2, p["status"], "semi", 11.5, status_col, "middle")
    c.text(26, 72, p["title"], "display", 22)
    for i, line in enumerate(wrap(p["summary"], "sans", 13.5, w - 52, 2)):
        c.text(26, 98 + i * 19, line, "sans", 13.5, C["soft"])
    x = 26
    for s in p["stack"]:
        cw = measure(s, "semi", 11.5) + 24
        if x + cw > w - 24:
            break
        x += c.chip(x, 140, s, 11.5, h=23) + 6
    c.add(f'<line x1="26" y1="{h-38}" x2="{w-24}" y2="{h-38}" stroke="{C["line"]}" stroke-opacity="0.14"/>')
    c.text(26, h - 16, p["footer"], "sans", 12, C["muted"])
    c.text(w - 24, h - 16, p["cta"], "semi", 12, C["accent"], "end")
    return c.render()


def skills_card(groups, langs):
    w = 900
    col_w = (w - 60 - 2 * 20) / 3
    # lay out chips first to know the height
    layouts, max_rows = [], 0
    for _, items in groups:
        rows, x, row = [[]], 0, 0
        for s in items:
            cw = measure(s, "semi", 12) + 24
            if x + cw > col_w and x > 0:
                rows.append([]); x = 0
            rows[-1].append(s); x += cw + 6
        layouts.append(rows); max_rows = max(max_rows, len(rows))
    chips_h = max_rows * 32
    h = 86 + chips_h + 22 + (100 if langs else 6)
    c = Card(w, h)
    c.text(30, 40, "What I work with", "semi", 15)
    c.text(870, 40, "From my CV", "sans", 12.5, C["muted"], "end")
    for gi, ((title, _), rows) in enumerate(zip(groups, layouts)):
        gx = 30 + gi * (col_w + 20)
        c.text(gx, 72, title, "semi", 13, C["accent"])
        for ri, row in enumerate(rows):
            x = gx
            for s in row:
                x += c.chip(x, 86 + ri * 32, s, 12, h=24) + 6
    if langs:
        y = 86 + chips_h + 22
        c.add(f'<line x1="30" y1="{y}" x2="{w-30}" y2="{y}" stroke="{C["line"]}" stroke-opacity="0.14"/>')
        c.text(30, y + 30, "Code in my public repositories", "semi", 13, C["text"])
        c.text(w - 30, y + 30, f"Live from GitHub · {nice_date(TODAY)}", "sans", 12, C["muted"], "end")
        bx, by, bw = 30, y + 44, w - 60
        c.add(f'<clipPath id="bar"><rect x="{bx}" y="{by}" width="{bw}" height="10" rx="5"/></clipPath><g clip-path="url(#bar)">')
        x = bx
        for i, (name, pct) in enumerate(langs):
            seg = bw * pct / 100
            c.add(f'<rect x="{x:.1f}" y="{by}" width="{seg + 0.5:.1f}" height="10" fill="{SERIES[i % len(SERIES)]}"/>')
            x += seg
        c.add("</g>")
        x = bx
        for i, (name, pct) in enumerate(langs):
            label = f"{name} {pct:.1f}%" if pct < 10 else f"{name} {pct:.0f}%"
            c.add(f'<circle cx="{x+5:.1f}" cy="{by+31}" r="4.5" fill="{SERIES[i % len(SERIES)]}"/>')
            c.text(x + 15, by + 35.5, label, "sans", 12.5, C["soft"])
            x += measure(label, "sans", 12.5) + 36
    return c.render()


def stats_card(tiles):
    c = Card(900, 176)
    c.text(30, 40, "The last 12 months on GitHub", "semi", 15)
    c.text(870, 40, f"Updated {nice_date(TODAY)}", "sans", 12.5, C["muted"], "end")
    tw = (900 - 60 - 5 * 12) / 6
    for i, (value, label) in enumerate(tiles):
        x = 30 + i * (tw + 12)
        c.panel(x, 58, tw, 92)
        c.text(x + tw / 2, 106, value, "display", 30, C["text"], "middle")
        c.text(x + tw / 2, 132, label, "sans", 12.5, C["muted"], "middle")
    return c.render()


def trail_card(weeks, total, current, longest, active):
    w, h = 900, 236
    c = Card(w, h)
    c.text(30, 40, f"{fmt(total)} contributions in the last year", "semi", 15)
    right = f"Current streak {plural(current, 'day')}  ·  longest {longest}" if current else f"{plural(active, 'active day')}  ·  longest streak {longest}"
    c.text(w - 30, 40, right, "sans", 12.5, C["soft"], "end")
    s, g = 12.5, 3.3
    cols = len(weeks)
    x0 = (w - (cols * (s + g) - g)) / 2
    y0 = 64
    counts = sorted(d["contributionCount"] for wk in weeks for d in wk["contributionDays"] if d["contributionCount"])
    q = [counts[min(int(len(counts) * f), len(counts) - 1)] for f in (0.25, 0.5, 0.75)] if counts else [1, 2, 3]

    def level(n):
        return 0 if not n else 1 + sum(n > t for t in q)

    dur, travel = 14, 0.82
    cells, pts = [], []
    for ci, wk in enumerate(weeks):
        days = wk["contributionDays"]
        first = dt.date.fromisoformat(days[0]["date"]).isoweekday() % 7
        rows = [first + k for k in range(len(days))]
        for d, r in zip(days, rows):
            x, y = x0 + ci * (s + g), y0 + r * (s + g)
            lv = level(d["contributionCount"])
            tip = f'<title>{d["contributionCount"]} on {d["date"]}</title>'
            if lv:
                t = ci / cols * travel
                cells.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{s}" height="{s}" rx="2.6" fill="{HEAT[lv]}">{tip}'
                             f'<animate attributeName="fill" values="{HEAT[lv]};{HEAT[lv]};{HEAT[0]};{HEAT[0]};{HEAT[lv]}" '
                             f'keyTimes="0;{t:.3f};{t+0.004:.3f};0.97;1" dur="{dur}s" repeatCount="indefinite"/></rect>')
            else:
                cells.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{s}" height="{s}" rx="2.6" fill="{HEAT[0]}">{tip}</rect>')
        cx = x0 + ci * (s + g) + s / 2
        top, bot = y0 + rows[0] * (s + g) + s / 2, y0 + rows[-1] * (s + g) + s / 2
        pts += [(cx, top), (cx, bot)] if ci % 2 == 0 else [(cx, bot), (cx, top)]
    path = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    c.add("".join(cells))
    c.add("".join(
        f'<circle r="{5.2 - k*0.7:.1f}" fill="{C["sand"] if k == 0 else C["text"]}" opacity="{1 - k*0.17:.2f}"'
        '>'
        f'<animateMotion path="{path}" dur="{dur}s" begin="-{k*0.07:.2f}s" repeatCount="indefinite" '
        f'keyPoints="0;1;1" keyTimes="0;{travel};1" calcMode="linear"/></circle>' for k in range(5)))
    ly = h - 30
    months = []
    for ci, wk in enumerate(weeks):
        d0 = dt.date.fromisoformat(wk["contributionDays"][0]["date"])
        if d0.day <= 7 and ci < cols - 2:
            months.append((x0 + ci * (s + g), d0.strftime("%b")))
    lx = w - 30 - (5 * 16 + measure("Less", "sans", 11) + measure("More", "sans", 11) + 16)
    for x, m in months:
        if x + measure(m, "sans", 11) < lx - 12:
            c.text(x, ly + 4, m, "sans", 11, C["muted"])
    c.text(lx, ly + 4, "Less", "sans", 11, C["muted"])
    lx += measure("Less", "sans", 11) + 8
    for i, col in enumerate(HEAT):
        c.add(f'<rect x="{lx + i*16:.1f}" y="{ly-7}" width="12" height="12" rx="2.6" fill="{col}"/>')
    c.text(lx + 5 * 16 + 4, ly + 4, "More", "sans", 11, C["muted"])
    return c.render()


ICONS = {
    "github": "M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.1.79-.25.79-.56v-2c-3.2.7-3.87-1.37-3.87-1.37-.52-1.33-1.28-1.69-1.28-1.69-1.04-.71.08-.7.08-.7 1.15.08 1.76 1.18 1.76 1.18 1.03 1.76 2.69 1.25 3.35.96.1-.75.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.69 0-1.26.45-2.28 1.18-3.09-.12-.29-.51-1.46.11-3.04 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.58.23 2.75.11 3.04.74.81 1.18 1.83 1.18 3.09 0 4.42-2.69 5.39-5.26 5.68.41.36.78 1.06.78 2.14v3.17c0 .31.21.67.8.56A11.5 11.5 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z",
    "linkedin": "M20.45 20.45h-3.56v-5.57c0-1.33-.03-3.04-1.85-3.04-1.86 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28ZM5.34 7.43a2.06 2.06 0 1 1 0-4.13 2.06 2.06 0 0 1 0 4.13ZM7.12 20.45H3.56V9h3.56v11.45ZM22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0Z",
    "email": "M2 4h20a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm0 2v.5l10 6.25L22 6.5V6H2Zm20 2.85-9.47 5.92a1 1 0 0 1-1.06 0L2 8.85V18h20V8.85Z",
}


def link_pill(kind, label):
    w = int(measure(label, "semi", 14) + 70)
    c = Card(w, 48, frame=False)
    c.add(f'<rect x="1" y="1" width="{w-2}" height="46" rx="23" fill="url(#bg)" stroke="{C["line"]}" stroke-opacity="0.45"/>')
    c.add(f'<g transform="translate(20 14) scale(0.83)" fill="{C["accent"]}"><path d="{ICONS[kind]}"/></g>')
    c.text(50, 29, label, "semi", 14, C["text"])
    return c.render()


# ----------------------------------------------------------------------------- README
def readme(ctx):
    L = CFG["links"]
    P = ctx["projects"]
    rows = []
    for i in range(0, len(P), 2):
        tds = "".join(f'<td width="50%"><a href="{esc(p["href"])}"><img src="./assets/projects/{p["slug"]}.svg" alt="{esc(p["title"])}: {esc(p["summary"])}" width="100%"/></a></td>'
                      for p in P[i:i + 2])
        rows.append(f"<tr>{tds}</tr>")

    details = []
    for p in P:
        links = []
        if p.get("link"): links.append(f'[Live site]({p["link"]})')
        if p.get("repo_url") or p.get("code"): links.append(f'[Code]({p.get("repo_url") or p["code"]})')
        bullets = "\n".join(f"- {b}" for b in p.get("bullets", [])) or f'- {p["summary"]}'
        meta = f'*{p["kind"]} · {", ".join(p["stack"])} · {p["period"]}*'
        details.append(f'#### {p["title"]}\n{meta}' + (f' · {" · ".join(links)}' if links else "") + f"\n\n{bullets}")

    facts = "\n".join(f"<tr><td><b>{esc(k)}</b></td><td>{esc(v)}</td></tr>" for k, v in CFG["facts"])
    live_facts = (f'<tr><td><b>On GitHub</b></td><td>{ctx["repos"]} public repos · {fmt(ctx["total"])} contributions this year · '
                  f'{ctx["followers"]} followers</td></tr>')

    edu = CFG["education"]
    edu_lines = "\n".join(f"- **{k}:** {v}" for k, v in edu["highlights"])
    vol = "\n\n".join(f'**{v["role"]}** · {v["org"]} · *{v["period"]}*  \n{v["detail"]}' for v in CFG.get("volunteering", []))

    pills = []
    if L.get("github"): pills.append(f'<a href="{L["github"]}"><img src="./assets/links/github.svg" alt="GitHub" height="48"/></a>')
    if L.get("linkedin"): pills.append(f'<a href="{L["linkedin"]}"><img src="./assets/links/linkedin.svg" alt="LinkedIn" height="48"/></a>')
    if L.get("email"): pills.append(f'<a href="mailto:{L["email"]}"><img src="./assets/links/email.svg" alt="Email" height="48"/></a>')
    pills_html = "&nbsp;\n  ".join(pills)

    return f'''<!-- Generated by scripts/generate_profile.py. Edit profile.config.json instead of this file. -->

<p align="center">
  <img src="./assets/header.svg" alt="{esc(CFG["name"])}, {esc(CFG["role"])} in {esc(CFG["location"])}" width="100%"/>
</p>

<p align="center">
  {pills_html}
</p>

<p align="center">
  <img src="./assets/terminal.svg" alt="{fmt(ctx["total"])} contributions in the last year" width="100%"/>
</p>

## About

{CFG["summary"]}

<sub>{CFG.get("summary_note", "")}</sub>

<table>
{facts}
{live_facts}
</table>

<p align="center">
  <img src="./assets/now.svg" alt="What I'm working on right now" width="100%"/>
</p>

## Projects

<table>
{chr(10).join(rows)}
</table>

<details>
<summary><b>Project details</b></summary>
<br/>

{chr(10).join(chr(10) + d + chr(10) for d in details)}
</details>

## Education

**{edu["degree"]}** · {edu["school"]} · *{edu["period"]}*

{edu_lines}

## Skills

<p align="center">
  <img src="./assets/skills.svg" alt="Skills: {esc(", ".join(s for _, g in CFG["skills"] for s in g))}" width="100%"/>
</p>

## Volunteering

{vol}

## On GitHub

<p align="center">
  <img src="./assets/stats.svg" alt="GitHub numbers for the last 12 months" width="100%"/>
</p>
<p align="center">
  <img src="./assets/trail.svg" alt="Contribution calendar for the last year" width="100%"/>
</p>

<p align="center"><sub>Busiest day: {ctx["best"][1]} contributions on {nice_date(ctx["best"][0])}</sub></p>

---

<p align="center">{CFG["closing"]}</p>

<p align="center">
  {pills_html}
</p>

<p align="center"><sub>Refreshed daily by GitHub Actions · last update {nice_date(TODAY)}</sub></p>
'''


# ----------------------------------------------------------------------------- main
def main():
    login = os.environ.get("GITHUB_LOGIN") or CFG["login"]
    if "--fixture" in sys.argv:
        u = json.loads(Path(sys.argv[sys.argv.index("--fixture") + 1]).read_text())
        avatar = None
    else:
        token = os.environ.get("GITHUB_TOKEN") or sys.exit("GITHUB_TOKEN is not set")
        u = github(login, token)
        avatar = avatar_uri(u.get("avatarUrl"))

    skip = {n.lower() for n in CFG.get("exclude_repos", [])} | {login.lower()}
    repos = [r for r in u["repositories"]["nodes"] if r["name"].lower() not in skip and not r.get("isArchived")]
    by_name = {r["name"].lower(): r for r in u["repositories"]["nodes"]}

    cc = u["contributionsCollection"]
    cal = cc["contributionCalendar"]
    days = [d for wk in cal["weeks"] for d in wk["contributionDays"]]
    current, longest, active, best = streaks(days)
    total = cal["totalContributions"]
    langs = languages(repos)
    stars = sum(r["stargazerCount"] for r in repos)
    latest = repos[0] if repos else None

    projects = []
    for p in CFG["projects"]:
        p = dict(p)
        repo = by_name.get((p.get("repo") or "").lower())
        if repo:
            p["repo_url"] = repo["url"]
            p["footer"] = f'★ {repo["stargazerCount"]}  ·  pushed {ago(repo["pushedAt"])}'
            p["cta"], p["href"] = "View code ↗", repo["url"]
        elif p.get("link"):
            p["footer"] = re.sub(r"^https?://|/$", "", p["link"])
            p["cta"], p["href"] = "Open site ↗", p["link"]
        else:
            p["footer"] = "Private repository · demo on request"
            p["cta"], p["href"] = "Ask me about it ↗", CFG["links"].get("linkedin") or CFG["links"]["github"]
        projects.append(p)

    now = CFG.get("now", {})
    streak_txt = f"{current}-day streak" if current else plural(active, "active day")
    status = f"→ {fmt(total)} contributions this year · {plural(u['repositories']['totalCount'], 'public repo')} · {streak_txt}"
    if current:
        streak_item = ("Contribution streak", plural(current, "day"), f"Longest {longest} · {active} active days this year", True)
    else:
        streak_item = ("Active this year", plural(active, "day"), f"Longest streak {plural(longest, 'day')}", True)
    cards = {
        "header.svg": header_card(u, avatar),
        "terminal.svg": terminal_card(status),
        "now.svg": now_card([
            ("Building", now.get("title", "—"), now.get("detail", ""), False),
            ("Latest push", latest["name"] if latest else "—", ago(latest["pushedAt"]) if latest else "", True),
            streak_item,
        ]),
        "skills.svg": skills_card(CFG["skills"], langs),
        "stats.svg": stats_card([
            (fmt(total), "Contributions"), (fmt(cc["totalCommitContributions"]), "Commits"),
            (fmt(cc["totalPullRequestContributions"]), "Pull requests"), (fmt(active), "Active days"),
            (fmt(stars), "Stars"), (fmt(u["followers"]["totalCount"]), "Followers")]),
        "trail.svg": trail_card(cal["weeks"], total, current, longest, active),
    }
    for i, p in enumerate(projects):
        cards[f"projects/{p['slug']}.svg"] = project_card(p, i)
    L = CFG["links"]
    if L.get("github"): cards["links/github.svg"] = link_pill("github", "GitHub")
    if L.get("linkedin"): cards["links/linkedin.svg"] = link_pill("linkedin", "LinkedIn")
    if L.get("email"): cards["links/email.svg"] = link_pill("email", L["email"])

    for name, svg in cards.items():
        path = ASSETS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg, encoding="utf-8")

    ctx = {"projects": projects, "repos": u["repositories"]["totalCount"], "total": total,
           "followers": u["followers"]["totalCount"], "best": best}
    (ROOT / "README.md").write_text(readme(ctx), encoding="utf-8")
    print(f"Wrote {len(cards)} cards · {total} contributions · streak {current}/{longest}")


if __name__ == "__main__":
    main()
