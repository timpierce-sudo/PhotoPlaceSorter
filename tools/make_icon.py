"""Write assets/icon.ico (for the Windows .exe) from placesorter/icon.py.

    .venv/bin/python tools/make_icon.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placesorter.icon import ICO_SIZES, draw_icon, save_ico  # noqa: E402

if __name__ == "__main__":
    out = ROOT / "assets" / "icon.ico"
    out.parent.mkdir(exist_ok=True)
    save_ico(out)
    draw_icon(256).save(ROOT / "assets" / "icon.png")
    print(f"{out.relative_to(ROOT)}: {', '.join(f'{s}px' for s in ICO_SIZES)}")
