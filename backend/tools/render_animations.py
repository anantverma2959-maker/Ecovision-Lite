"""Render the optional Manim animations (see backend/manim_scenes.py).

Usage, from the project root:

    python -m backend.tools.render_animations                 # all scenes, 720p
    python -m backend.tools.render_animations AqiTrendScene   # one scene
    python -m backend.tools.render_animations --quality l     # fast 480p draft

Requires Manim (and ffmpeg + cairo/pango on the system):

    pip install manim

Renders are written to media/videos/ by Manim. The API and tests never
require Manim — this tool fails with a clear message when it is missing.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCENES_FILE = PROJECT_ROOT / "backend" / "manim_scenes.py"
DEFAULT_SCENES = ["AqiTrendScene", "LocationComparisonScene"]
QUALITY = {"l": "-ql", "m": "-qm", "h": "-qh"}
INSTALL_HINT = (
    "Manim is not installed in this environment.\n"
    "Install it with:  pip install manim\n"
    "(system deps on Arch: sudo pacman -S ffmpeg cairo pango pkgconf)"
)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    quality = "-qm"
    first = argv[0] if argv else ""
    if first in QUALITY:  # l | m | h
        quality = QUALITY[argv.pop(0)]
    elif first in {"-ql", "-qm", "-qh"}:  # already in manim style
        quality = argv.pop(0)
    elif first == "--quality" and len(argv) >= 2:
        quality = QUALITY.get(argv[1], "-qm")
        argv = argv[2:]

    scenes = argv or DEFAULT_SCENES

    try:
        import manim  # noqa: F401
    except ImportError:
        print(INSTALL_HINT, file=sys.stderr)
        return 1

    if shutil.which("ffmpeg") is None:
        print(
            "ffmpeg was not found on PATH — Manim needs it to encode videos.\n"
            "Install it with:  sudo pacman -S ffmpeg",
            file=sys.stderr,
        )
        return 1

    command = [
        sys.executable,
        "-m",
        "manim",
        "render",
        quality,
        str(SCENES_FILE),
        *scenes,
    ]
    print("Running:", " ".join(command))
    return subprocess.call(command, cwd=PROJECT_ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
