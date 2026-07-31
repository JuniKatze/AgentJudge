"""Extract Mermaid blocks from documentation Markdown and render them to PNG."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
RENDER_DIR = DOCS / "rendered"
MMDC = ROOT / "node_modules" / ".bin" / "mmdc"


def collect_diagrams():
    """Scan docs/*.md and return {file_stem: [(name, mermaid_block), ...]}."""
    diagrams = {}

    for md_file in sorted(DOCS.glob("*.md")):
        content = md_file.read_text(encoding="utf-8")
        blocks = re.findall(r'```mermaid\n(.*?)```', content, re.DOTALL)
        sections = re.split(r'```mermaid\n.*?```', content, flags=re.DOTALL)

        diagrams[md_file.stem] = []
        for i, block in enumerate(blocks):
            name = f"diagram_{i+1}"
            if i < len(sections):
                headings = re.findall(r'^##\s+(.+)$', sections[i], re.MULTILINE)
                if headings:
                    name = headings[-1].strip().replace(" ", "_").replace("/", "-")[:60]
            diagrams[md_file.stem].append((name, block.strip()))

    return diagrams


def render(mmd_path: Path, png_path: Path, root: Path) -> bool:
    """Render a single .mmd file to PNG. Returns True on success."""
    try:
        result = subprocess.run(
            [str(MMDC), "-i", str(mmd_path), "-o", str(png_path),
             "-w", "1920", "-H", "1080", "-b", "white", "-s", "2"],
            capture_output=True, text=True, timeout=120, cwd=str(root),
        )
        if result.returncode != 0:
            print(f"  ERROR: {result.stderr[:200]}")
            result2 = subprocess.run(
                [str(MMDC), "-i", str(mmd_path), "-o", str(png_path)],
                capture_output=True, text=True, timeout=120, cwd=str(root),
            )
            if result2.returncode != 0:
                print(f"  FAILED: {result2.stderr[:200]}")
                return False
            size = png_path.stat().st_size if png_path.exists() else 0
            print(f"  OK fallback ({size} bytes)")
            return True
        size = png_path.stat().st_size if png_path.exists() else 0
        print(f"  OK ({size} bytes)")
        return True
    except subprocess.TimeoutExpired:
        print("  TIMEOUT")
        return False
    except Exception as e:  # noqa: BLE001
        print(f"  ERROR: {e}")
        return False


def main():
    RENDER_DIR.mkdir(exist_ok=True)
    diagrams = collect_diagrams()

    total = sum(len(v) for v in diagrams.values())
    print(f"Found {total} Mermaid diagrams across {len(diagrams)} files")

    for prefix, items in diagrams.items():
        for name, content in items:
            safe_name = re.sub(r'[^\w\-]', '_', name)[:80]
            mmd_path = RENDER_DIR / f"{prefix}__{safe_name}.mmd"
            mmd_path.write_text(content, encoding="utf-8")

            png_path = RENDER_DIR / f"{prefix}__{safe_name}.png"
            print(f"Rendering: {mmd_path.name} → {png_path.name}")
            render(mmd_path, png_path, ROOT)
            mmd_path.unlink(missing_ok=True)

    print(f"\nDone! Rendered images in: {RENDER_DIR}")


if __name__ == "__main__":
    main()
