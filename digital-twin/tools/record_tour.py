"""Record the twin viewer's camera tour to MP4, frame by frame.

    record_tour.py OUT.mp4 SECONDS [--size 1920x1080] [--fps 30] [--geom geometry-28r]
                   [--note "caption"] [--http 18080] [--ws 18765]

Needs a running `dthall viewer --no-browser` and Playwright Chromium. Headless
WebGL (SwiftShader) renders at a few fps, so the page runs in `?capture=1`: the
recorder advances the camera path and the airflow particles by exactly 1/fps per
frame and screenshots each one, which gives a smooth video at any render speed.
Telemetry still arrives in wall time, so run the twin at a low --speed.
"""
import argparse
import io
import asyncio
import subprocess
import time
import urllib.parse

from PIL import Image
from playwright.async_api import async_playwright


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("seconds", type=float, nargs="?", default=0.0,
                    help="length; default: the page's own shot list (window.tourSeconds)")
    ap.add_argument("--look", default="bright")
    ap.add_argument("--flow", default="cfd", help="cfd: particles on CFD streamlines; route: drawn routes")
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--geom", default="geometry-28r")
    ap.add_argument("--note", default="")
    ap.add_argument("--http", type=int, default=18080)
    ap.add_argument("--ws", type=int, default=18765)
    return ap.parse_args()


async def main(a):
    w, h = (int(v) for v in a.size.split("x"))
    q = dict(ws=f"ws://127.0.0.1:{a.ws}/ws", geom=a.geom, tour=str(a.seconds or 1), capture="1", look=a.look, flow=a.flow)
    if a.note:
        q["note"] = a.note
    url = f"http://127.0.0.1:{a.http}/index.html?" + urllib.parse.urlencode(q)
    ff = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(a.fps), "-i", "-",
         "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", a.out],
        stdin=subprocess.PIPE,
    )
    async with async_playwright() as p:
        b = await p.chromium.launch(
            args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        pg = await b.new_page(viewport={"width": w, "height": h})
        await pg.goto(url)
        await pg.wait_for_function("window.captureReady === true", timeout=120000)
        await pg.wait_for_function(
            "document.getElementById('v-why').textContent !== 'connecting'", timeout=60000)
        for _ in range(90):  # let the particles fill their routes before frame 0
            await pg.evaluate(f"renderFrame(0, {1 / a.fps})")
        secs = a.seconds or await pg.evaluate("window.tourSeconds")
        n = int(secs * a.fps) + 1
        t0 = time.time()
        for i in range(n):
            await pg.evaluate(f"renderFrame({i / a.fps}, {1 / a.fps})")
            shot = await pg.screenshot(type="png", timeout=180000)
            blend = await pg.evaluate("window.tourBlend || 0")
            if 0 < blend < 1:   # cross-dissolve to the next shot's section
                await pg.evaluate(f"renderFrame({i / a.fps}, 0, 'B')")
                other = await pg.screenshot(type="png", timeout=180000)
                img = Image.blend(Image.open(io.BytesIO(shot)).convert("RGB"),
                                  Image.open(io.BytesIO(other)).convert("RGB"), blend)
            else:
                img = Image.open(io.BytesIO(shot)).convert("RGB")
            buf = io.BytesIO(); img.save(buf, "JPEG", quality=92)
            ff.stdin.write(buf.getvalue())
            if i % 150 == 0:
                print(f"frame {i}/{n}  {time.time() - t0:.0f} s", flush=True)
        await b.close()
    ff.stdin.close()
    ff.wait()
    print("wrote", a.out)


if __name__ == "__main__":
    asyncio.run(main(args()))
