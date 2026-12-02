"""Add project_id to cases and cycles so Repo, Test Runs and Dashboard can be project-scoped.

Revision ID: 007_project_scope
Revises: 006_project_framework
Create Date: 2026-12-02

Additive and non-destructive: two new columns (NOT NULL, default ''), no rows are deleted
or rewritten except for filling the new column. '' means the system Local / unscoped bucket.
No foreign key is declared (SQLite cannot ALTER TABLE ... ADD FOREIGN KEY, and a deleted
project must never block saving a case).

Best-effort backfill, only where the answer is unambiguous; everything else stays '' (Local):
  cases:  1) story key prefix (e.g. EXPO-123) equals a project key or its Jira project key
          2) root repo folder name equals a project key
          3) all of the case's linked requirements belong to one non-Local project
  cycles: every item's case resolves to the same single non-Local project
The migration runs automatically at app start (backend.db.engine.init_db -> alembic upgrade head).
"""
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "007_project_scope"
down_revision: Union[str, None] = "006_project_framework"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STORY = re.compile(r"^([A-Za-z][A-Za-z0-9]*)-\d+")


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names())


def _backfill(bind) -> None:
    tabs = _tables(bind)
    if "projects" not in tabs:
        return
    projects = bind.execute(sa.text("SELECT id, key, jira_project_key, system FROM projects")).fetchall()
    real = [p for p in projects if not p[3]]
    if not real:
        return
    # key / jira key -> project id; a key claimed by two projects is ambiguous and ignored
    by_key, bad = {}, set()
    for pid, key, jkey, _sys in real:
        for k in {(key or "").strip().upper(), (jkey or "").strip().upper()}:
            if not k:
                continue
            if k in by_key and by_key[k] != pid:
                bad.add(k)
            by_key[k] = pid
    for k in bad:
        by_key.pop(k, None)
    real_ids = {p[0] for p in real}

    folders = {r[0]: (r[1], r[2]) for r in bind.execute(sa.text("SELECT id, name, parent FROM repo_folders")).fetchall()} \
        if "repo_folders" in tabs else {}

    def root_name(fid: str) -> str:
        guard = 0
        while fid in folders and folders[fid][1] and guard < 20:
            fid = folders[fid][1]
            guard += 1
        return (folders.get(fid) or ("", ""))[0]

    req_proj = {}
    links = {}
    if "requirements" in tabs and "requirement_links" in tabs:
        req_proj = {r[0]: r[1] for r in bind.execute(sa.text("SELECT id, project_id FROM requirements")).fetchall()}
        for rid, cid in bind.execute(sa.text("SELECT requirement_id, case_id FROM requirement_links")).fetchall():
            links.setdefault(cid, set()).add(req_proj.get(rid, ""))

    case_proj = {}
    for cid, story, fid in bind.execute(sa.text("SELECT id, story, folder_id FROM cases")).fetchall():
        pid = ""
        m = _STORY.match(story or "")
        if m:
            pid = by_key.get(m.group(1).upper(), "")
        if not pid and fid:
            pid = by_key.get((root_name(fid) or "").strip().upper(), "")
        if not pid:
            ps = links.get(cid, set())
            if len(ps) == 1 and next(iter(ps)) in real_ids:
                pid = next(iter(ps))
        if pid:
            case_proj[cid] = pid
            bind.execute(sa.text("UPDATE cases SET project_id = :p WHERE id = :c"), {"p": pid, "c": cid})

    if "cycles" in tabs and "cycle_items" in tabs:
        per_cycle = {}
        for cyc, cid in bind.execute(sa.text("SELECT cycle_id, case_id FROM cycle_items")).fetchall():
            per_cycle.setdefault(cyc, set()).add(case_proj.get(cid, ""))
        for cyc, ps in per_cycle.items():
            if len(ps) == 1 and next(iter(ps)):
                bind.execute(sa.text("UPDATE cycles SET project_id = :p WHERE id = :c"), {"p": next(iter(ps)), "c": cyc})


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table in ("cases", "cycles"):
        cols = {c["name"] for c in insp.get_columns(table)}
        if "project_id" not in cols:
            op.add_column(table, sa.Column("project_id", sa.String(32), nullable=False, server_default=""))
    _backfill(bind)


def downgrade() -> None:
    with op.batch_alter_table("cycles") as b:
        b.drop_column("project_id")
    with op.batch_alter_table("cases") as b:
        b.drop_column("project_id")
