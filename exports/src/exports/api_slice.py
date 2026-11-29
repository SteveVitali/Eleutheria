# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P37.65a / D-P37.65a-14 (closing the emit half of D-P35.57-1) — the
release's ``r/<pub>/api/`` slice emission.

G3 §6.4 (SIG-REL-010): the API serves the machine-readable JSON twins of the
site-visible answers from the release's manifest-pinned ``r/<pub>/api/**``
files, declared by ``r/<pub>/api/index.json`` (``sig.api-slice/1``). The
serving half is ``api.release_serving`` (P35.57); this module is the writer
half — the same ``api_path`` rule, mirrored verbatim because ``exports`` may
never depend on ``api`` (``api`` imports ``exports``).

The slice this emits:

* ``api/index.json`` — ``sig.api-slice/1``: ``{schema, publication_id,
  documents[] }``, each ``{path: r/<pub>/api/…, route: /v1/…}`` — V7's
  declared-documents contract (every path pinned, on disk, parseable,
  identity-consistent).
* ``api/sources.json`` — ``sig.source-index/1``: the export's
  ``transparency/sources.json`` ``sig.source-row/1`` rows verbatim — the
  same registry index the site's ``/sources/`` table renders.
* ``api/sources/<id>.json`` — ``sig.source-page/2``: the same doc the
  site's ``/sources/<id>/index.json`` machine twin emits — the row
  verbatim plus section summaries (latest executions, latest captures,
  versions, contributions, open-issue count) and the sub-route links.
  ``changelog`` is declared-empty ``null``: the ``sig.source-changelog/1``
  derivation reads the site's full artifact set (changes feeds,
  corrections, withdrawals) and is a site-layer computation, not a
  release artifact — the release ships the artifacts it derives from.
* ``api/sources/<id>/runs.json`` — ``sig.source-runs/1``: the runs page's
  twin — every ``sig.execution-record/1`` row, ``started_at``-desc —
  emitted only when the release carries the source's executions artifact
  (the route answers the honest 404 absence otherwise).
* ``api/dossier/<scope path>.json`` — the dossier page's doc verbatim
  plus its ``scope`` token: ``jurisdiction:<jkey>`` for a keyed (or
  jkey-named) dossier, ``slug:<slug>`` for the flat sentinel buckets
  (``unasserted``/``unresolved``/``unplaced``/…) — the route is
  ``/v1/dossier/<scope>``.
* ``api/coverage/<scope path>.json`` — ``sig.api-coverage/1``: the
  per-scope published-record count aggregated from the same rows the
  record index shipped — a record joins every dossier its recorded
  jurisdiction names (chain ancestors, the leaf key, and the declared
  bucket — ``dossier_keys.group_by_key``'s placed+declared legs).

Failure posture (fail closed, never a placeholder): a scope token or
source id that names no servable path segment (the ``api_path`` segment
rule) is an emit defect — the module raises ``ValueError`` for a
dossier it cannot scope and simply does not declare a source id outside
``[A-Za-z0-9._-]+`` (its route answers the typed absence either way;
the undeclared-doc refusal is V7's own rule).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .manifest import canonical_json
from .release_pages import dossier_slug

# --------------------------------------------------------------------------- #
# Vocabulary                                                                  #
# --------------------------------------------------------------------------- #

#: The slice index schema — the emitter's declaration V7 reads.
API_SLICE_SCHEMA = "sig.api-slice/1"

#: ``api/sources.json`` — the registry index twin.
SOURCE_INDEX_SCHEMA = "sig.source-index/1"

#: ``api/sources/<id>.json`` — the source page twin (K10 §3/§16.1's
#: ``sig.source-page/2`` — the same fields ``index.json.ts`` emits).
SOURCE_PAGE_SCHEMA = "sig.source-page/2"

#: ``api/sources/<id>/runs.json`` — the runs page twin.
SOURCE_RUNS_SCHEMA = "sig.source-runs/1"

#: ``api/coverage/<scope>.json`` — the per-scope coverage answer.
API_COVERAGE_SCHEMA = "sig.api-coverage/1"

#: One api-slice path segment — verbatim the serving side's rule
#: (``api.release_serving._SEGMENT_RE``); a segment outside it names no
#: document in the release.
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")

#: A jurisdiction key is ``<scheme>:<value>`` with both sides
#: identifier-safe (``iso3166-1:BD``, ``us.census.geoid.county:06037``).
#: Sentinel declarations — ``(unasserted)``, ``(conflicted)``,
#: ``unresolved`` — never match, so a monolith dossier keyed on one takes
#: the ``slug:`` scope family instead.
_JKEY_RE = re.compile(r"^[a-z][a-z0-9._-]*:[A-Za-z0-9._-]+$")

#: The ``sig.source-row/1`` registry artifact the site's ``/sources/``
#: surfaces read.
_SOURCE_ROWS_REL = "transparency/sources.json"

#: The closed ``registry_only`` surface — verbatim ``isRegistryOnlyShape``
#: (``web/src/lib/source-page.ts`` S-11): a gated/refused/withdrawn
#: lifecycle, an unknown/restricted lane, or the explicit ``status`` /
#: ``reason_class`` fields.
_REGISTRY_ONLY_LIFECYCLES = frozenset({"gated", "refused", "withdrawn"})
_REGISTRY_ONLY_LANES = frozenset({"unknown", "restricted"})


# --------------------------------------------------------------------------- #
# The api_path rule — the writer mirror of api.release_serving.api_path        #
# --------------------------------------------------------------------------- #


def api_path(publication_id: str, family: str, name: str | None = None) -> str:
    """The release-relative path of an api-slice document — the single
    contract ``api.release_serving.api_path`` serves. ``name``'s
    ``:``-separated segments become directory levels; a segment outside
    ``[A-Za-z0-9._-]+`` (or ``.``/``..``) names no document — for the
    writer that is an emit defect, so it raises ``ValueError`` (the
    serving side's ``_ArtifactAbsent`` becomes the typed 404)."""
    base = f"r/{publication_id}/api/{family}"
    if name is None:
        return f"{base}.json"
    segments = name.split(":")
    if any(not _SEGMENT_RE.match(seg) or seg in {".", ".."} for seg in segments):
        raise ValueError(
            f"api-slice name {family}:{name} names no servable document — "
            "every : separated segment must match [A-Za-z0-9._-]+"
        )
    return f"{base}/{'/'.join(segments)}.json"


def release_block(
    publication_id: str,
    label: str | None,
    as_of_world: str | None,
) -> dict[str, str]:
    """The ``release {publication_id, label?, as_of_world?}`` identity
    block embedded in every slice document — declared-empty fields are
    omitted, exactly ``ReleaseIdentity.block()``'s shape, so the served
    answer (the identity block re-injected) compares byte-equal."""
    out: dict[str, str] = {"publication_id": publication_id}
    if label:
        out["label"] = label
    if as_of_world:
        out["as_of_world"] = as_of_world
    return out


# --------------------------------------------------------------------------- #
# Dossier scopes + coverage membership                                        #
# --------------------------------------------------------------------------- #


def dossier_scope(dossier: Mapping[str, Any]) -> str:
    """The api-slice scope token for one dossier page.

    * ``jurisdiction:<jkey>`` — the canonical key the dossier is keyed on
      (``jurisdiction_key`` under the placement model; a monolith export's
      ``jurisdiction`` field when it is itself jkey-shaped).
    * ``slug:<slug>`` — the flat sentinel buckets a keyed registry never
      mints (``unasserted``, ``unresolved``, ``unplaced``, …).
    """
    jkey = str(dossier.get("jurisdiction_key") or "")
    if not jkey:
        cand = str(dossier.get("jurisdiction") or "")
        if _JKEY_RE.match(cand):
            jkey = cand
    if jkey:
        return f"jurisdiction:{jkey}"
    slug = dossier_slug(dossier).strip()
    if not slug or slug == "unknown":
        raise ValueError(
            f"the api-slice cannot scope a dossier carrying no jurisdiction "
            f"key and no slug (title {dossier.get('title')!r})"
        )
    return f"slug:{slug}"


def dossier_member_key(dossier: Mapping[str, Any]) -> str:
    """The membership key the coverage aggregation counts against — the
    dossier's canonical jurisdiction key when keyed, else its declared
    bucket name (the same value the record's ``jurisdiction.id``
    carries)."""
    return str(
        dossier.get("jurisdiction_key")
        or dossier.get("jurisdiction")
        or dossier.get("slug_path")
        or dossier.get("slug")
        or "unplaced"
    )


def record_member_keys(jurisdiction: Mapping[str, Any]) -> set[str]:
    """The dossier keys one published record belongs to — every recorded
    chain key (the placed leg, ancestors included), the leaf ``jkey``, and
    the declared bucket ``id`` (the disclosed leg when declaration and
    placement disagree; on a monolith export it IS the bucket). A record
    with no jurisdiction at all lands on the honest ``unplaced``
    sentinel."""
    keys: set[str] = set()
    for k in jurisdiction.get("chain") or ():
        if k:
            keys.add(str(k))
    for field in ("jkey", "id"):
        v = jurisdiction.get(field)
        if v:
            keys.add(str(v))
    return keys or {"unplaced"}


# --------------------------------------------------------------------------- #
# The source family                                                           #
# --------------------------------------------------------------------------- #


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _source_rows(export_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """``(rows, header fields)`` of the export's ``sig.source-row/1``
    registry doc — ``None`` when the release's export carries none (a
    pre-transparency bundle: the honest absence, never a stub index)."""
    path = export_dir / _SOURCE_ROWS_REL
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ValueError(f"{_SOURCE_ROWS_REL} is not parseable JSON: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("sources"), list):
        raise ValueError(
            f"{_SOURCE_ROWS_REL} is not a source-row document — the api-slice "
            "cannot emit the registry index twin"
        )
    rows = [r for r in doc["sources"] if isinstance(r, dict)]
    header = {k: v for k, v in doc.items() if k not in {"schema", "sources"}}
    return rows, header


def _is_registry_only(row: Mapping[str, Any]) -> bool:
    return (
        row.get("status") is not None
        or row.get("reason_class") is not None
        or str(row.get("lifecycle_state") or "") in _REGISTRY_ONLY_LIFECYCLES
        or str(row.get("lane") or "") in _REGISTRY_ONLY_LANES
    )


def _executions(export_dir: Path, source_id: str) -> list[dict[str, Any]] | None:
    """One source's ``sig.execution-record/1`` rows, ``started_at``-desc —
    the order the site's runs twin emits (``started_at ?? finished_at``
    string desc); ``None`` when the artifact is absent."""
    rows = _read_jsonl(export_dir / f"transparency/sources/{source_id}/executions.jsonl")
    if not rows:
        return None
    return sorted(
        rows,
        key=lambda r: str(r.get("started_at") or r.get("finished_at") or ""),
        reverse=True,
    )


def _captures(export_dir: Path, source_id: str) -> list[dict[str, Any]]:
    """One source's ``sig.capture-record/1`` rows in the site twin's
    ``sortedCaptures`` order (target asc, then retrieved_at desc) — read
    from the per-source file when the export splits it, else filtered out
    of the release-level stream (the site's own read order)."""
    per_source = export_dir / f"transparency/sources/{source_id}/captures.jsonl"
    if per_source.is_file():
        rows = _read_jsonl(per_source)
    else:
        rows = [
            r
            for r in _read_jsonl(export_dir / "transparency/captures.jsonl")
            if r.get("source_id") == source_id
        ]
    return sorted(
        rows,
        key=lambda r: (
            str(r.get("target") or ""),
            _desc(str(r.get("retrieved_at") or "")),
        ),
    )


def _desc(s: str) -> str:
    """String sort key that orders descending — the twin's
    ``retrieved_at desc`` is a localeCompare, so inverting the string's
    code points reproduces it for the ASCII instants these fields carry."""
    return "".join(chr(0x10FFFF - ord(c)) for c in s)


def _versions(export_dir: Path, source_id: str) -> dict[str, Any] | None:
    path = export_dir / f"transparency/sources/{source_id}/versions.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    if not isinstance(doc, dict):
        return None
    return doc


def _open_issues(export_dir: Path, source_id: str) -> int:
    return sum(
        1
        for row in _read_jsonl(export_dir / "transparency/issues.jsonl")
        if row.get("source_id") == source_id and row.get("closed_at") is None
    )


# --------------------------------------------------------------------------- #
# The slice assembly                                                          #
# --------------------------------------------------------------------------- #


def build_api_slice(
    *,
    export_dir: Path,
    publication_id: str,
    dossiers: Sequence[Mapping[str, Any]],
    unplaced_report: Mapping[str, Any] | None,
    scope_records: Mapping[str, int],
    source_entities: Mapping[str, int],
    release_label: str | None,
    as_of_world: str | None,
) -> dict[str, bytes]:
    """The complete ``r/<pub>/api/`` slice as ``{rel path: canonical
    bytes}`` — the caller emits each through the manifest ``emit`` helper
    (compartment ``web``, CC-BY-4.0 — the same posture the site-twin
    dossier pages take).

    ``scope_records`` maps ``dossier_member_key`` → published-record
    count, accumulated over the same rows the record index shipped.
    ``source_entities`` maps ``source_id`` → published-site count (the
    ``links.entities`` presence signal — the site additionally counts
    contract-A entity twins that cite the source; a source contributing
    ONLY through contract-A twins keeps the honest absence).
    """
    rel_block = release_block(publication_id, release_label, as_of_world)
    docs: dict[str, dict[str, Any]] = {}
    documents: list[dict[str, str]] = []

    def add(rel: str, doc: dict[str, Any], route: str) -> None:
        docs[rel] = {**doc, "release": dict(rel_block)}
        documents.append({"path": rel, "route": route})

    # -- the source family ------------------------------------------------- #
    rows_doc = _source_rows(export_dir)
    if rows_doc is not None:
        rows, header = rows_doc
        add(
            api_path(publication_id, "sources"),
            {"schema": SOURCE_INDEX_SCHEMA, **header, "sources": rows},
            "/v1/sources",
        )
        for row in sorted(rows, key=lambda r: str(r.get("source_id") or "")):
            sid = str(row.get("source_id") or "")
            if not sid or not _SEGMENT_RE.match(sid):
                # no servable address — the route answers the typed
                # absence; an undeclared doc would refuse the slice (V7).
                continue
            executions = _executions(export_dir, sid)
            captures = _captures(export_dir, sid)
            versions = _versions(export_dir, sid)
            contributions = row.get("contributions") or []
            registry_only = _is_registry_only(row)
            entries = (versions or {}).get("entries") or []
            changed = any(c.get("changed_vs_prior") == "changed" for c in captures)
            links: dict[str, Any] = (
                {}
                if registry_only
                else {
                    "runs": f"sources/{sid}/runs/",
                    "captures": f"sources/{sid}/captures/" if captures else None,
                    "changes": f"sources/{sid}/captures/changes/" if changed else None,
                    "versions": f"sources/{sid}/versions/" if versions else None,
                    "entities": (f"sources/{sid}/entities/" if source_entities.get(sid) else None),
                    "dossiers": f"sources/{sid}/dossiers/" if contributions else None,
                    "changelog": f"sources/{sid}/changelog/",
                }
            )
            add(
                api_path(publication_id, "sources", sid),
                {
                    "schema": SOURCE_PAGE_SCHEMA,
                    "source_id": sid,
                    "registry_only": registry_only,
                    "row": row,
                    "latest_executions": (executions or [])[:20],
                    "latest_captures": captures[:20],
                    "versions": (
                        None
                        if versions is None
                        else {
                            "entry_count": versions.get("entry_count", len(entries)),
                            "latest": entries[-1] if entries else None,
                        }
                    ),
                    "contributions": contributions,
                    "open_issues": _open_issues(export_dir, sid),
                    "changelog": None,
                    "links": links,
                },
                f"/v1/sources/{sid}",
            )
            if executions is not None:
                add(
                    api_path(publication_id, "sources", f"{sid}:runs"),
                    {
                        "schema": SOURCE_RUNS_SCHEMA,
                        "source_id": sid,
                        "execution_count": len(executions),
                        "executions": executions,
                    },
                    f"/v1/releases/{publication_id}/sources/{sid}/runs",
                )

    # -- the dossier + coverage families ----------------------------------- #
    for dossier in sorted(dossiers, key=lambda d: str(d.get("slug_path") or d.get("slug") or "")):
        scope = dossier_scope(dossier)
        add(
            api_path(publication_id, "dossier", scope),
            {**dict(dossier), "scope": scope},
            f"/v1/dossier/{scope}",
        )
        add(
            api_path(publication_id, "coverage", scope),
            {
                "schema": API_COVERAGE_SCHEMA,
                "scope": scope,
                "coverage": {
                    "subject": scope,
                    "records": int(scope_records.get(dossier_member_key(dossier), 0)),
                },
            },
            f"/v1/coverage/{scope}",
        )
    if unplaced_report is not None:
        scope = "slug:unplaced"
        add(
            api_path(publication_id, "dossier", scope),
            {**dict(unplaced_report), "scope": scope},
            f"/v1/dossier/{scope}",
        )
        add(
            api_path(publication_id, "coverage", scope),
            {
                "schema": API_COVERAGE_SCHEMA,
                "scope": scope,
                "coverage": {
                    "subject": scope,
                    "records": int(scope_records.get("unplaced", 0)),
                },
            },
            f"/v1/coverage/{scope}",
        )

    # -- the index ---------------------------------------------------------- #
    index_rel = api_path(publication_id, "index")
    docs[index_rel] = {
        "schema": API_SLICE_SCHEMA,
        "publication_id": publication_id,
        "documents": sorted(documents, key=lambda d: d["path"]),
    }
    return {rel: canonical_json(doc) for rel, doc in docs.items()}


__all__ = [
    "API_COVERAGE_SCHEMA",
    "API_SLICE_SCHEMA",
    "SOURCE_INDEX_SCHEMA",
    "SOURCE_PAGE_SCHEMA",
    "SOURCE_RUNS_SCHEMA",
    "api_path",
    "build_api_slice",
    "dossier_member_key",
    "dossier_scope",
    "record_member_keys",
    "release_block",
]
