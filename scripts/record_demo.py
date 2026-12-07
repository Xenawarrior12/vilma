"""Records docs/demo.html as an MP4 video (1280x720).

    .venv/bin/python scripts/record_demo.py

Uses the installed Google Chrome (via Playwright) and ffmpeg from the imageio-ffmpeg package.
Output: docs/examples/vilma-demo.mp4
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "docs" / "demo.html"
OUT = ROOT / "docs" / "examples" / "vilma-demo.mp4"


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(tmp),
            record_video_size={"width": 1280, "height": 720},
        )
        page = ctx.new_page()
        page.goto(DEMO.as_uri() + "?rec=1")
        page.wait_for_function("window.demoDone === true", timeout=180_000, polling=500)
        video = page.video.path()
        ctx.close()
        browser.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(video),
         "-ss", "0.4",  # trims the blank first frame
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "slow",
         "-movflags", "+faststart", str(OUT)],
        check=True, capture_output=True,
    )
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Video saved to {OUT}")


if __name__ == "__main__":
    main()
