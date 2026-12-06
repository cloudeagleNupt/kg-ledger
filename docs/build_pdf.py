"""One-command PDF report build: appendix injection + headless Chrome print.

    python docs/build_pdf.py

Notes: prints to a temp ASCII filename then replaces the target — headless
Edge/Chrome can silently refuse to overwrite an existing PDF or conflict with
a running browser instance; a separate --user-data-dir avoids that.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
TARGET = DOCS / "AML系统测试报告.pdf"
TMP_PDF = DOCS / "_report_tmp.pdf"
PROFILE = ROOT / ".chrome-headless"

CHROME_CANDIDATES = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
]


def main() -> None:
    sys.path.insert(0, str(DOCS))
    import gen_appendix
    gen_appendix.main()  # refresh appendixes from latest outputs/*.json

    browser = next((p for p in CHROME_CANDIDATES if p.is_file()), None)
    if browser is None:
        raise SystemExit("未找到 Chrome/Edge，无法打印 PDF")
    if TMP_PDF.exists():
        TMP_PDF.unlink()
    subprocess.run([
        str(browser), "--headless", "--disable-gpu", "--no-first-run",
        f"--user-data-dir={PROFILE}",
        "--no-pdf-header-footer",
        f"--print-to-pdf={TMP_PDF}",
        str(DOCS / "test-report.html"),
    ], check=True)
    if not TMP_PDF.is_file() or TMP_PDF.stat().st_size < 10_000:
        raise SystemExit("PDF 生成失败（输出缺失或过小）")
    try:
        TMP_PDF.replace(TARGET)
        print(f"OK: {TARGET} ({TARGET.stat().st_size:,} bytes)")
    except PermissionError:
        fallback = DOCS / "AML系统测试报告-新版.pdf"
        TMP_PDF.replace(fallback)
        print(f"目标文件被占用（可能在阅读器中打开着），已输出到: {fallback}\n"
              f"关闭阅读器后重跑 python docs/build_pdf.py 即可写回原文件名。")


if __name__ == "__main__":
    main()
