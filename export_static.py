from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import quote
import app
from review_20261221 import annotate, project_page, reviewed_export


SITE_DIR = Path(__file__).resolve().parent / "site"
BASE_PATH = "/UK-Inventory"


def static_html(body: bytes) -> bytes:
    text = body.decode("utf-8")
    text = text.replace('href="/', f'href="{BASE_PATH}/')
    text = text.replace('action="/', f'action="{BASE_PATH}/')
    return text.encode("utf-8")


def write_page(relative_path: str, body: bytes) -> None:
    target = SITE_DIR / relative_path / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(static_html(body))


def write_project_page(project_name: str, body: bytes) -> None:
    try:
        write_page(f"project/{project_name}", body)
    except OSError:
        pass
    encoded_path = f"project/{quote(project_name, safe='')}"
    if encoded_path != f"project/{project_name}":
        write_page(encoded_path, body)


def main() -> None:
    if SITE_DIR.exists():
        shutil.rmtree(SITE_DIR)
    SITE_DIR.mkdir(parents=True)

    # Only explicitly published price-list originals are stored here. Keep
    # team-only Drive files private while serving approved public downloads.
    price_assets = Path(__file__).resolve().parent / "public_pricelists"
    if price_assets.exists():
        shutil.copytree(price_assets, SITE_DIR / "pricelists")

    # Verified Savills snapshots are now stored in the published database and
    # Drive state. Render them directly so builds preserve their download links.
    with reviewed_export(app) as notices:
        render_site(notices)


def render_site(notices):
    data = app.build_data()
    annotate(data, notices)
    write_page("", app.render_dashboard(data))
    write_page("projects", app.render_projects(data, {}))
    write_page("units", app.render_units(data, {}))
    write_page("updates", app.render_updates(data))
    write_page("unit-changes", app.render_unit_changes(data, {}))

    snapshots = {version: [] for _, version in notices.values()}
    for row in app.current_units():
        if row["version_id"] in snapshots:
            snapshots[row["version_id"]].append(row)
    for project in data["projects"]:
        name = project["name"]
        body = app.render_project(data, name)
        if name in notices:
            body = project_page(body, name, snapshots[notices[name][1]])
        write_project_page(name, body)
        if name == "W2 - The Newton":
            write_project_page("SW8 - The Newton", app.render_project(data, name))

    (SITE_DIR / ".nojekyll").write_text("", encoding="utf-8")


if __name__ == "__main__":
    main()
