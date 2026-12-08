# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P37.65b (G3 §4.1/§4.3, ADR-220, SIG-REL-006/010) — the release-serving
layout the api reads ``--release-registry`` through.

Two layouts are served:

* **flat** (the composed stack, the api tests, the V7 staging mount) — one
  root carrying ``latest.json``, ``catalog.json``, ``withdrawals.json`` and
  ``staged/`` directly. Behaviour unchanged: ``ReleaseRegistry(root)``.

* **generation** (production — the release bucket gcsfuse-mounted at
  ``/mnt/rel``; ``--release-registry /mnt/rel/registry``) — the G3 §4.1
  object layout: ``registry/`` and ``staged/`` are SIBLINGS, and the current
  pointer + promoted set live in the immutable ``registry/conf/<gen>/``
  generation ``sig-ops release promote`` writes (ADR-220 D3) and pins the
  revision to with ``SIG_CONF_GEN`` + ``SIG_LATEST_PUB`` (G3 §4.3: the api
  "reads the same ``SIG_CONF_GEN``"). Here:

    current pointer  ->  registry/conf/<gen>/latest.json (sig.latest-pointer/2)
    promoted set     ->  registry/conf/<gen>/promoted.map (the nginx gate's own map)
    catalog entries  ->  staged/releases/<pub>/catalog_entry.json, verbatim
                         (the release's stamped sig.publication/1 entry — the
                         same mapping ops' layout bridge and the V7 mount use)
    withdrawals      ->  registry/withdrawals.json (unchanged)
    bytes            ->  staged/ (the registry root's sibling)

The layout is decided by STRUCTURE, never by the env: the root is
bucket-shaped when its parent carries a sibling ``staged/`` and the root
either carries ``conf/`` or has no ``staged/`` of its own. A bucket-shaped
root is always served as a generation — an unset/empty ``SIG_CONF_GEN``, a
half-set env pair, or a stray ``staged/`` under a root that also carries
``conf/`` (ambiguous) FAULTS; it never falls back to the flat reading of
``registry/latest.json`` (which ``release_reversal.sync_registry_back``
really writes in production). Every other root is flat whatever the env
says — the composed stack (no ``conf/``, no sibling ``staged/``) and the V7
staging mirror (its own ``staged/``, run with ``SIG_CONF_GEN=0``).

Fail-closed (typed absence, never a guess): an unreadable/absent generation,
a half-set env pair, a pointer that disagrees with ``SIG_LATEST_PUB`` or with
its own ``conf_gen``, or a current pub outside the promoted set makes the
generation FAULTED — no current pointer and an empty catalog, so every
release-backed answer refuses ``no_current_release`` / ``unknown_publication``.
The registry-root ``latest.json``/``catalog.json`` are never consulted in the
generation layout: a pinned revision never falls back to another pointer.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from exports.release import CATALOG_SCHEMA, PUBLICATION_RE, ReleaseRegistry

#: The revision env promote/rollback roll ``sig-api`` with (ADR-220 D5).
ENV_CONF_GEN = "SIG_CONF_GEN"
ENV_LATEST_PUB = "SIG_LATEST_PUB"

#: A generation name is a non-negative integer (``registry/conf/<n>/``).
_GEN_RE = re.compile(r"^[0-9]+$")


def parse_promoted_map(text: str) -> frozenset[str]:
    """The pub set a ``promoted.map`` body declares (``p-<64hex> 1;`` lines)
    — the read-side twin of ``ops.release_conf.parse_promoted_map`` (the api
    does not depend on ``ops``); anything else on a line is ignored, so a
    malformed row promotes nothing."""
    pubs: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.rstrip(";").split()
        if len(parts) == 2 and parts[1] == "1" and PUBLICATION_RE.match(parts[0]):
            pubs.add(parts[0])
    return frozenset(pubs)


def _read_doc(path: Path) -> dict[str, Any] | None:
    status, doc = _read_entry(path)
    return doc if status == "ok" else None


def _read_entry(path: Path) -> tuple[str, dict[str, Any] | None]:
    """``("ok", doc)``, ``("absent", None)`` — the object does not exist —
    or ``("unreadable", None)``: an I/O error or bytes that do not parse to a
    JSON object (a gcsfuse hiccup or a torn read is not proof of absence)."""
    try:
        body = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return "absent", None
    except OSError:
        return "unreadable", None
    try:
        doc = json.loads(body)
    except ValueError:
        return "unreadable", None
    return ("ok", doc) if isinstance(doc, dict) else ("unreadable", None)


@dataclass(frozen=True)
class GenerationState:
    """One generation's resolved serving state. ``fault`` set → ``pointer``
    is ``None`` and ``catalog`` is empty (fail closed)."""

    pointer: dict[str, Any] | None
    catalog: dict[str, Any]
    promoted: frozenset[str]
    fault: str | None = None
    #: promoted pubs omitted from the catalog because their entry could not
    #: be READ (not because it is absent) — a state carrying any is never
    #: cached, so a transient read error does not 404 a pub for the life of
    #: the revision.
    unreadable: frozenset[str] = frozenset()


def _faulted(gen: str, why: str) -> GenerationState:
    return GenerationState(
        pointer=None,
        catalog={"schema": CATALOG_SCHEMA, "conf_gen": gen, "publications": []},
        promoted=frozenset(),
        fault=why,
    )


def load_generation(
    registry_root: Path, staged: Path, conf_gen: str, latest_pub: str | None
) -> GenerationState:
    """Resolve ``registry/conf/<conf_gen>/`` against ``SIG_LATEST_PUB``."""
    if not conf_gen:
        return _faulted(
            conf_gen,
            f"{ENV_CONF_GEN} is unset on a bucket-layout registry — only a pinned "
            "conf generation is served (never the flat registry/latest.json)",
        )
    if not _GEN_RE.match(conf_gen):
        return _faulted(conf_gen, f"{ENV_CONF_GEN}={conf_gen!r} is not a generation number")
    if not latest_pub:
        return _faulted(
            conf_gen,
            f"{ENV_CONF_GEN} is set but {ENV_LATEST_PUB} is not — a half-set revision env",
        )
    conf_dir = registry_root / "conf" / conf_gen
    pointer = _read_doc(conf_dir / "latest.json")
    if pointer is None:
        return _faulted(conf_gen, f"conf/{conf_gen}/latest.json is absent or unreadable")
    declared_gen = pointer.get("conf_gen")
    if declared_gen is not None and str(declared_gen) != conf_gen:
        return _faulted(
            conf_gen,
            f"conf/{conf_gen}/latest.json declares conf_gen {declared_gen} — not this generation",
        )
    try:
        promoted = parse_promoted_map((conf_dir / "promoted.map").read_text(encoding="utf-8"))
    except OSError:
        return _faulted(conf_gen, f"conf/{conf_gen}/promoted.map is absent or unreadable")
    pointer_pub = pointer.get("publication_id") or None
    # A non-pub SIG_LATEST_PUB (the clear-latest sentinel ``none``, a legacy
    # floor label) pins "no current release": the pointer must name none.
    env_pub = latest_pub if PUBLICATION_RE.match(latest_pub) else None
    if pointer_pub != env_pub:
        return _faulted(
            conf_gen,
            f"conf/{conf_gen}/latest.json names {pointer_pub!r} but the revision pins "
            f"{ENV_LATEST_PUB}={latest_pub!r}",
        )
    if pointer_pub is not None and pointer_pub not in promoted:
        return _faulted(
            conf_gen,
            f"conf/{conf_gen}/latest.json names {pointer_pub}, absent from its promoted.map",
        )
    entries: list[dict[str, Any]] = []
    unreadable: set[str] = set()
    for pub in sorted(promoted):
        status, entry = _read_entry(staged / "releases" / pub / "catalog_entry.json")
        if status == "unreadable":
            if pub == pointer_pub:
                return _faulted(
                    conf_gen,
                    f"the current release {pub}'s staged catalog_entry.json is unreadable",
                )
            unreadable.add(pub)
            continue
        # A promoted pub whose stamped entry is absent (or names another
        # pub) is not servable — omitted, never synthesised.
        if entry is not None and entry.get("publication_id") == pub:
            entries.append(entry)
        elif pub == pointer_pub:
            return _faulted(
                conf_gen,
                f"the current release {pub} has no staged catalog_entry.json naming it",
            )
    return GenerationState(
        pointer=pointer,
        catalog={"schema": CATALOG_SCHEMA, "conf_gen": conf_gen, "publications": entries},
        promoted=promoted,
        unreadable=frozenset(unreadable),
    )


@dataclass
class GenerationRegistry(ReleaseRegistry):
    """A ``ReleaseRegistry`` whose pointer + catalog come from a pinned conf
    generation; ``withdrawals``/``compat`` still read ``root`` (G3 §4.1 keeps
    ``registry/withdrawals.json`` at the registry root)."""

    state: GenerationState = field(default_factory=lambda: _faulted("", "no generation loaded"))

    def catalog(self) -> dict[str, Any]:
        return self.state.catalog

    def latest(self) -> dict[str, Any] | None:
        return self.state.pointer


class ServingLayout:
    """Where a ``--release-registry`` root's pointer, catalog and bytes live.

    ``conf_gen``/``latest_pub`` default to the process env
    (``SIG_CONF_GEN``/``SIG_LATEST_PUB``) read ONCE at construction — a
    Cloud Run revision's env is fixed, so the pin is too (ADR-220 D5)."""

    def __init__(
        self,
        registry_root: Path | str,
        *,
        conf_gen: str | None = None,
        latest_pub: str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        env = os.environ if environ is None else environ
        self.registry_root = Path(registry_root)
        gen = (conf_gen if conf_gen is not None else env.get(ENV_CONF_GEN, "")).strip()
        pub = (latest_pub if latest_pub is not None else env.get(ENV_LATEST_PUB, "")).strip()
        flat_staged = self.registry_root / "staged"
        sibling_staged = self.registry_root.parent / "staged"
        own_staged = flat_staged.is_dir()
        has_conf = (self.registry_root / "conf").is_dir()
        #: The G3 §4.1 bucket shape — decided by structure, never by the env
        #: (an empty SIG_CONF_GEN on the production mount must not go flat).
        self.generational = sibling_staged.is_dir() and (has_conf or not own_staged)
        #: conf/ + a sibling staged/ + a staged/ of its own: ambiguous.
        self.shape_fault: str | None = (
            "the registry root carries conf/ and its own staged/ beside a sibling "
            "staged/ — an ambiguous layout is never served"
            if self.generational and own_staged
            else None
        )
        self.conf_gen: str | None = gen if self.generational else None
        self.latest_pub: str | None = (pub or None) if self.generational else None
        self.staged = sibling_staged if self.generational else flat_staged
        self._state: GenerationState | None = None
        self._lock = threading.Lock()

    def generation(self) -> GenerationState | None:
        """The pinned generation's state (``None`` in the flat layout). A
        consistent, completely-read state is cached — a generation is
        immutable once written (NEW-4/NEW-7); a fault, or a state that had to
        omit a promoted pub on a READ error, is re-evaluated on the next
        call."""
        if not self.generational or self.conf_gen is None:
            return None
        if self.shape_fault is not None:
            return _faulted(self.conf_gen, self.shape_fault)
        with self._lock:
            if self._state is not None:
                return self._state
        state = load_generation(self.registry_root, self.staged, self.conf_gen, self.latest_pub)
        if state.fault is None and not state.unreadable:
            with self._lock:
                self._state = state
        return state

    def fault(self) -> str | None:
        state = self.generation()
        return state.fault if state is not None else None

    def registry(self) -> ReleaseRegistry:
        """A registry view: the flat ``ReleaseRegistry`` or the generation's."""
        state = self.generation()
        if state is None:
            return ReleaseRegistry(self.registry_root)
        return GenerationRegistry(self.registry_root, state=state)

    def servable(self, pub: str) -> bool:
        """May an explicitly named ``pub`` be served? Flat: it is staged
        (unchanged). Generation: it is also in the pinned promoted set — an
        unpromoted candidate under ``staged/`` stays unreachable (SIG-REL-006,
        the same ``default 0`` gate nginx applies)."""
        if not (self.staged / "releases" / pub).is_dir():
            return False
        state = self.generation()
        return state is None or pub in state.promoted
