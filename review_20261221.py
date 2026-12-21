"""Apply the 21 Dec agency review to an isolated export database only."""
from contextlib import contextmanager
from functools import partial
import gc
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import unit_change_engine as engine

STAMP = "2026-12-21T00:00:00"
BATCH = Path(__file__).with_suffix(".json")


def apply_review(db):
    notices = {}
    for base_id, item in json.loads(BATCH.read_text(encoding="utf-8")).items():
        project = item["project"]
        old = engine.latest_version(project, path=db)
        # Later imports take precedence. Never reapply to a different snapshot.
        if not old or old["id"] != int(base_id):
            continue
        records = {r["unit"]: r for r in engine.snapshots_for_version(old["id"], db)}
        if item.get("replace_truncated"):
            records.clear()
        for unit, patch in item["changes"].items():
            records.setdefault(unit, {"unit": unit}).update(patch)
        keys = [engine.normalize_unit(u) for u in records]
        if len(set(keys)) != len(keys):
            raise ValueError(f"Duplicate unit in {project}")
        new_id = engine.insert_version(project, item["source"], "", item["label"],
                                       list(records.values()), "Agency review 2026-12-21", path=db)
        # Repaired identifiers and withheld stock are not sales, releases or price drops.
        if not item.get("pending"):
            new = {"id": new_id, "source_file": item["source"]}
            events = engine.compare_versions(project, old, new, db)
            engine.store_events([e for e in events if e["unit"] in records
                                 and "待核实" not in e["new_status"]], db)
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE pricelist_versions SET extracted_at=? WHERE id=?", (STAMP, new_id))
            conn.execute("UPDATE unit_change_events SET created_at=? WHERE new_version_id=?", (STAMP, new_id))
            for prior in item.get("supersedes", []):
                # Combined Richmond Square list replaces only the old May phase files.
                conn.execute("""UPDATE pricelist_versions SET distribution_scope='SUPERSEDED'
                    WHERE project_name=(SELECT project_name FROM pricelist_versions WHERE id=?)
                    AND project_name LIKE 'TW9 - Richmond Square · %' AND id<=?
                    AND distribution_scope='STANDARD'""", (prior, prior))
        key = project.split(" · ")[0]
        versions = notices.setdefault(key, (item["notice"], []))[1]
        versions.append(new_id)
    return notices


def reviewed_catalog(state, notices):
    """Only add missing public metadata. Do not publish new private document links."""
    projects = state["projects"]
    for name, date, modified, filename in [
        ("SW8 - DAMAC Tower Nine Elms", "2026-09-01", "2026-09-02T06:00:25.662Z",
         "DAMAC TOWER NINE ELMS LONDON_Availability.pdf"),
        ("SE1 - The Edit", "2026-10-13", "2026-10-14T01:08:46.953Z", "The Edit Price List 13.10.pdf"),
    ]:
        if name not in notices:
            continue
        project = projects.setdefault(name, {"city": "London", "developer": "DAMAC"} if name.startswith("SW8") else {})
        existing = project.get("latest_files", [])
        if existing and (len(existing) != 1 or existing[0].get("file") != "The Edit Price List - 17.08.2026.pdf"):
            continue
        project.setdefault("old_files", []).extend(existing)
        project["latest_files"] = [{"file": filename, "price_date": date, "modified_at": modified}]
    return state


@contextmanager
def reviewed_export(app):
    originals = {k: getattr(app, k) for k in ("current_units", "recent_events", "version_summary")}
    with TemporaryDirectory() as td:
        db = Path(td) / "review.sqlite"
        shutil.copyfile(app.UNIT_DB_PATH, db)
        notices = apply_review(db)
        reader = app.read_drive_state
        try:
            app.read_drive_state = lambda: reviewed_catalog(reader(), notices)
            for key, fn in originals.items():
                setattr(app, key, partial(fn, path=db))
            yield notices
        finally:
            app.read_drive_state = reader
            for key, fn in originals.items():
                setattr(app, key, fn)
            # Release SQLite handles held by the readers before Windows unlinks the file.
            gc.collect()


def annotate(data, notices):
    for project in data["projects"]:
        if project["name"] in notices:
            note = "2026-12-21 核对 · " + notices[project["name"]][0]
            note += " 价单报价仅供参考，实时房态及售价请另询。"
            project["public_notice"] = " ".join(filter(None, [note, project.get("public_notice")]))


def project_page(body, name, rows):
    """Display the reconciled snapshot separately from archived Drive originals."""
    from html import escape

    if not rows:
        return body

    sources = json.loads(BATCH.read_text(encoding="utf-8"))
    info = next(x for x in sources.values() if x["project"].split(" · ")[0] == name)
    guide = info.get("guide")
    only = info.get("price_only")

    def cell(value):
        return '<td>' + escape(str(value if value is not None and value != "" else "—")) + '</td>'

    def unit_row(row):
        kind = row["availability"]
        label = {"available": "价单列价", "reserved": "已预订", "sold": "已售"}.get(kind, row["status"])
        if "待核实" in label:
            label = "本期未列入推荐"
        if only and kind == "available":
            label = "仅价单列价" if row["unit"].split("/")[-1] in only else "同号同价挂牌"
        amount = row["price_number"] if kind == "available" else None
        cells = [row["unit"], row["bedroom"], row["floor"], f'{row["area_sqft"]:g}' if row["area_sqft"] else "",
                 f"£{amount:,.0f}" if amount else "", label]
        return "<tr>" + "".join(cell(x) for x in cells) + "</tr>"

    rows = sorted(rows, key=lambda r: (r["availability"] != "available", r["price_number"] or 0, r["unit"]))
    head = "<tr><th>房号</th><th>卧室</th><th>楼层</th><th>室内 ft²</th><th>价单售价</th><th>状态</th></tr>"
    table = ('<section id="review-20261221"><h2>房源核对 · 2026-12-21</h2>'
             '<div style="overflow-x:auto"><table><thead>' + head + '</thead><tbody>'
             + "".join(unit_row(row) for row in rows) + '</tbody></table></div></section>')
    if info.get("enquire"):
        table = '<section id="review-20261221"><h2>价格面询</h2><p>请联系顾问获取可售房号与最新售价。</p></section>'
    if guide:
        link = escape(info["guide_url"], quote=True)
        lines = "".join("<tr>" + cell(bed) + cell(f"£{price:,} 起") + "</tr>" for bed, price in guide)
        table = ('<section id="review-20261221"><h2>户型参考起价 · 2026-12-21</h2>'
                 '<table><thead><tr><th>户型</th><th>官网起价</th></tr></thead><tbody>'
                 + lines + '</tbody></table><p><a href="' + link + '" rel="noreferrer" target="_blank">'
                 '查看开发商官网</a> · 具体房号、家具及成交条件请另询。</p></section>')
        if info.get("reference"):
            table = table.replace("户型参考起价", "参考报价").replace("官网起价", "参考报价").replace("查看开发商官网", "查看报价来源")
            if info["guide"][0][0] in ("1房带书房", "3房"):
                table = table.replace(" 起</td>", "</td>")
    page = body.decode("utf-8")
    marker = '<div class="grid">'
    if marker not in page:
        raise ValueError(f"Project template changed: {name}")
    return page.replace(marker, table + marker, 1).replace(
        "<h2>最新价单文件</h2>", "<h2>网盘存档文件（日期见下表）</h2>").encode("utf-8")
