"""film.html -> parrot-film.mp4, frame by frame.   python3 render.py out.mp4   (needs playwright, Chrome and ffmpeg)"""
import subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright
out = Path(sys.argv[1]); tmp = out.with_name("part-" + out.name)
ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", "30", "-i", "-", "-c:v", "libx264", "-crf", "20", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)], stdin=subprocess.PIPE)
with sync_playwright() as p:
    g = p.chromium.launch(executable_path="/usr/bin/google-chrome").new_page(viewport=dict(width=1920, height=1080)); g.goto((Path(__file__).resolve().parent / "film.html").as_uri() + "#x")
    g.evaluate("Promise.all([400,600,800].map(w=>document.fonts.load(w+' 40px SG')))")
    for i in range(int(g.evaluate("TOTAL") * 30)): g.evaluate(f"void draw({i / 30})"); ff.stdin.write(g.screenshot(type="jpeg", quality=92))
ff.stdin.close(); assert ff.wait() == 0; tmp.rename(out)
