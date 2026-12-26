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
    # Translate internal audit markers only after all stock filters have run.
    for phrase, display in (
        ("移出库存／待核实", "移出本期清单"),
        ("未列出的旧房源状态待核实", "未列出的旧房源不作推荐"),
        ("未列出的旧房源待核实", "未列出的旧房源不作推荐"),
        ("保留原文并待核实", "仅保留原文供查阅"),
        ("价格和库存待核实", "价格面询"),
        ("供应待核", "请询最新房源"),
        ("面积待核实", "面积以合同附图为准"),
        ("面积待核", "面积以合同附图为准"),
        ("待核实", "请联系顾问确认"),
        ("待核", "请联系顾问确认"),
    ):
        text = text.replace(phrase, display)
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



def prepare_inventory_bundle() -> None:
    """Load the verified binary bundle only over its exact prior database."""
    import gzip, hashlib, json, sqlite3
    root = Path(__file__).resolve().parent
    manifest_path = root / "inventory_bundle.json"
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    database = root / "inventory_units.sqlite"
    existing = hashlib.sha256(database.read_bytes()).hexdigest() if database.exists() else ""
    if existing == manifest["database_sha256"]:
        return
    if existing and existing != manifest["base_database_sha256"]:
        return  # A later ordinary database publication takes precedence.
    compressed = (root / manifest["compressed_file"]).read_bytes()
    if hashlib.sha256(compressed).hexdigest() != manifest["compressed_sha256"]:
        raise ValueError("Inventory bundle checksum mismatch")
    content = gzip.decompress(compressed)
    if len(content) != manifest["database_bytes"] or hashlib.sha256(content).hexdigest() != manifest["database_sha256"]:
        raise ValueError("Inventory database checksum mismatch")
    pending = root / "inventory_units.bundled.sqlite"
    pending.write_bytes(content)
    conn = sqlite3.connect(pending)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Invalid inventory database")
    finally:
        conn.close()
    pending.replace(database)


def prepare_public_price_update() -> None:
    """Apply only the explicitly approved public price/document patch."""
    import json, hashlib
    root = Path(__file__).resolve().parent
    patch_file = root / "public_price_updates" / "alice_20261225.json"
    patch = json.loads(patch_file.read_text(encoding="utf-8"))
    state_file = root / "drive_state.json"
    if hashlib.sha256(state_file.read_bytes()).hexdigest() != patch["base_catalog_sha256"]:
        return  # Do not restore this batch's old links over a later publication.
    state = json.loads(state_file.read_text(encoding="utf-8"))
    for name, update in patch["projects"].items():
        project = state["projects"][name]
        archive_names = set(update["archive_names"])
        new_names = {item["file"] for item in update["latest_files"]}
        current = project.get("latest_files", [])
        old = project.setdefault("old_files", [])
        for item in current:
            if item["file"] in archive_names and not any(x.get("file") == item["file"] for x in old):
                old.append(item)
        project["latest_files"] = [item for item in current if item["file"] not in archive_names | new_names] + update["latest_files"]
        if update.get("public_notice"):
            project["public_notice"] = update["public_notice"]
    state["published_at"] = patch["published_at"]
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    prepare_inventory_bundle()
    prepare_public_price_update()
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

    snapshots = {version: [] for _, versions in notices.values() for version in versions}
    for row in app.current_units():
        if row["version_id"] in snapshots:
            snapshots[row["version_id"]].append(row)
    for project in data["projects"]:
        name = project["name"]
        body = app.render_project(data, name)
        if name in notices:
            body = project_page(body, name, [r for version in notices[name][1] for r in snapshots[version]])
        write_project_page(name, body)
        if name == "W2 - The Newton":
            write_project_page("SW8 - The Newton", app.render_project(data, name))

    (SITE_DIR / ".nojekyll").write_text("", encoding="utf-8")


if __name__ == "__main__":
    main()
