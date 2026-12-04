"""Apply the verified 4 December Savills inventory snapshot when exporting Pages.

The existing Drive/SQLite snapshots are not overwritten in Git. Newer, separately
ingested lists win. Only the usual inventory fields are exposed; source PDFs
remain in the permissioned Drive project folders.
"""
from datetime import datetime
from pathlib import Path
import json
import re
import sqlite3

from unit_change_engine import (
    compare_versions, insert_version, latest_version, store_events,
)

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "savills_december_2026.json"
NOTICE_DAY = "2026-12-04"
LATEST_NOTICE = "2026-12-04T10:05:00Z"
NEWTON_OLD = "SW8 - The Newton"
NEWTON_NEW = "W2 - The Newton"


def is_newer(label, floor=NOTICE_DAY):
    # Require an explicit later calendar date. Do not treat upload timestamps
    # or the date embedded in an undated source filename as price-list dates.
    date = re.match(r"^(20\d\d-\d\d(?:-\d\d)?)(?:$|[T ])", str(label or ""))
    return bool(date and date.group(1) > (floor if len(date.group(1)) == 10 else floor[:7]))


def apply_inventory(drive_path, db_path):
    batch = json.loads(MANIFEST.read_text(encoding="utf-8"))
    state = json.loads(Path(drive_path).read_text(encoding="utf-8-sig"))
    projects = state["projects"]
    if NEWTON_OLD in projects and NEWTON_NEW not in projects:
        record = projects.pop(NEWTON_OLD)
        record["project"] = NEWTON_NEW
        record["path"] = str(record.get("path", "")).replace(NEWTON_OLD, NEWTON_NEW)
        projects[NEWTON_NEW] = record
    with sqlite3.connect(db_path) as conn:
        # The original source identifies 16–18 Newton Road in W2. Keep historic
        # versions and IDs under the corrected project so no duplicate appears.
        for table in ("pricelist_versions", "unit_snapshots", "unit_change_events"):
            conn.execute(
                f"UPDATE {table} SET project_name=? || substr(project_name, ?) "
                "WHERE project_name=? OR project_name LIKE ?",
                (NEWTON_NEW, len(NEWTON_OLD)+1, NEWTON_OLD, NEWTON_OLD+" · %"),
            )
    for item in batch.values():
        project = item["project"]
        record = projects.setdefault(project, item.get("new_project", {}))
        record.setdefault("project", project)
        notices = list(record.get("notes", []))
        if item["notice"] not in notices:
            notices.append(item["notice"])
        record["notes"] = notices
        if "records" not in item:
            record.setdefault("public_notice", item["notice"])
            continue
        files = list(record.get("latest_files", []))
        head = files[0] if files else {}
        if is_newer(head.get("price_date")):
            continue
        price_file = item["price_file"]
        record["latest_files"] = [price_file] + [
            x for x in files if x.get("file") != price_file.get("file")
        ]
        existing_notice = record.get("public_notice", "")
        if item["notice"] not in existing_notice:
            record["public_notice"] = " ".join(filter(None, (existing_notice, item["notice"])))
        phase_name = project + " · " + item["phase"]
        old = latest_version(phase_name, path=db_path)
        if old and (old["source_file"] == item["document"] or is_newer(old["version_label"])):
            continue
        version = insert_version(phase_name,item["document"],price_file.get("file_url",""),item["date"],item["records"],
                                 "Savills UK Property Portfolio; verified from original price list.",path=db_path)
        new = latest_version(phase_name, path=db_path)
        assert new and new["id"] == version
        # A missing row or a newly observed identifier is not proof of a sale or a release.
        changes = [x for x in compare_versions(phase_name,old,new,path=db_path)
                   if x["new_status"] != "Missing" and x["old_status"]]
        store_events(changes,path=db_path)
    if str(state.get("published_at","")) < LATEST_NOTICE:
        state["published_at"] = LATEST_NOTICE
    Path(drive_path).write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

