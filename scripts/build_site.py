"""Copy the finished site (web/) to docs/ so it can be hosted as a static page, e.g. GitHub Pages."""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
shutil.rmtree(ROOT / "docs", ignore_errors=True)
shutil.copytree(ROOT / "web", ROOT / "docs")
print("docs/ pripravene:", sum(f.stat().st_size for f in (ROOT / "docs").rglob("*") if f.is_file()) // 1024, "kB")
