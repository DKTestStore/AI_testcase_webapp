"""Project scoping helpers shared by the Test Case Repo, Test Runs and Dashboard.

A case / cycle carries `project_id` (projects.id). "" means the system Local / unscoped bucket.
Reads may be filtered with an optional `project_id`; when it is omitted nothing is filtered, so
every existing caller keeps its old behaviour. Writes always load and save the WHOLE dataset
(the stores replace all rows), so a scoped read can never delete or overwrite another project's data.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

_STORY = re.compile(r"^([A-Za-z][A-Za-z0-9]*)-\d+")


def _projects() -> List[Dict[str, Any]]:
    """[{id, key, jira, system}] from the projects table; falls back to the Requirement store
    (which creates the Local project lazily) when the table is still empty."""
    rows: List[Dict[str, Any]] = []
    try:
        from .db import session_scope, init_db
        from .db.models import Project
        init_db()
        s = session_scope()
        try:
            rows = [{"id": p.id, "key": (p.key or ""), "jira": (p.jira_project_key or ""), "system": bool(p.system)}
                    for p in s.query(Project).all()]
        finally:
            s.close()
    except Exception:
        rows = []
    if not any(r["system"] for r in rows):
        try:
            from . import requirements_repo
            rows = [{"id": p["id"], "key": p.get("key") or "", "jira": p.get("jira_project_key") or "",
                     "system": bool(p.get("system"))} for p in requirements_repo._load()["projects"]]
        except Exception:
            pass
    return rows


def match_ids(project_id: str) -> Optional[Set[str]]:
    """Set of `project_id` values that belong to the requested project, or None for 'no filter'.
    The Local project also owns the unscoped '' bucket. An unknown id is treated as no filter."""
    pid = (project_id or "").strip()
    if not pid:
        return None
    p = next((x for x in _projects() if x["id"] == pid), None)
    if not p:
        return None
    return {pid, ""} if p["system"] else {pid}


def in_scope(item: Dict[str, Any], ids: Optional[Set[str]]) -> bool:
    return ids is None or (item.get("project_id") or "") in ids


def project_for_story(story: str, projs: Optional[List[Dict[str, Any]]] = None) -> str:
    """project id whose key (or Jira project key) equals the story's key prefix, '' if none / ambiguous."""
    m = _STORY.match(story or "")
    if not m:
        return ""
    k = m.group(1).upper()
    hit = {p["id"] for p in (projs if projs is not None else _projects())
           if not p["system"] and k in ((p["key"] or "").upper(), (p["jira"] or "").upper())}
    return next(iter(hit)) if len(hit) == 1 else ""


def normalize(explicit: Any, story: str = "", projs: Optional[List[Dict[str, Any]]] = None) -> str:
    """Project id to stamp on a new case / cycle: an explicit real (non-Local) project wins, then the
    story key prefix, else '' (Local). Unknown / empty / Local ids all fall back to the story prefix."""
    pid = str(explicit or "").strip()[:32]
    projs = projs if projs is not None else _projects()
    if pid:
        p = next((x for x in projs if x["id"] == pid), None)
        if p and not p["system"]:
            return pid
    return project_for_story(story, projs)


def scope_cases(cases: Iterable[Dict[str, Any]], ids: Optional[Set[str]]) -> List[Dict[str, Any]]:
    return list(cases) if ids is None else [c for c in cases if in_scope(c, ids)]
