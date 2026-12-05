"""Export the production React build and published API cutoffs to one offline HTML.

Run the frontend build first. From the repository root with API dependencies and
httpx installed, run:

    PYTHONPATH=apps/api:packages python scripts/export_offline_demo.py \
        --output /tmp/ArcticFlow-Demo.html

The exporter seeds a temporary SQLite database and captures the real FastAPI
responses for every published cutoff and point/cargo combination. Open the
result directly in a modern browser. Its calculations are fixed at export time.
"""

import argparse
import json
import mimetypes
import os
import re
from base64 import b64encode
from html import escape
from html.parser import HTMLParser
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "apps" / "web" / "dist"
CATALOG = ROOT / "data" / "synthetic" / "catalog.json"
TEMPLATE_TITLE = "ArcticFlow — офлайн-показ северного завоза"
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]+)"|'([^']+)'|([^\s)]+))\s*\)""")


class BuildAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.module = []
        self.styles = []
        self.icon = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "module" and "src" in attrs:
            self.module.append(attrs["src"])
        if tag == "link" and "href" in attrs:
            if attrs.get("rel") == "stylesheet":
                self.styles.append(attrs["href"])
            if attrs.get("rel") == "icon":
                self.icon = attrs["href"]

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def get_json(client, path, **params):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def capture():
    with TemporaryDirectory(prefix="arcticflow-offline-") as temp_dir:
        os.environ["ARCTICFLOW_SQLITE_PATH"] = str(Path(temp_dir) / "export.sqlite3")
        from arcticflow.api.main import app
        from arcticflow.db import engine
        from arcticflow.monitoring.catalog import scenarios
        from arcticflow.monitoring.seed import main as seed
        from fastapi.testclient import TestClient

        try:
            scenarios.metadata.create_all(engine)
            seed(CATALOG)
            with TestClient(app) as client:
                catalog = get_json(client, "/api/v1/scenarios")
                reports = {}
                for scenario in catalog:
                    scenario_id = scenario["id"]
                    base = f"/api/v1/scenarios/{quote(scenario_id, safe='')}"
                    for as_of in scenario["reference_cutoffs"]:
                        default = get_json(
                            client, f"{base}/snapshot", as_of=as_of,
                            point=scenario["default_point"], cargo=scenario["default_cargo"],
                        )
                        revision = default["revision"]
                        for point, cargo in product(default["points"], default["cargos"]):
                            filters = {"as_of": as_of, "point": point, "cargo": cargo, "revision": revision}
                            snapshot = get_json(client, f"{base}/snapshot", **filters)
                            evaluation = get_json(client, f"{base}/evaluation", **filters)
                            if snapshot["snapshot_id"] != evaluation["snapshot_id"]:
                                raise ValueError(f"Snapshot and evaluation differ for {scenario_id}, {filters}")
                            key = json.dumps([scenario_id, as_of, point, cargo], ensure_ascii=False,
                                             separators=(",", ":"))
                            reports[key] = {"snapshot": snapshot, "evaluation": evaluation}
        finally:
            engine.dispose()
    if not reports:
        raise ValueError("The published catalog contains no exportable cutoffs")
    return {"catalog": catalog, "reports": reports}


def asset_path(url: str, parent: Path = DIST) -> Path:
    path = (DIST / url.lstrip("/") if url.startswith("/") else parent / url).resolve()
    if not path.is_relative_to(DIST) or not path.is_file():
        raise ValueError(f"Expected a local build asset at {url}")
    return path


def uri(path: Path) -> str:
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return f"data:{mime};base64,{b64encode(path.read_bytes()).decode('ascii')}"


def inline_styles(path: Path) -> str:
    def embed(match):
        url = next(group for group in match.groups() if group is not None)
        if url.startswith(("data:", "#")):
            return match.group(0)
        return f'url("{uri(asset_path(url, path.parent))}")'

    return CSS_URL.sub(embed, path.read_text(encoding="utf-8"))


def render(data) -> str:
    assets = BuildAssets()
    assets.feed((DIST / "index.html").read_text(encoding="utf-8"))
    if len(assets.module) != 1 or not assets.styles or not assets.icon:
        raise ValueError("Expected a single production module, stylesheet and icon in the frontend build")
    app_js = asset_path(assets.module[0]).read_text(encoding="utf-8")
    app_js = re.sub(r"</script", lambda match: match.group(0).replace("/", r"\/"), app_js, flags=re.I)
    styles = "\n".join(inline_styles(asset_path(href)) for href in assets.styles)
    favicon = uri(asset_path(assets.icon))
    license_text = escape((DIST / "font-licenses" / "Inter-OFL.txt").read_text(encoding="utf-8"))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:; img-src data:">
<title>{TEMPLATE_TITLE}</title>
<link rel="icon" href="{favicon}">
<style>{styles}\n{OFFLINE_STYLES}</style>
</head>
<body>
<div class="offline-notice">Офлайн-показ · расчёты зафиксированы</div>
<div id="root"></div>
<noscript>Для просмотра карты, прогноза и плана включите JavaScript в браузере.</noscript>
<details class="offline-license"><summary>Лицензия шрифта Inter</summary><pre>{license_text}</pre></details>
<script id="offline-data" type="application/json">{payload}</script>
<script>{OFFLINE_FETCH}</script>
<script type="module">{app_js}</script>
</body>
</html>
"""


OFFLINE_STYLES = """
:root { --offline-height: 26px; --offline-scroll-gap: 14px; }
.offline-notice { position: sticky; top: 0; z-index: 6; height: var(--offline-height);
  display: grid; place-items: center; padding-inline: 8px;
  font-size: 12px; color: var(--blue-dark); background: var(--blue-soft); }
#root .topbar { top: var(--offline-height); }
#root .sidebar { top: calc(var(--topbar-height) + var(--offline-height)); }
#root .sidebar-footer { display: none; }
#root :is(#plan, #risk, #forecast, #recommendations, #history, #route-map, #main-content) {
  scroll-margin-top: calc(var(--topbar-height) + var(--offline-height) + var(--offline-scroll-gap));
}
@media (max-width: 900px) { :root { --offline-scroll-gap: 64px; } }
.offline-license { margin: 8px 16px 16px; font-size: 12px; color: var(--muted); }
.offline-license pre { white-space: pre-wrap; }
"""

OFFLINE_FETCH = r"""
(() => {
  const {catalog, reports} = JSON.parse(document.getElementById("offline-data").textContent);
  const origin = "https://arcticflow.invalid";
  const response = (body, status = 200) => new Response(JSON.stringify(body), {
    status, headers: {"content-type": "application/json"},
  });
  window.fetch = async (input, options) => {
    const signal = options?.signal ?? input.signal;
    if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
    const url = new URL(input instanceof Request ? input.url : input, origin);
    if (url.origin === origin) {
      if (url.pathname === "/api/v1/scenarios") return response(catalog);
      const match = /^\/api\/v1\/scenarios\/([^/]+)\/(snapshot|evaluation)$/.exec(url.pathname);
      if (match) {
        const key = JSON.stringify([decodeURIComponent(match[1]), ...
          ["as_of", "point", "cargo"].map(name => url.searchParams.get(name))]);
        const data = reports[key];
        const revision = url.searchParams.get("revision");
        if (data && (revision === null || revision === data.snapshot.revision)) {
          return response(data[match[2]]);
        }
      }
    }
    return response({detail: "scenario_data_unavailable_offline"}, 404);
  };

  // Some browsers forbid query changes in history for local files.
  if (location.protocol === "file:") {
    const replaceState = history.replaceState.bind(history);
    history.replaceState = (...args) => {
      try { replaceState(...args); }
      catch (error) { if (error.name !== "SecurityError") throw error; }
    };
  }
})();
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = capture()
    args.output.write_text(render(data), encoding="utf-8")
    print(f"{args.output.resolve()}: {len(data['catalog'])} сценария, {len(data['reports'])} срезов и фильтров")


if __name__ == "__main__":
    main()
