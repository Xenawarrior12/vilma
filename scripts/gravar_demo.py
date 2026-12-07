"""Grava docs/demo.html como vídeo MP4 (1280x720).

    .venv/bin/python scripts/gravar_demo.py

Usa o Google Chrome instalado (via Playwright) e o ffmpeg do pacote imageio-ffmpeg.
Saída: docs/exemplos/vilma-demo.mp4
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

RAIZ = Path(__file__).resolve().parents[1]
DEMO = RAIZ / "docs" / "demo.html"
SAIDA = RAIZ / "docs" / "exemplos" / "vilma-demo.mp4"


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    with sync_playwright() as p:
        nav = p.chromium.launch(channel="chrome", headless=True)
        ctx = nav.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(tmp),
            record_video_size={"width": 1280, "height": 720},
        )
        pagina = ctx.new_page()
        pagina.goto(DEMO.as_uri() + "?rec=1")
        pagina.wait_for_function("window.demoDone === true", timeout=180_000, polling=500)
        video = pagina.video.path()
        ctx.close()
        nav.close()

    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(video),
         "-ss", "0.4",  # corta o quadro branco inicial
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "slow",
         "-movflags", "+faststart", str(SAIDA)],
        check=True, capture_output=True,
    )
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Vídeo salvo em {SAIDA}")


if __name__ == "__main__":
    main()
