"""Build a clean Python wheel containing the already-built, same-origin website."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--outdir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    static = root / "src/media_platform/web_static"
    if not (static / "index.html").is_file():
        raise SystemExit(
            "Build the website first: npm ci --prefix frontend; npm run build --prefix frontend"
        )
    references = re.findall(r'(?:src|href)="(/assets/[^"?]+)"', (static / "index.html").read_text())
    if not references or any(not (static / path.lstrip("/")).is_file() for path in references):
        raise SystemExit("Website build is incomplete; rebuild it before packaging.")
    output = args.outdir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="media-platform-wheel-") as directory:
        work = Path(directory)
        for name in ("pyproject.toml", "README.md"):
            shutil.copy2(root / name, work / name)
        shutil.copytree(
            root / "src/media_platform",
            work / "src/media_platform",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        subprocess.run(
            [sys.executable, "-m", "build", "--wheel", "--outdir", str(output), str(work)],
            check=True,
        )
    wheel = max(output.glob("media_platform-*.whl"), key=lambda path: path.stat().st_mtime)
    with zipfile.ZipFile(wheel) as archive:
        assert (
            archive.read("media_platform/web_static/index.html")
            == (static / "index.html").read_bytes()
        )
        for path in references:
            assert (
                archive.read("media_platform/web_static" + path)
                == (static / path.lstrip("/")).read_bytes()
            )
    print(json.dumps({"wheel": str(wheel), "website_assets_verified": len(references)}))


if __name__ == "__main__":
    main()
