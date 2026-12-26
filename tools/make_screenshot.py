"""Render assets/screenshot.png: the GitHub page in Hermes Desktop with sample data (no real account), headless Edge.

Usage: python tools/make_screenshot.py
"""
import os, pathlib, subprocess, tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
EDGE = os.environ.get("EDGE", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
W, H = 1600, 900

ROWS = [
    ("Fix flaky upload test on Windows runners", [("PR", ""), ("CI failing", "red"), ("Changes requested", "red")], "acme/api · review requested · 2 min. ago"),
    ("Add dark mode toggle", [("PR", ""), ("CI passing", "green")], "you/dotfiles · you opened it · 14 min. ago"),
    ("Crash when the config file is empty", [("Issue", "")], "acme/cli · mentioned · new comment · 40 min. ago"),
    ("Bump the docs site to the new theme", [("PR", ""), ("CI running", "amber")], "acme/web · assigned · 1 hr. ago"),
    ("Support custom poll intervals", [("PR", ""), ("CI passing", "green"), ("Approved", "green")], "you/tooling · author · 3 hr. ago"),
]

def chip(label, tone):
    return f'<span class="chip {tone}">{label}</span>'

def review_buttons(meta):
    """The "Both buttons" setting: Review locally comes first on a repository you do not own, and posting says so."""
    local = '<span class="btn on">Review locally</span>'
    if meta.startswith("you/"):
        return f'<span class="btn on">Review as review-bot</span>{local}<span class="btn">Merge</span>'
    return f'{local}<span class="btn on">Post review as review-bot</span>'

rows = "".join(
    f'<div class="row"><div class="t"><span class="dot"></span>{t}</div>'
    f'<div class="m">{"".join(chip(*c) for c in chips)}<span class="meta">{meta}</span></div>'
    f'<div class="b"><span class="btn on">Open</span><span class="btn">Mark read</span><span class="btn">Done</span><span class="btn">Unsubscribe</span></div></div>'
    if ("PR", "") not in chips else
    f'<div class="row"><div class="t"><span class="dot"></span>{t}</div>'
    f'<div class="m">{"".join(chip(*c) for c in chips)}<span class="meta">{meta}</span></div>'
    f'<div class="b"><span class="btn on">Open</span><span class="btn">Hide</span><span class="btn">Mark read</span><span class="btn">Done</span><span class="btn">Unsubscribe</span></div>'
    f'<div class="b">{review_buttons(meta)}</div></div>'
    for t, chips, meta in ROWS)

HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{W}px;height:{H}px;background:#0d0d10;color:#e8e6ef;font-family:'Segoe UI Variable Text','Segoe UI',sans-serif;font-size:14px;display:flex}}
.side{{width:166px;border-right:1px solid #1e1e24;padding:22px 0 0 0}}
.brand{{font-family:Bahnschrift,'Segoe UI';font-weight:600;font-stretch:condensed;font-size:21px;padding:0 0 22px 10px}}
.nav div{{padding:9px 10px;font-size:15px;color:#d9d7e0}}
.nav hr{{border:0;border-top:1px solid #26262d;margin:10px 20px 10px 0}}
.nav .on{{background:#1c1c22;border-radius:8px;margin-right:12px;color:#fff;font-weight:600}}
.main{{flex:1;padding:0 270px 0 306px}}
.head{{display:flex;align-items:center;gap:12px;height:22px;margin-top:0}}
.head h1{{font-size:17px;font-weight:700}}
.sub{{color:#9a98a6;font-size:13.5px;flex:1}}
.seg{{display:flex;border:1px solid #26262d;border-radius:7px;overflow:hidden;font-size:12.5px;font-weight:600}}
.seg span{{padding:6px 18px;color:#bdbbc8}}.seg .on{{background:#0d0d10;color:#fff;border:1px solid #3a3a44;border-radius:6px}}
.ref{{color:#d6d4de;font-size:13px;margin-right:12px}}
.bar{{display:flex;justify-content:space-between;margin-top:16px}}
.tabs{{display:flex;background:#16161b;border-radius:7px;padding:3px;font-size:12.5px;font-weight:600}}
.tabs span{{padding:6px 15px;color:#b9b7c4}}.tabs .on{{background:#0d0d10;color:#fff;border-radius:6px;border:1px solid #2c2c34}}
.mark{{color:#b9b7c4;font-size:13px;font-weight:600;margin:16px 0 6px 10px}}
.row{{border-bottom:1px solid #1f1f26;padding:14px 0 14px 0}}
.t{{font-weight:700;font-size:14.5px;display:flex;align-items:center;gap:10px}}
.dot{{width:6px;height:6px;border-radius:50%;background:#e0569a;flex:none}}
.m{{margin:7px 0 0 16px;display:flex;gap:8px;align-items:center;font-size:13px}}
.chip{{background:#1c1c22;color:#c9c7d3;border-radius:4px;padding:2px 6px;font-weight:600}}
.chip.red{{color:#ff6b5b}}.chip.green{{color:#3fcf6a}}.chip.amber{{color:#f0a020}}
.meta{{color:#9a98a6}}
.b{{margin:9px 0 0 16px;display:flex;gap:6px;font-size:13px;font-weight:600}}
.btn{{padding:4px 10px;color:#c9c7d3}}.btn.on{{border:1px solid #34343d;border-radius:5px;color:#fff}}
.foot{{color:#8d8b98;font-size:12px;margin-top:22px}}
</style></head><body>
<div class="side"><div class="brand">Hermes Agent</div><div class="nav">
<div>Chats</div><div>Agents</div><div>Connections</div><div>Hermes Market</div><div>Library</div><div>Routines</div><hr>
<div>Kanban</div><div>Advanced Inbox 2</div><div class="on">GitHub 5</div></div></div>
<div class="main" style="padding:10px 40px 0 300px">
<div class="head"><h1>GitHub</h1><span class="sub">@you · 5 unread · checked 20 sec. ago</span><span class="ref">Refresh</span>
<div class="seg"><span class="on">Unread</span><span>All</span></div></div>
<div class="bar"><div class="tabs"><span class="on">All 5</span><span>Comments 1</span><span>Issues 1</span><span>PRs CI failing 1</span><span>PRs CI green 2</span><span>PRs waiting 4</span></div></div>
<div class="mark">All repositories &#9662; &nbsp;&nbsp;&nbsp; Hide all shown &nbsp;&nbsp;&nbsp; Mark all read</div>
<div class="foot" style="margin:0 0 0 10px">2 hidden. Switch to All to see and unhide them; hiding only changes this local mirror.</div>{rows}
<div class="foot">GitHub has no webhook for notifications, so the gateway checks every 60s or so. Read, Done and Unsubscribe change your inbox on github.com too.</div>
</div></body></html>"""

html = pathlib.Path(tempfile.mkdtemp(prefix="shot-")) / "page.html"
html.write_text(HTML, encoding="utf-8")
dest = REPO / "assets" / "screenshot.png"
subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                f"--screenshot={dest}", f"--window-size={W},{H}", html.as_uri()], check=True,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(dest)
