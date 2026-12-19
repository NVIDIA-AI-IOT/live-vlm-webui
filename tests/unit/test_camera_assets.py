"""Keep the browser's cached camera controls in sync with the grid markup."""

import hashlib
import re
from pathlib import Path


def test_grid_asset_versions_match_contents():
    static = Path(__file__).resolve().parents[2] / "src/live_vlm_webui/static"
    html = (static / "multi-camera.html").read_text(encoding="utf-8")
    links = re.findall(r'(?:src|href)="/([^"?]+\.(?:css|js))(\?[^"]*)?"', html)
    grid_files = {name: query for name, query in links if not name.startswith("webui.")}
    assert "multi-camera.js" in grid_files
    assert "multi-camera.css" in grid_files
    for name, query in grid_files.items():
        content = (static / name).read_bytes().replace(b"\r\n", b"\n")
        version = hashlib.sha256(content).hexdigest()[:12]
        assert query == f"?v={version}", f"Update the grid link to /{name}?v={version}"
