"""Export docs/final as one PDF with pandoc and a Chromium browser.

Diagrams are drawn by Mermaid when `--mermaid` names a local copy of mermaid.min.js (`npm pack mermaid`
has it in dist/); without it their source text is shown.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FINAL = ROOT / "docs" / "final"
STYLE = """<style>
@page { size: A4 landscape; margin: 14mm }
body { font: 10pt/1.45 sans-serif; max-width: none; color: #191919 }
h1 { page-break-before: always; font-size: 20pt } h1:first-of-type { page-break-before: avoid }
table { border-collapse: collapse; width: 100%; font-size: 8pt; margin: 8px 0 }
th, td { border-bottom: 1px solid #ddd; padding: 3px 6px; text-align: left; vertical-align: top;
  overflow-wrap: anywhere }
tr { page-break-inside: avoid } img { max-width: 80%; display: block } pre { white-space: pre-wrap }
.mermaid svg { max-height: 150mm }
</style>"""


def combined() -> str:
    """Join the documents in reading order; links between them become plain text."""
    parts = []
    for path in [FINAL / "INDEX.md", *sorted(FINAL.glob("[0-9]*.md"))]:
        text = re.sub(r"(?<!!)\[([^\]]+)\]\((?!https?:)[^)]*\)", r"\1", path.read_text())
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        parts.append(text.replace("](../../results/", f"]({(ROOT / 'results').as_uri()}/"))
    return "\n\n".join(parts)


def main() -> int:
    """Write docs/final/netsec_documentation.pdf."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mermaid", type=Path)
    parser.add_argument("--browser", default=shutil.which("google-chrome") or shutil.which("chromium") or "")
    args = parser.parse_args()
    if not shutil.which("pandoc") or not args.browser:
        print("pandoc and a Chromium browser are needed; no PDF was produced")
        return 1
    target = FINAL / "netsec_documentation.pdf"
    with tempfile.TemporaryDirectory() as folder:
        source, page, header = (Path(folder) / name for name in ("all.md", "all.html", "header.html"))
        source.write_text(combined())
        script = ""
        if args.mermaid:
            script = (f'<script src="{args.mermaid.resolve().as_uri()}"></script><script>'
                      "mermaid.initialize({startOnLoad: false}); window.addEventListener('load', () => { "
                      "document.querySelectorAll('pre.mermaid').forEach(p => p.textContent = p.textContent);"
                      "mermaid.run(); });</script>")
        header.write_text(STYLE + script)
        subprocess.run(["pandoc", source, "-f", "gfm", "-t", "html5", "-s", "--metadata",
                        "title=Key rotation benchmark", "-H", header, "-o", page], check=True)
        subprocess.run([args.browser, "--headless", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                        "--virtual-time-budget=20000", f"--print-to-pdf={target}", page.as_uri()],
                       check=True, capture_output=True)
    print(f"wrote {target.relative_to(ROOT)} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
