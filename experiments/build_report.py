"""Fill report/template.html with out/summary.json and copy the media next to it."""

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
summary = json.loads((HERE / "out" / "summary.json").read_text(encoding="utf-8"))
data = json.dumps(summary, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
html = (HERE / "report" / "template.html").read_text(encoding="utf-8").replace("__DATA__", data)
(HERE / "report" / "index.html").write_text(html, encoding="utf-8")
for f in ("e2_shield.mp4", "e2_shield_still.png"):
    shutil.copy(HERE / "out" / f, HERE / "report" / f)
print("wrote", HERE / "report" / "index.html", len(html), "bytes")
