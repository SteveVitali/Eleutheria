# SPDX-License-Identifier: Apache-2.0
"""P35.56 (REL-04a, SIG-REL-007 ``Also:``) — verification suite A.

``sig-ops release verify`` runs V1–V5 and V11–V13 of the G3 §5.5 table
against a staged candidate, in the two modes the table fixes verbatim:

* **S** — the staging origin before promote (``sig-web-staging``;
  IAM-only upstream, an identity-token header here);
* **P** — every public origin after promote (the canonical LB host, the
  run.app URL, the bucket URL while it exists).

This module lands both modes' *code*; the invocations inside a promotion
are the release rows' legs — this ticket performs no hosted or public
leg. Locally the suite can be pointed at a built tree (``--tree-origin``)
so the same checks run over fixture bytes — the result rows record
``origin_kind: tree`` and never claim a staging or public run.

Every check writes a JSON result row — ``{check, mode, status, detail,
evidence, duration}`` with ``status ∈ {pass, fail, skip}``. **Any failure
or skip blocks promotion** (SIG-ENG-042 made mechanical): a check whose
pass criterion cannot be evaluated — a missing origin, an absent runner —
is ``skip``, never a silent pass. A waiver exists only under Class S and
is recorded in the readout (deliverable 10); V12's scrub is never
waivable (Part VIII: one secret hit aborts — no override flag).

The checks reuse the landed machinery rather than re-implementing it:
``exports.release.validate_release`` (V1's half), ``exports.release_identity``
(descriptor + §3.3 clock + promotion refusals — V2),
``ops.publish`` (the committed allow-list + content assertions — V3),
``policy.transparency.find_secrets`` (the J3 TX-01/P35.31 detector — V12),
and the ``sig.site-release/1`` stamp contract (V4/V13). V7's API parity is
``release_publish_verify.api_parity_check`` — owned by P35.57, never
duplicated here.
"""

from __future__ import annotations

import bisect
import hashlib
import html as _html
import http.server
import json
import math
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urljoin

from exports import release_identity as RI

from . import publish as _publish

#: The suite's JSON result schema.
RESULT_SCHEMA = "sig.release-verify/1"

#: The G3 §5.5 mode→check map, verbatim — suite B (P35.58) completes it:
#: "S" runs the full table on the staging origins before promote (V15 is
#: this row's quality-gate hook — SIG-CONF-007's surface, hosted not
#: re-implemented); "P" runs the marked subset on every public origin after
#: promote — V1/V5 as bounded samples, V10 as all-since-last-release plus
#: a 20-alias sample — plus the P1 hosted probes.
CHECKS_S: tuple[str, ...] = (
    "V1",
    "V2",
    "V3",
    "V4",
    "V5",
    "V6",
    "V7",
    "V8",
    "V9",
    "V10",
    "V11",
    "V12",
    "V13",
    "V14",
    "V15",
)
CHECKS_P: tuple[str, ...] = ("V1", "V3", "V4", "V5", "V7", "V10", "V13", "P1")

#: V1's threshold: every integrity-manifest artifact under this size is
#: fetched and hashed; larger files (and record files, whatever their
#: size) enter the stratified sample.
SMALL_ARTIFACT_BYTES = 1 << 20  # 1 MiB — §5.5 V1 "under 1 MB"

#: The stratified 2 % sample rate over larger/record files (§5.5 V1) —
#: the monthly full-tree audit is a named later row (recorded in the run
#: ledger; the sample is this check's, never the audit's).
SAMPLE_RATE = 0.02

#: P-mode caps: V1 fetches a 200-artifact sample; V5 crawls a 200-route
#: sample (§5.5's "sample" column entries).
P_SAMPLE = 200

#: P-mode V10: every alias of every disposition decided since the last
#: release, plus a deterministic sample of the rest (§5.5's "all new since
#: last release + sample 20" verbatim).
P_V10_SAMPLE = 20

#: P1's freshness bound — "release age < 35 days" (§5.5's P1 row verbatim).
P1_MAX_AGE_DAYS = 35

#: V11's axe WCAG tags — the same rule set the web e2e gate runs
#: (web/tests/e2e/a11y.spec.ts; SIG-UI-037).
AXE_WCAG_TAGS = ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa")
AXE_SERIOUS = ("serious", "critical")

#: The stamp's latest-view basis sentence, verbatim from
#: ``exports.release_pages`` — V13's "API is live" line (G3 §6.1).
LIVE_API_LINE = 'The public API also serves newer, unreleased records, labelled "live".'

#: The chrome class the §6.1 basis sentence binds (D-P37.65a-6 — the
#: operator's 2026-11-26 "Full-chrome, stamp v/ too" decision): the
#: sentence renders only inside ``BaseLayout``'s ``chrome === "full"``
#: footer, so V13's live-line leg evaluates stamped pages whose ``<html>``
#: carries ``data-sig-chrome="full"``; stamped pages of any other or absent
#: chrome class (error/minimal, print, curate, the ``r/`` archive emitter)
#: are legitimately without it — counted ``chrome_excluded``, never
#: smoothed.
_FULL_CHROME_RE = re.compile(r'<html[^>]*data-sig-chrome="full"')

#: Any Astro chrome class marker at all — the exports-rendered archive
#: pages (``r/`` + ``releases/`` chrome) carry none, so a page without the
#: attribute is the archive chrome's own surface (D-P37.65a-9 — V4's
#: visible-stamp leg binds the same {full, archive} pair the stamp footer
#: actually renders on).
_CHROME_ATTR_RE = re.compile(r'<html[^>]*data-sig-chrome="')

#: Evaluation-status phrases that must never appear on a surface whose
#: descriptor declares less than ``certified`` (V13 — the same
#: forbidden-assertion classes ``release_publish_verify``'s disclosure
#: posture scans for).
CERTIFIED_CLAIMS = (
    '"pilot_complete": true',
    "final evaluation decision",
    "certified resolved",
    '"evaluation_status": "certified"',
)


#: §5.3 containment — a ``/s/<pub>/`` page's same-origin links may leave
#: the snapshot prefix only toward these roots (plus the declared
#: ``rel="latest-version"`` target).
def _containment_roots(pub: str) -> tuple[str, ...]:
    return (f"/s/{pub}/", f"/r/{pub}/", "/releases/")


class VerifyError(RuntimeError):
    """A fail-closed refusal inside the verify suite — never a pass."""


# --------------------------------------------------------------------------- #
# Result rows — deliverable 9's contract: {check, mode, pass|fail|skip,        #
# evidence, duration}                                                          #
# --------------------------------------------------------------------------- #


def _row(
    check: str,
    mode: str,
    status: str,
    detail: str,
    *,
    evidence: Any = None,
    duration: float = 0.0,
) -> dict[str, Any]:
    """One result row. ``status`` is ``pass``, ``fail`` or ``skip`` — a
    skip is a block, never a pass (SIG-ENG-042)."""
    if status not in ("pass", "fail", "skip"):
        raise VerifyError(f"result row for {check} carries status {status!r}")
    out: dict[str, Any] = {
        "check": check,
        "mode": mode,
        "status": status,
        "detail": detail,
        "duration": round(duration, 3),
    }
    if evidence is not None:
        out["evidence"] = evidence
    return out


def _aggregate(status_legs: list[str]) -> str:
    """Leg statuses → the check's status: any fail → fail; else any skip
    → skip; else pass."""
    if "fail" in status_legs:
        return "fail"
    if "skip" in status_legs:
        return "skip"
    return "pass"


# --------------------------------------------------------------------------- #
# Fetchers — the transport seam the checks read origins through                #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FetchResult:
    """One GET's outcome: status, headers, body — the same triple an
    anonymous reader's HTTP layer would report."""

    status: int
    headers: dict[str, str]
    body: bytes


class Fetcher(Protocol):
    """One GET against the origin under verification."""

    def get(self, path: str) -> FetchResult: ...


class HttpFetcher:
    """Real HTTP GETs — the S-mode staging origin (identity token via
    ``headers``) or a P-mode public origin. Loopback is expected for the
    composed fixture origins; hosted origins are the promotion legs'."""

    def __init__(
        self, base_url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers or {})
        self.timeout = timeout

    def get(self, path: str) -> FetchResult:
        url = f"{self.base_url}/{path.lstrip('/')}"
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                return FetchResult(resp.status, dict(resp.headers), resp.read())
        except urllib.error.HTTPError as exc:
            return FetchResult(exc.code, dict(exc.headers), exc.read())


def _index_bytes(path: Path) -> bytes | None:
    """The served bytes a §4.2 ``try_files $uri $uri/ =404`` resolves:
    the literal file, else ``<route>/index.html``, else None."""
    if path.is_file():
        return path.read_bytes()
    if path.is_dir():
        idx = path / "index.html"
        if idx.is_file():
            return idx.read_bytes()
    return None


#: The ``withdrawn_routes.conf`` deny line ``apply_withdrawals`` emits —
#: ``location = /alias { error_page 410 /conf/tombstone/<h>.<ext>; return 410; }``
#: — evaluated by nginx BEFORE any origin file or CDN access (P34.41).
_CONF_DENY_RE = re.compile(
    r"location\s*=\s*(\S+)\s*\{\s*error_page\s+410\s+(\S+)\s*;\s*return\s+410\s*;\s*\}"
)


def _parse_deny_map(conf: bytes | str) -> dict[str, str]:
    """``{alias: tombstone-body-path}`` out of a ``withdrawn_routes.conf``
    body — the exact-match deny map nginx evaluates before ``try_files``."""
    text = conf.decode("utf-8") if isinstance(conf, bytes) else conf
    return {m.group(1): m.group(2) for m in _CONF_DENY_RE.finditer(text)}


class TreeFetcher:
    """The fixture seam — answers GETs over a staged release *tree* with
    the §4.2 mapping the real nginx template renders:

    * ``/`` and every route outside the release namespaces resolve inside
      ``v/<latest-pub>/`` (the latest view is a root);
    * ``/r/<x>/``, ``/s/<x>/``, ``/releases/<x>/…`` resolve under the
      staged namespaces, gated by ``promoted`` exactly like the map
      (``default 0``) — ``staging=True`` never gates (GT-9);
    * ``/releases/``'s generated index set (``index.html``,
      ``catalog.json``, ``latest.json``) is served from the conf
      generation — the caller supplies those bytes through ``overrides``
      (absent → the routes fall through to the latest view, where the
      release-pipeline-owned paths are absent → 404);
    * ``X-SIG-Release``/``X-SIG-Conf-Gen`` ride every response — the env
      pair the §4.2 revision renders — supplied, never invented: a caller
      must pass them; the honest absence is an empty header, which the
      V4 check reads as the failure it is;
    * ``deny_conf`` supplies the generation's ``withdrawn_routes.conf`` —
      the exact-match deny map evaluates BEFORE ``try_files`` exactly like
      nginx (P34.41), so a denied alias answers 410 with that route's own
      ``sig.tombstone/1`` body from ``tombstone_root`` (default ``root``).

    Every row produced through this fetcher records
    ``origin_kind: "tree"`` — a fixture answer, never a hosted one.
    """

    def __init__(
        self,
        root: Path | str,
        latest_pub: str,
        *,
        promoted: frozenset[str] | None = None,
        staging: bool = False,
        release_header: str | None = None,
        conf_gen_header: str | None = None,
        overrides: dict[str, bytes] | None = None,
        extra_headers: dict[str, str] | None = None,
        deny_conf: bytes | str | None = None,
        tombstone_root: Path | str | None = None,
        tombstones: dict[str, bytes] | None = None,
    ) -> None:
        self.root = Path(root)
        self.latest_pub = latest_pub
        self.promoted = promoted
        self.staging = staging
        self.release_header = release_header
        self.conf_gen_header = conf_gen_header
        self.overrides = dict(overrides or {})
        self.extra_headers = dict(extra_headers or {})
        self.deny_map = _parse_deny_map(deny_conf) if deny_conf else {}
        self.tombstone_root = Path(tombstone_root) if tombstone_root is not None else self.root
        # prefetched ``conf/tombstone/<h>`` bodies — the GCS-store posture,
        # where no filesystem root exists to read them from.
        self.tombstones = dict(tombstones or {})

    # -- the §4.2 route → file map -------------------------------------- #

    def _resolve(self, path: str) -> Path | None:
        path = "/" + path.lstrip("/")
        m = re.match(r"^/(r|s|releases)/(p-[0-9a-f]+)(/.*)?$", path)
        if m:
            ns, pub, rest = m.group(1), m.group(2), m.group(3) or "/"
            if not self.staging and self.promoted is not None and pub not in self.promoted:
                return None  # the promoted map's `default 0` — 404 by construction
            return self.root / ns / pub / rest.lstrip("/")
        # the latest view — the site root is v/<latest-pub>/
        return self.root / "v" / self.latest_pub / path.lstrip("/")

    def get(self, path: str) -> FetchResult:
        path = "/" + path.lstrip("/")
        norm = path.split("#", 1)[0].split("?", 1)[0]
        headers: dict[str, str] = dict(self.extra_headers)
        if self.release_header is not None:
            headers["X-SIG-Release"] = self.release_header
        if self.conf_gen_header is not None:
            headers["X-SIG-Conf-Gen"] = self.conf_gen_header
        if self.staging:
            headers["X-Robots-Tag"] = "noindex"
        denied_body = self.deny_map.get(norm)
        if denied_body is not None:
            # the deny map matches BEFORE any origin file — same answer
            # nginx gives: 410 + the route's own sig.tombstone/1 body
            key = denied_body.lstrip("/")
            if key in self.tombstones:
                denied = self.tombstones[key]
            else:
                tomb = self.tombstone_root / key
                denied = tomb.read_bytes() if tomb.is_file() else b""
            return FetchResult(410, headers, denied)
        body = self.overrides.get(norm)
        if body is None:
            target = self._resolve(norm)
            body = _index_bytes(target) if target is not None else None
        if body is None:
            return FetchResult(404, headers, b"")
        return FetchResult(200, headers, body)


class LocalOriginServer:
    """Serve a :class:`TreeFetcher` on a loopback port — the axe leg needs
    a real URL; this is the same bytes over real HTTP, never a stand-in
    byte set. ``X-SIG-Release`` is the fetcher's recorded fixture header."""

    def __init__(self, fetcher: Fetcher) -> None:
        self.fetcher = fetcher
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    def __enter__(self) -> LocalOriginServer:
        fetcher = self.fetcher

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib name
                res = fetcher.get(self.path)
                self.send_response(res.status)
                for k, v in res.headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(res.body)))
                self.end_headers()
                self.wfile.write(res.body)

            def log_message(self, *_args: Any) -> None:
                return

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{port}"
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._server is not None:
            self._server.server_close()


# --------------------------------------------------------------------------- #
# The suite context — every input a check reads                                #
# --------------------------------------------------------------------------- #

#: ``Callable[[origin_url, paths], {path: [violation…]}] | None`` — the
#: axe runner seam. The default is the real playwright+axe subprocess
#: (:func:`playwright_axe`); ``None`` declares the runner unavailable,
#: which lands the axe leg as an honest ``skip`` (which blocks).
AxeRunner = Any  # Callable[[str, list[str]], dict[str, list[dict[str, Any]]] | None]


@dataclass
class VerifyContext:
    """Everything suite A reads. ``origin`` is the evidence label carried
    into every row (the URL or ``tree:<dir>``); ``origin_kind`` is
    ``http`` or ``tree`` — a tree run is a fixture answer, never a
    staging/public one."""

    mode: str  # "S" | "P"
    work_dir: Path
    pub: str
    fetcher: Fetcher
    origin: str
    origin_kind: str  # "http" | "tree"
    store: Any = None  # release_pipeline Store — V2 reads registry state
    declared_410: frozenset[str] = frozenset()  # withdrawn.conf route paths
    allowlist_path: Path | None = None
    disclosures_path: Path | None = None
    budgets_path: Path | None = None
    lhci_url_path: Path | None = None
    t1_entries_path: Path | None = None  # sig.t1-module-entries/1 (tests)
    script_hashes_path: Path | None = None  # sig.astro-runtime-script-hashes/1
    page_types: dict[str, str] | None = None  # injected route→type map (tests)
    axe_runner: AxeRunner = ...  # default playwright; None → skip leg
    axe_url: str | None = None  # served base URL the runner navigates
    repo_root: Path | None = None  # V2's git probes
    pushed: bool | None = None  # injected repo facts (fixtures)
    tree_clean: bool | None = None
    release_class: str | None = None  # "class_r" | "class_s"
    waivers: tuple[str, ...] = ()  # "V<n>=<readout-ref>" — Class S only
    now: datetime | None = None
    v1_sample: int | None = None  # P-mode artifact cap (default 200)
    v5_sample: int | None = None  # P-mode route cap (default 200)
    # -- suite B inputs (P35.58) --------------------------------------- #
    api_fetcher: Fetcher | None = None  # V7's served legs (S: sig-api-staging, P: live API)
    previous_dir: Path | None = None  # V14's baseline tree (the current latest's staged root)
    previous_pub: str | None = None  # V14's baseline pub — registry latest when unset
    covers: Any = None  # V9's boundary oracle — Callable[[claim, lat, lon], bool]
    quality_report: Any = None  # V15's sig.quality-report/1 — dict | str | Path
    v10_sample: int | None = None  # P-mode disposition-alias sample cap (default 20)
    cadence_path: Path | None = None  # P1's cadence-declaration leg (default ops/cadence.toml)


# --------------------------------------------------------------------------- #
# Shared page/scan helpers                                                     #
# --------------------------------------------------------------------------- #

_HTML_SUFFIXES = (".html",)


def _html_files(*roots: Path) -> Iterator[Path]:
    """Every emitted HTML page under the release namespaces — the crawl
    set V4/V5/V11/V13 share. Lazy: entries sort per directory as the walk
    reaches them, so the resident set is O(dir fan-out), never the
    whole-corpus ~1.28 M-Path sorted list per check that the release-scale
    tree suite was OS-killed holding (P37.65a finding 5)."""
    for root in roots:
        if root.is_dir():
            yield from _walk_sorted(root)


def _walk_sorted(directory: Path) -> Iterator[Path]:
    """Depth-first over ``directory``, yielding ``.html`` files only, one
    directory's entries resident at a time, in exactly ``sorted()`` order
    of their relative POSIX path STRINGS.

    Each directory's children sort by ``<name>/`` (directories) or
    ``<name>`` (files). That per-directory key orders siblings exactly as
    their full path strings order: a child name holds no ``/``, so the
    first character where two sibling keys differ is the first character
    where every path beneath them differs, and a key that is a proper
    prefix of its sibling's is a prefix of the sibling's paths too. So a
    name carrying a character below ``/`` (``-``, ``+``, ``,``, space,
    ``!``, ``.``) ranks before a same-stem directory's subtree:
    ``a-b.html`` < ``a.b.html`` < ``a/x.html``.

    This is NOT ``sorted(rglob)``: ``Path`` ordering compares parts lists,
    so there ``a/x.html`` ranks first (``"a" < "a-b.html"`` as a part) —
    the order the pre-P37.65a-finding-5 ``sorted(root.rglob("*"))`` crawl
    had. No digest or cross-ordering comparison consumes this order; it
    shows only in V4/V5/V6/V8/V11/V13 failure order and capped example
    lists, and in which ``index.html`` V11's axe leg scans (the first
    under ``s/<pub>/``). String order is kept so those match every
    recorded run since ``ba89427b``."""
    try:
        children = sorted(
            directory.iterdir(),
            key=lambda e: e.name + "/" if e.is_dir() else e.name,
        )
    except OSError:
        return
    for entry in children:
        if entry.is_dir():
            yield from _walk_sorted(entry)
        elif entry.suffix in _HTML_SUFFIXES:
            yield entry


#: The deepest witness depth any ``check_v5`` consumer takes —
#: ``sorted(referrers)[0]`` for a containment escape, ``[:2]`` for a dead
#: link's "linked from" evidence.
_WITNESS_CAP = 2


def _witness_add(
    bag: dict[str, list[str]], route: str, referrer: str, cap: int = _WITNESS_CAP
) -> None:
    """Accumulate ``referrer`` into ``bag[route]``, resident-bounded: keep
    only the ``cap`` smallest referrers — the exact prefix
    ``sorted(full_set)[:cap]`` would produce — without the full referrer
    set ever materialising (~25 M string pairs at release scale, the
    P37.65a finding-5 kill). Redundant referrers drop; a violation still
    surfaces with every witness its consumer would have shown."""
    witnesses = bag.get(route)
    if witnesses is None:
        bag[route] = [referrer]
        return
    if referrer in witnesses:
        return
    if len(witnesses) == cap and referrer >= witnesses[-1]:
        return
    bisect.insort(witnesses, referrer)
    if len(witnesses) > cap:
        witnesses.pop()


def _namespace_dirs(work_dir: Path, pub: str) -> dict[str, Path]:
    return {ns: work_dir / ns / pub for ns in ("r", "v", "s", "releases")}


class _TagCollector(HTMLParser):
    """Collect ``(tag, attrs)`` for every element that can carry a
    same-origin link or a resource reference — V5's crawl and V13's
    text-index share it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.data: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {k: v or "" for k, v in attrs}))

    def handle_data(self, data: str) -> None:
        self.data.append(data)


_LINK_ATTRS = ("href", "src", "action", "formaction", "poster")


def _page_links(text: str) -> list[tuple[str, str, dict[str, str]]]:
    """``(tag, attr, attrs)`` per link-carrying attribute — the tag keeps
    its attr map so ``rel="latest-version"`` is visible (V5's declared
    latest-version exception needs the element, not just the href)."""
    parser = _TagCollector()
    try:
        parser.feed(text)
    except Exception:  # noqa: BLE001 - malformed markup is a V5 finding
        return []
    out: list[tuple[str, str, dict[str, str]]] = []
    for tag, attrs in parser.tags:
        for attr in _LINK_ATTRS:
            if attrs.get(attr):
                out.append((tag, attr, attrs))
    return out


#: Activation-overlay routes a page may link before activation emits
#: them (D-P37.65a-9): ``_emit_overlay`` owns the ``releases/`` index set
#: + ``compat_index.json``; ``_emit_activation_metadata`` owns the
#: publication-bound descriptor + per-release DCAT dataset. Absent from
#: the staged tree by design — V5's dead-link leg resolves them by
#: contract (the same posture the exports link crawl gives them), counted
#: in evidence. Never the deny-gated ``releases/catalog.jsonld`` in
#: P-mode — the recorded D-P35.56-1 serving defect is never smoothed.
#: D-P37.65a-11: the bare ``releases`` route joins — the releases index
#: route itself is overlay-owned (the conf generation serves
#: ``releases/index.html``), so the directory link resolves by the same
#: contract as its ``index.html``.
_ACTIVATION_OVERLAY_ROUTES: frozenset[str] = frozenset(
    {
        "releases",
        "releases/index.html",
        "releases/catalog.json",
        "releases/catalog.jsonld",
        "compat_index.json",
    }
)
_ACTIVATION_OVERLAY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"releases/p-[0-9a-f]{64}/datapackage\.json"),
    re.compile(r"releases/p-[0-9a-f]{64}/catalog\.jsonld"),
)


def _overlay_or_shell_route(route: str, *, mode: str) -> bool:
    """Whether a same-origin route whose staged file is absent is still a
    designed resolution — an activation-overlay object the pipeline emits
    only at activation (``_ACTIVATION_OVERLAY_*``), so V5's dead-link leg
    and V1's ``link_crawl_failures`` read the same truth for the
    pre-activation corpus (D-P37.65a-9). The exemption is S-mode only:
    post-activation every linked route must answer for real — the
    recorded ``releases/catalog.jsonld`` deny-gate defect (D-P35.56-1)
    is never smoothed."""
    if mode != "S":
        return False
    norm = route.strip("/")
    return norm in _ACTIVATION_OVERLAY_ROUTES or any(
        p.fullmatch(norm) for p in _ACTIVATION_OVERLAY_PATTERNS
    )


def _served_route(file_path: Path, work_dir: Path, pub: str) -> str:
    """The site-root route a staged file answers at — the §4.2 layout:
    ``v/<pub>/x`` → ``/x``; ``r/``, ``s/``, ``releases/`` keep their
    prefixes."""
    rel = file_path.relative_to(work_dir).as_posix()
    parts = rel.split("/")
    if parts[0] == "v" and parts[1] == pub:
        route = "/" + "/".join(parts[2:])
    elif parts[0] in ("r", "s", "releases") and parts[1] == pub:
        route = "/" + rel
    else:
        route = "/" + rel
    if route.endswith("/index.html"):
        route = route[: -len("index.html")]
    return route


def _resolve_href(page_route: str, href: str) -> str | None:
    """Normalise one href to the absolute site route it resolves to, or
    ``None`` for non-same-origin targets (schemes, protocol-relative,
    fragments, queries)."""
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    path = href.split("#", 1)[0].split("?", 1)[0]
    if not path:
        return None
    if path.startswith("//"):
        return None
    first = path.split("/", 1)[0]
    if ":" in first:
        return None
    resolved = urljoin(page_route, path) if not path.startswith("/") else path
    resolved = unquote(resolved)
    if not resolved.startswith("/"):
        resolved = "/" + resolved
    # collapse . and .. deterministically
    parts: list[str] = []
    for seg in resolved.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return "/" + "/".join(parts) + ("/" if resolved.endswith("/") else "")


def _text_of(page_html: str) -> str:
    """De-tagged, entity-decoded, whitespace-collapsed text — the
    disclosure rendering check compares *text*, not markup."""
    parser = _TagCollector()
    try:
        parser.feed(page_html)
    except Exception:  # noqa: BLE001
        pass
    return " ".join(_html.unescape(" ".join(parser.data)).split())


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _descriptor(work_dir: Path, pub: str) -> dict[str, Any]:
    path = work_dir / "releases" / pub / "descriptor.json"
    if not path.is_file():
        raise VerifyError(f"{path} absent — the staged tree carries no descriptor")
    return _load_json(path)


def _integrity_artifacts(work_dir: Path) -> list[dict[str, Any]]:
    manifests = list(work_dir.glob("releases/*/integrity_manifest.json"))
    if len(manifests) != 1:
        raise VerifyError(
            f"expected exactly one integrity manifest under {work_dir}/releases/, "
            f"found {len(manifests)}"
        )
    return list((_load_json(manifests[0]).get("artifacts")) or [])


def _site_release(work_dir: Path, pub: str) -> dict[str, Any] | None:
    path = work_dir / "releases" / pub / "release.json"
    if path.is_file():
        return _load_json(path)
    root = work_dir / "release.json"
    return _load_json(root) if root.is_file() else None


def _stratified_sample(paths: list[str], rate: float) -> list[str]:
    """Deterministic stratified pick — strata are the two leading path
    segments (``r/<pub>/<comp>/`` etc.); each stratum contributes
    ``ceil(rate × n)`` entries chosen by sha256 order, so re-runs select
    identically."""
    strata: dict[str, list[str]] = {}
    for p in paths:
        strata.setdefault("/".join(p.split("/")[:3]), []).append(p)
    out: list[str] = []
    for _stratum, members in sorted(strata.items()):
        members = sorted(members, key=lambda p: _sha256(p.encode()))
        out.extend(members[: max(1, math.ceil(len(members) * rate))])
    return sorted(out)


# --------------------------------------------------------------------------- #
# The checks                                                                   #
# --------------------------------------------------------------------------- #


def check_v1(ctx: VerifyContext) -> dict[str, Any]:
    """Integrity — ``validate_release`` complete; the descriptor
    recomputes to the pub id; manifest artifacts fetched over the origin
    and sha256-matched (all under 1 MiB + the stratified 2 % sample of
    larger/record files; P mode: a 200-artifact sample)."""
    from exports.release import descriptor_sha256, validate_release

    t0 = time.monotonic()
    failures: list[str] = []
    evidence: dict[str, Any] = {}

    report = validate_release(ctx.work_dir)
    evidence["validation_state"] = report.state
    evidence["validation_failures"] = report.failures[:20]
    # D-P37.65a-18: the [:20] cap truncates — the honest count rides
    # beside the sample (the same ``failures_total`` contract V6
    # carries), so a machinery-mass class (the 13.4M v/ namespace
    # blind spot on p-9624930d) can never hide inside the cap again.
    evidence["failures_total"] = len(report.failures)
    evidence["artifacts_checked_local"] = report.artifacts_checked
    if report.state != "complete":
        failures.append(f"validate_release: {report.state} — {report.failures[:5]}")

    descriptor = _descriptor(ctx.work_dir, ctx.pub)
    recomputed = descriptor_sha256(descriptor)
    evidence["descriptor_recompute"] = recomputed
    if recomputed != ctx.pub.removeprefix("p-"):
        failures.append(f"descriptor recomputes to p-{recomputed[:12]}… not {ctx.pub[:16]}…")

    artifacts = _integrity_artifacts(ctx.work_dir)
    if ctx.mode == "P":
        cap = ctx.v1_sample or P_SAMPLE
        selected = sorted(artifacts, key=lambda a: _sha256(str(a.get("path")).encode()))[:cap]
        evidence["sample_rule"] = f"P-mode: first {cap} artifacts by sha256(path)"
    else:
        small = [a for a in artifacts if int(a.get("byte_size") or 0) < SMALL_ARTIFACT_BYTES]
        rest = [
            a
            for a in artifacts
            if int(a.get("byte_size") or 0) >= SMALL_ARTIFACT_BYTES
            or str(a.get("path", "")).startswith(f"r/{ctx.pub}/")
        ]
        sampled_paths = set(_stratified_sample([str(a["path"]) for a in rest], SAMPLE_RATE))
        # The checked set is the UNION small ∪ sample(rest): a small
        # record file (``r/<pub>/…`` under 1 MiB) sits in both halves, and
        # concatenating them fetched + hashed it twice — ``artifacts_fetched``
        # 474,189 > ``artifacts_total`` 464,973 on the eighth re-cut (9,216
        # double fetches). Each manifest entry is selected at most once; the
        # stratified pool and its picks are unchanged, so the checked set is
        # identical — only the duplicate fetches go.
        sampled = [a for a in rest if str(a["path"]) in sampled_paths]
        selected = small + [
            a for a in sampled if int(a.get("byte_size") or 0) >= SMALL_ARTIFACT_BYTES
        ]
        evidence["sample_picks"] = len(sampled)
        evidence["sample_picks_already_small"] = len(sampled) - (len(selected) - len(small))
        evidence["sample_rule"] = (
            f"S-mode: every artifact < {SMALL_ARTIFACT_BYTES} B + a stratified "
            f"{SAMPLE_RATE:.0%} sample of larger/record files (union — each "
            "artifact fetched at most once)"
        )
    evidence["artifacts_total"] = len(artifacts)
    evidence["artifacts_fetched"] = len(selected)

    mismatches: list[str] = []
    unfetchable: list[str] = []
    for art in selected:
        path = str(art["path"])
        res = ctx.fetcher.get(f"/{path}")
        if res.status != 200:
            unfetchable.append(f"{path}: HTTP {res.status}")
            continue
        if _sha256(res.body) != str(art.get("sha256")):
            mismatches.append(path)
    evidence["mismatched"] = mismatches[:20]
    evidence["unfetchable"] = unfetchable[:20]
    failures.extend(f"served bytes sha256 != manifest: {p}" for p in mismatches[:10])
    failures.extend(f"manifest artifact not served: {u}" for u in unfetchable[:10])

    return _row(
        "V1",
        ctx.mode,
        "fail" if failures else "pass",
        (
            f"validate_release={report.state}; {len(selected)}/{len(artifacts)} "
            f"artifacts fetched+hashed over {ctx.origin}"
        ),
        evidence=evidence,
        duration=time.monotonic() - t0,
    )


def check_v2(ctx: VerifyContext) -> dict[str, Any]:
    """Identity and clock — the v2 descriptor schema; environment
    ``production``; the 40-hex pushed clean commit; no ``0.0.0`` version;
    the §3.3 clock rules; a unique label; ``as_of_world`` strictly newer
    than the current latest's."""
    t0 = time.monotonic()
    descriptor = _descriptor(ctx.work_dir, ctx.pub)
    failures: list[str] = []
    skip_reasons: list[str] = []
    evidence: dict[str, Any] = {}

    failures.extend(RI.validate_descriptor(descriptor, now=ctx.now))
    env = descriptor.get("environment")
    if env != "production":
        failures.append(f"environment {env!r} != 'production'")

    # -- the live repo facts: pushed + clean are injected or probed — a
    #    fact that cannot be established is a skip leg, never assumed ---- #
    commit = str((descriptor.get("code") or {}).get("commit") or "")
    pushed = ctx.pushed
    tree_clean = ctx.tree_clean
    if ctx.repo_root is not None:
        if pushed is None:
            pushed = RI.commit_is_pushed(ctx.repo_root, commit)
        if tree_clean is None:
            tree_clean = RI.probe_repo_state(ctx.repo_root).clean
        evidence["repo_facts_source"] = f"git probe {ctx.repo_root}"
    elif pushed is not None or tree_clean is not None:
        evidence["repo_facts_source"] = "injected (fixture — recorded, not probed)"
    else:
        evidence["repo_facts_source"] = "unavailable"
    if pushed is None:
        skip_reasons.append("commit-pushed fact unverifiable (no repo root / git cannot answer)")
    if tree_clean is None and (descriptor.get("code") or {}).get("tree") in (None, "unknown"):
        skip_reasons.append(
            "tree-clean fact unverifiable (no repo root, no injected fact, descriptor records none)"
        )

    # -- registry state: label uniqueness + the monotonic rule ---------- #
    latest_as_of: str | None = None
    label_failures: list[str] = []
    if ctx.store is None:
        skip_reasons.append("no registry store — label uniqueness + monotonicity unevaluable")
    else:
        labels_body = ctx.store.read("registry/labels.json")
        if labels_body is None:
            skip_reasons.append("registry/labels.json absent — label uniqueness unevaluable")
        else:
            labels_doc = json.loads(labels_body)
            bound = {
                str(e.get("publication_id"))
                for e in labels_doc.get("labels") or []
                if e.get("label") == descriptor.get("label")
            }
            evidence["label_bound_to"] = sorted(bound)
            if bound and bound != {ctx.pub}:
                label_failures.append(
                    f"label {descriptor.get('label')!r} is bound to "
                    f"{sorted(bound)} — not unique to {ctx.pub}"
                )
        latest_body = ctx.store.read("registry/latest.json")
        catalog_body = ctx.store.read("registry/catalog.json")
        if latest_body is not None:
            latest = json.loads(latest_body)
            latest_pub = str(latest.get("publication_id") or "")
            catalog = json.loads(catalog_body) if catalog_body else {}
            for e in catalog.get("entries") or catalog.get("publications") or []:
                if e.get("publication_id") == latest_pub:
                    latest_as_of = e.get("as_of_world") or (
                        (e.get("compat") or {}).get("as_of_world")
                    )
            if latest_as_of is None:
                desc_body = ctx.store.read(f"staged/releases/{latest_pub}/descriptor.json")
                if desc_body:
                    latest_as_of = (
                        str((json.loads(desc_body).get("snapshot") or {}).get("as_of_world") or "")
                        or None
                    )
            if latest_as_of is None:
                skip_reasons.append(
                    f"latest.json names {latest_pub[:16]}… but its as_of_world is unresolvable"
                )
            evidence["latest_publication_id"] = latest_pub
            evidence["latest_as_of_world"] = latest_as_of
        else:
            evidence["latest_publication_id"] = None  # first release — vacuous

    # promotion_refusals() is the SIG-REL-002 gate — schema/commit/tree/
    # pushed/label/versions/monotonic refusals. repo_root stays None here:
    # this check probes the facts itself (above) so the fact source lands
    # in the evidence, and an unanswerable fact is a recorded skip — never
    # an assumed pass.
    refusals = RI.promotion_refusals(
        descriptor,
        tree_clean=tree_clean,
        pushed=pushed,
        previous_as_of_world=latest_as_of,
    )
    if latest_as_of is not None:
        # strict monotonicity for a fresh promotion — promotion_refusals
        # only refuses a strictly earlier world (a same-instant re-cut is
        # the rollback path's); a same-instant *new* release is not
        # promotable through this verb.
        world = (descriptor.get("snapshot") or {}).get("as_of_world")
        w, p = RI.parse_instant(world), RI.parse_instant(latest_as_of)
        if w is not None and p is not None and w <= p:
            failures.append(
                f"as_of_world {world!r} is not strictly later than the current "
                f"latest's {latest_as_of!r}"
            )
    failures.extend(refusals)
    failures.extend(label_failures)

    # -- §3.3 rule 4: no emitted date later than built_at over the stamp
    #    surfaces (descriptor, manifests, landings, every rendered page)
    built_dt = RI.parse_instant((descriptor.get("build") or {}).get("built_at"))
    if built_dt is not None:
        scan: list[Path] = []
        for rel in (
            f"releases/{ctx.pub}/descriptor.json",
            f"releases/{ctx.pub}/catalog_entry.json",
            f"releases/{ctx.pub}/release.json",
            "release.json",
            "release/build_report.json",
        ):
            f_path = ctx.work_dir / rel
            if f_path.is_file():
                scan.append(f_path)
        for ns, root in _namespace_dirs(ctx.work_dir, ctx.pub).items():
            # record payload JSON under r/ is data, not a stamp surface;
            # everything rendered (html) and all v//s//releases metadata is.
            for f_path in sorted(root.rglob("*")) if root.is_dir() else []:
                if f_path.suffix == ".html" or (f_path.suffix == ".json" and ns != "r"):
                    scan.append(f_path)
        failures.extend(RI.emitted_file_date_failures(scan, built_dt))
        evidence["emitted_date_files_scanned"] = len(scan)

    legs = ["fail" if failures else "pass"] + ["skip" for _ in skip_reasons]
    status = _aggregate(legs)
    detail = f"descriptor {env or '?'} · {len(failures)} refusal(s)" + (
        f" · {len(skip_reasons)} unevaluable leg(s)" if skip_reasons else ""
    )
    evidence["failures"] = failures[:30]
    evidence["skipped_legs"] = skip_reasons
    return _row("V2", ctx.mode, status, detail, evidence=evidence, duration=time.monotonic() - t0)


def check_v3(ctx: VerifyContext) -> dict[str, Any]:
    """Allow-list and absence — the ``v/<pub>/`` + ``s/<pub>/`` route sets
    equal ``ops/public_routes.toml`` (§5.4: ``release.json`` joins the
    allowed top level inside the namespaces); the content assertions run
    over both trees; the denied routes answer 404 on the origin."""
    t0 = time.monotonic()
    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}

    allowlist = _publish.load_allowlist(ctx.allowlist_path)
    evidence["allowlist"] = str(ctx.allowlist_path or _publish.DEFAULT_ALLOWLIST_PATH)
    # §5.4's effective top-level sets: the committed list plus the
    # additions the release model names — ``release.json`` rides inside
    # both namespaces; ``provenance.jsonld`` joins them on the same
    # convention (D-P37.65a-11, signed disposition cce12504 — the immutable
    # copy inside the release namespace dropped at each tree's root, the
    # dictionary page's linked target); the latest view additionally
    # carries the activation overlay objects (the ``/entity/<t>/<id>/``
    # per-release stubs and the ``compat_index.json`` copy —
    # nginx.conf:229 "the /entity/ stubs live in this tree"; the snapshot
    # tree is the frozen rendering — a mutable overlay alias under
    # s/<pub>/ is exactly what V3 exists to flag).
    allowed_v = _publish.PublicAllowlist(
        top_level=allowlist.top_level
        | {"release.json", "entity", "compat_index.json", "provenance.jsonld"},
        denied_routes=allowlist.denied_routes,
        required=allowlist.required,
    )
    # the snapshot additionally carries ``page_index.json`` — the J3 §8.1
    # withdrawal index ``assemble_site_trees`` writes (P36.66b; V10 reads
    # ``s/`` + ``v/`` pages through it): pipeline-emitted like
    # ``release.json``, so allow-listed, never ``required``.
    allowed_s = _publish.PublicAllowlist(
        top_level=allowlist.top_level | {"release.json", "provenance.jsonld", "page_index.json"},
        denied_routes=allowlist.denied_routes,
        required=allowlist.required,
    )
    ns_dirs = _namespace_dirs(ctx.work_dir, ctx.pub)
    for ns, allowed in (("v", allowed_v), ("s", allowed_s)):
        root = ns_dirs[ns]
        if not root.is_dir():
            failures.append(
                f"{ns}/{ctx.pub}/ absent — the route set cannot equal the "
                "allow-list (G3 §5.2: the build emits both site trees)"
            )
            continue
        try:
            _publish.assert_allowlisted_tree(root, allowed)
        except _publish.PublishError as exc:
            failures.append(f"{ns}/{ctx.pub}: {exc}")
        try:
            _publish.assert_public_tree_content(root)
        except _publish.PublishError as exc:
            failures.append(f"{ns}/{ctx.pub}: {exc}")

    # presentation/ is the fixture-export harness's demo data — banned
    # anywhere in the publish set, by name.
    for p in sorted(ctx.work_dir.rglob("*")):
        if p.is_file() and "presentation" in p.relative_to(ctx.work_dir).parts:
            failures.append(f"{p.relative_to(ctx.work_dir)}: presentation/ segment")

    # denied routes — the toml's [[denied]] set minus /releases/ (the
    # release pipeline owns that prefix per G3 §5.4 — it is a live route
    # on this surface, recorded, not probed) plus an unpromoted pub's.
    denied = [d for d in allowlist.denied_routes if d != "/releases/"]
    other_pub = "p-" + ("f" * 64 if ctx.pub != "p-" + "f" * 64 else "e" * 64)
    denied.append(f"/r/{other_pub}/")
    probed: list[dict[str, Any]] = []
    for route in denied:
        res = ctx.fetcher.get(route)
        probed.append({"route": route, "status": res.status})
        if res.status != 404:
            failures.append(f"denied route {route} answered {res.status}, expected 404")
    evidence["denied_probes"] = probed
    evidence["denied_excluded"] = ["/releases/ — the release pipeline owns it (G3 §5.4)"]

    status = _aggregate(["fail" if failures else "pass"] + ["skip" for _ in skips])
    evidence["failures"] = failures[:30]
    return _row(
        "V3",
        ctx.mode,
        status,
        f"allow-list + {len(probed)} denied probes on {ctx.origin}"
        + (f" — {len(failures)} violation(s)" if failures else ""),
        evidence=evidence,
        duration=time.monotonic() - t0,
    )


_STAMP_META_RE = re.compile(r'<meta\s+name="sig-release"\s+content="([^"]*)"')
_DESCRIBEDBY_RE = re.compile(r'<link\s+rel="describedby"[^>]*href="([^"]*)"')
#: The visible stamp paragraph under either chrome generation: the
#: exports archive chrome's ``<p class="stamp">`` and the Astro
#: full-chrome footer's ``<p class="sig-stamp" data-testid="page-stamp">``
#: (P34.13). ``class="stamp mut"`` and the ``sig-footer__stamp`` pair are
#: deliberately unmatched — the count stays exactly 1 where the contract
#: binds.
_STAMP_BLOCK_RE = re.compile(r'<p class="(?:sig-)?stamp"')


def check_v4(ctx: VerifyContext) -> dict[str, Any]:
    """Stamp and manifest — crawl every HTML page: exactly one
    ``sig-release`` meta + one ``describedby`` link whose values equal
    ``release.json``'s; the visible stamp names the same label/pub/
    commit/as-of; ``X-SIG-Release`` rides every response (P mode: equals
    ``latest.json``'s ``<label> <pub>``)."""
    t0 = time.monotonic()
    site = _site_release(ctx.work_dir, ctx.pub)
    if site is None:
        return _row(
            "V4",
            ctx.mode,
            "skip",
            "no release.json in the tree — the stamp's machine twin is absent",
            evidence={"release_json": None},
            duration=time.monotonic() - t0,
        )
    label = str(site.get("label") or "")
    commit = str((site.get("code") or {}).get("commit") or "")
    expected_header = f"{label} {ctx.pub}"
    latest_header: str | None = None
    if ctx.mode == "P":
        res = ctx.fetcher.get("/releases/latest.json")
        if res.status != 200:
            return _row(
                "V4",
                ctx.mode,
                "skip",
                f"/releases/latest.json unanswered ({res.status}) on {ctx.origin} — "
                "the P-mode header contract is unevaluable",
                evidence={"latest_probe": res.status},
                duration=time.monotonic() - t0,
            )
        latest = json.loads(res.body)
        latest_header = f"{latest.get('label')} {latest.get('publication_id')}"
        if latest.get("publication_id") != ctx.pub:
            return _row(
                "V4",
                ctx.mode,
                "fail",
                f"latest.json names {latest.get('publication_id')} — not the candidate {ctx.pub}",
                evidence={"latest": latest},
                duration=time.monotonic() - t0,
            )
    want_header = latest_header or expected_header

    failures: list[str] = []
    fetched = 0
    crawled = 0
    for page in _html_files(*_namespace_dirs(ctx.work_dir, ctx.pub).values()):
        crawled += 1
        route = _served_route(page, ctx.work_dir, ctx.pub)
        res = ctx.fetcher.get(route)
        if res.status != 200:
            failures.append(f"{route}: served {res.status} — a staged page must answer")
            continue
        fetched += 1
        body = res.body.decode("utf-8", errors="replace")
        metas = _STAMP_META_RE.findall(body)
        if len(metas) != 1:
            failures.append(f"{route}: {len(metas)} sig-release meta stamps (need exactly 1)")
        elif metas[0] != expected_header:
            failures.append(f"{route}: stamp names {metas[0]!r}, expected {expected_header!r}")
        links = _DESCRIBEDBY_RE.findall(body)
        # The release-identity describedby — exactly one, naming a
        # release.json whose fields equal the staged release.json's.
        identity = [h for h in links if h.endswith("release.json")]
        if len(identity) != 1:
            failures.append(
                f"{route}: {len(identity)} release.json describedby links "
                f"of {len(links)} (need exactly 1)"
            )
        else:
            href = identity[0]
            rj = ctx.fetcher.get(_resolve_href(route, href) or href)
            if rj.status != 200:
                failures.append(f"{route}: describedby {href} answers {rj.status}")
            else:
                doc = json.loads(rj.body)
                for fld in ("label", "publication_id", "as_of_world"):
                    if str(doc.get(fld)) != str(site.get(fld)):
                        failures.append(
                            f"{route}: release.json {fld} {doc.get(fld)!r} != {site.get(fld)!r}"
                        )
                if (doc.get("code") or {}).get("commit") != commit:
                    failures.append(f"{route}: release.json commit mismatch")
        # P35.39 (D-P37.65a-9): any non-identity describedby is the
        # publication-bound Frictionless descriptor — where emitted (the
        # Astro stamp rides one on every page) it must resolve to the
        # candidate's own datapackage route, asserted by contract never
        # fetched: the target is an activation-overlay object that cannot
        # exist pre-activation. Archive-chrome pages legitimately carry
        # the identity link alone.
        expected_dp = f"/releases/{ctx.pub}/datapackage.json"
        for h in links:
            if h.endswith("release.json"):
                continue
            if _resolve_href(route, h) != expected_dp:
                failures.append(
                    f"{route}: describedby href {h!r} is not the candidate's {expected_dp}"
                )
        # The visible stamp block + its named fields bind where the
        # footer actually renders: the Astro ``data-sig-chrome="full"``
        # pages and the archive chrome (no attribute). Error/minimal/
        # print pages carry the machine stamp only — D-P37.65a-6's chrome
        # scope, applied to V4's legs here (D-P37.65a-9).
        stamp_bound = bool(_FULL_CHROME_RE.search(body)) or not _CHROME_ATTR_RE.search(body)
        blocks = len(_STAMP_BLOCK_RE.findall(body))
        if stamp_bound and blocks != 1:
            failures.append(f"{route}: {blocks} visible stamp blocks (need exactly 1)")
        for needle, what in (
            (label, "label"),
            (ctx.pub[:10], "publication id short form"),
        ):
            if needle and needle not in body:
                failures.append(f"{route}: stamp omits the {what} ({needle!r})")
        if stamp_bound and commit[:8] and commit[:8] not in body:
            failures.append(f"{route}: stamp omits the commit8 ({commit[:8]!r})")
        hdr = res.headers.get("X-SIG-Release") or res.headers.get("x-sig-release")
        if hdr is None:
            failures.append(f"{route}: no X-SIG-Release header")
        elif ctx.mode == "P" and hdr != want_header:
            failures.append(f"{route}: X-SIG-Release {hdr!r} != latest.json's {want_header!r}")
        elif ctx.mode == "S" and hdr != expected_header:
            failures.append(f"{route}: X-SIG-Release {hdr!r} != {expected_header!r}")

    evidence = {
        "pages_crawled": crawled,
        "pages_fetched": fetched,
        "expected_header": expected_header,
        "failures": failures[:30],
    }
    return _row(
        "V4",
        ctx.mode,
        "fail" if failures else "pass",
        f"{fetched}/{crawled} pages crawled on {ctx.origin} — "
        f"{len(failures)} stamp/header violation(s)",
        evidence=evidence,
        duration=time.monotonic() - t0,
    )


def check_v5(ctx: VerifyContext) -> dict[str, Any]:
    """Link crawl and containment — every same-origin href answers 200 or
    a declared 410; no ``s/<pub>/`` link escapes its prefix except to
    ``/r/<pub>/``, ``/releases/`` and declared latest-version targets."""
    t0 = time.monotonic()
    failures: list[str] = []
    evidence: dict[str, Any] = {}
    ns = _namespace_dirs(ctx.work_dir, ctx.pub)

    # route -> the ≤2 smallest page routes linking it (bounded-resident —
    # consumers take ≤2 witnesses, so the full referrer set never
    # materialises: O(routes), not O(edges); P37.65a finding 5)
    links: dict[str, list[str]] = {}
    containment_targets: dict[str, list[str]] = {}  # route -> the smallest referrer
    for page in _html_files(*ns.values()):
        page_route = _served_route(page, ctx.work_dir, ctx.pub)
        try:
            text = page.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            failures.append(f"{page_route}: unreadable html")
            continue
        for _tag, _attr, attrs in _page_links(text):
            href = next(attrs[a] for a in _LINK_ATTRS if attrs.get(a))
            route = _resolve_href(page_route, href)
            if route is None:
                continue
            _witness_add(links, route, page_route)
            if page_route.startswith(f"/s/{ctx.pub}/"):
                _witness_add(containment_targets, route, page_route, cap=1)

    # -- containment (§5.3): a /s/<pub>/ page's links stay inside the
    #    snapshot prefix except /r/<pub>/, /releases/ and the declared
    #    latest-version targets ----------------------------------------- #
    latest_version_targets: set[str] = set()
    for page in _html_files(*ns.values()):
        if not _served_route(page, ctx.work_dir, ctx.pub).startswith(f"/s/{ctx.pub}/"):
            continue
        text = page.read_text(encoding="utf-8", errors="replace")
        for _tag, _attr, attrs in _page_links(text):
            if "latest-version" in (attrs.get("rel") or ""):
                for a in _LINK_ATTRS:
                    if attrs.get(a):
                        rt = _resolve_href(_served_route(page, ctx.work_dir, ctx.pub), attrs[a])
                        if rt:
                            latest_version_targets.add(rt)
    escapes: list[str] = []
    allowed_roots = _containment_roots(ctx.pub)
    for route, from_pages in sorted(containment_targets.items()):
        if route in latest_version_targets:
            continue
        if any(route.startswith(r) or route == r.rstrip("/") for r in allowed_roots):
            continue
        escapes.append(f"{from_pages[0]} → {route}")
    failures.extend(f"containment escape: {e}" for e in escapes[:20])
    evidence["containment_escapes"] = escapes[:20]
    evidence["latest_version_targets"] = sorted(latest_version_targets)

    # -- every same-origin href → 200 or a declared 410 ------------------ #
    routes = sorted(links)
    if ctx.mode == "P" and len(routes) > (ctx.v5_sample or P_SAMPLE):
        cap = ctx.v5_sample or P_SAMPLE
        routes = sorted(routes, key=lambda r: _sha256(r.encode()))[:cap]
        evidence["sample_rule"] = f"P-mode: {cap} routes by sha256 order"
    bad: list[str] = []
    dead_map: dict[int, list[str]] = {}
    contract_resolved: list[str] = []
    for route in routes:
        res = ctx.fetcher.get(route)
        if res.status == 200:
            continue
        if res.status == 410 and route in ctx.declared_410:
            continue
        if _overlay_or_shell_route(route, mode=ctx.mode):
            # the route is owned by the activation overlay or the site
            # shell — the pipeline emits it at activation or serves it
            # outside the release namespaces, so an absent staged file is
            # a designed resolution, never a dead link (D-P37.65a-9; the
            # same set the exports link crawl resolves by contract).
            # Counted in evidence, never silent.
            contract_resolved.append(route)
            continue
        bad.append(f"{route} → {res.status} (linked from {links[route]})")
        dead_map.setdefault(res.status, []).append(route)
    failures.extend(bad[:20])
    evidence["links_total"] = len(links)
    evidence["links_fetched"] = len(routes)
    evidence["dead_or_undeclared"] = dead_map
    evidence["declared_410"] = sorted(ctx.declared_410)
    evidence["contract_resolved"] = sorted(contract_resolved)

    return _row(
        "V5",
        ctx.mode,
        "fail" if failures else "pass",
        f"{len(routes)}/{len(links)} same-origin routes fetched on {ctx.origin}; "
        f"{len(escapes)} containment escape(s); {len(bad)} dead link(s)",
        evidence=evidence,
        duration=time.monotonic() - t0,
    )


def _page_types_map(ctx: VerifyContext, ns: str) -> dict[str, str] | None:
    """``route → page type`` from the namespace's emitted
    ``page-types.json`` (sig.page-types-manifest/1). Injected maps (tests)
    take precedence; an absent manifest returns ``None`` and V11 treats
    every page as a content page — the fail-closed classification."""
    if ctx.page_types is not None:
        return ctx.page_types
    manifest = ctx.work_dir / ns / ctx.pub / "page-types.json"
    if not manifest.is_file():
        return None
    doc = _load_json(manifest)
    out: dict[str, str] = {}
    for r in doc.get("routes") or []:
        out[str(r.get("path"))] = str(r.get("type"))
    return out


def _page_patterns_map(ctx: VerifyContext, ns: str) -> dict[str, str] | None:
    """``route → classifying registry pattern`` from the namespace's emitted
    ``page-types.json``, or ``None`` when the manifest is absent or tests
    inject a type map. ADR-257 class rows bind through it."""
    if ctx.page_types is not None:
        return None
    manifest = ctx.work_dir / ns / ctx.pub / "page-types.json"
    if not manifest.is_file():
        return None
    doc = _load_json(manifest)
    return {
        str(r.get("path")): str(r.get("pattern"))
        for r in doc.get("routes") or []
        if r.get("pattern") is not None
    }


def _page_budgets(ctx: VerifyContext) -> dict[str, Any] | None:
    path = ctx.budgets_path or (
        Path(__file__).resolve().parents[3] / "web/tests/e2e/page-budgets.json"
    )
    return _load_json(path) if path.is_file() else None


def _t1_module_entries(ctx: VerifyContext) -> frozenset[str]:
    """The ``sig.t1-module-entries/1`` allow-list — the ``/_kit/sig-*.js``
    module srcs ADR-224 admits page-locally on T1 (the UXK0-4 kit). V11
    reads the same committed file ``script-policy.spec.ts`` binds, never
    its own copy; an absent or unreadable file fails closed (empty set —
    every script on T1 stays a violation)."""
    path = ctx.t1_entries_path or (
        Path(__file__).resolve().parents[3] / "web/tests/e2e/t1-module-entries.json"
    )
    if not path.is_file():
        return frozenset()
    try:
        doc = _load_json(path)
    except (OSError, ValueError):
        return frozenset()
    return frozenset(str(e) for e in doc.get("entries") or [])


def _bootstrap_script_hashes(ctx: VerifyContext) -> frozenset[str]:
    """The ``sig.astro-runtime-script-hashes/1`` recorded inline-script
    sha256 set — the Astro bootstrap bodies the e2e script policy admits
    on T1/T2. Same fail-closed posture as the entries list."""
    path = ctx.script_hashes_path or (
        Path(__file__).resolve().parents[3] / "web/tests/e2e/astro-runtime-script-hashes.json"
    )
    if not path.is_file():
        return frozenset()
    try:
        doc = _load_json(path)
    except (OSError, ValueError):
        return frozenset()
    return frozenset(str(h) for h in doc.get("hashes") or {})


#: ``(attrs, body)`` per ``<script>`` element — the same pair
#: ``script-policy-check.ts``'s ``scriptsOf`` yields (src'd module mounts
#: and inline bootstrap bodies both recognised).
_SCRIPT_ELEMENT_RE = re.compile(
    r"<script\b([^>]*)>([\s\S]*?)</script>|<script\b([^>]*)/>",
    re.IGNORECASE,
)
_SCRIPT_OPEN_RE = re.compile(r"<\s*script\b", re.IGNORECASE)


def _script_elements(text: str) -> list[tuple[str | None, str]]:
    """Every ``<script>`` element in a served page as ``(attrs, body)``.
    A ``<script`` open the element pattern cannot pair (an unclosed or
    malformed tag) is appended as ``(None, "")`` — unclassifiable, so it
    stays a violation under the T0/T1 legs rather than dropping silent."""
    elements: list[tuple[str | None, str]] = [
        (m.group(1) or m.group(3) or "", m.group(2) or "")
        for m in _SCRIPT_ELEMENT_RE.finditer(text)
    ]
    unpaired = len(_SCRIPT_OPEN_RE.findall(text)) - len(elements)
    elements.extend((None, "") for _ in range(max(0, unpaired)))
    return elements


def _script_attr(attrs: str, name: str) -> str | None:
    m = re.search(rf"\b{name}\s*=\s*[\"']([^\"']+)[\"']", attrs, re.IGNORECASE)
    return m.group(1) if m else None


def _t1_script_admitted(
    attrs: str | None,
    body: str,
    entries: frozenset[str],
    inline_hashes: frozenset[str],
    *,
    base: str = "",
) -> bool:
    """Whether a ``<script>`` element is a legal T1 page-local mount — the
    same admission ``script-policy.spec.ts`` applies (ADR-224): a
    ``type="module"`` element whose ``src`` is a registered
    ``sig.t1-module-entries/1`` entry, or an inline body hashing to a
    recorded Astro bootstrap (``sig.astro-runtime-script-hashes/1``).

    ``base`` is the snapshot page's own ``/s/<pub>`` mount: its scripts are
    emitted base-prefixed, so exactly ``<base>`` + a registered entry is the
    admitted src there and the unprefixed form is not (D-P37.65a-13)."""
    if attrs is None:
        return False
    src = _script_attr(attrs, "src")
    if src is not None:
        if (_script_attr(attrs, "type") or "").lower() != "module":
            return False
        return any(src == base + entry for entry in entries)
    return hashlib.sha256(body.encode("utf-8")).hexdigest() in inline_hashes


#: The route-class patterns a ``measured_gaps`` row's ``route`` may name,
#: and the release-tree page family each binds. ``/r/**`` is the page-type
#: registry's T0 record class — the emitted per-record dossiers live at
#: ``/r/<pub>/c/<comp>/entity/<type>/<id>/``; ADR-254 records the gap on
#: that dossier family only — the browse/jurisdiction/compartment/
#: evidence index furniture under ``/r/`` keeps the ratified ceiling. A
#: class pattern this table does not know binds NOTHING — fail closed:
#: an unregistered class can never widen the accommodation silently.
_GAP_CLASS_BINDERS: dict[str, re.Pattern[str]] = {
    "/r/**": re.compile(r"^/r/[^/]+/c/[^/]+/entity/[^/]+/[^/]+/"),
}


def _registry_pattern_matches(pattern: str, route: str) -> bool:
    """Whether a page-type registry pattern matches ``route`` — the match half
    of ``web/src/lib/page-types.ts`` (``parsePattern`` + ``coverageVector``):
    ``*`` is one segment, a single ``**`` spans zero or more, the rest are
    literal segments. Specificity between patterns is not decided here."""
    pat = [s for s in pattern.split("/") if s]
    segs = [s for s in route.split("/") if s]
    if pat.count("**") > 1:
        return False

    def _seg_ok(p: str, seg: str | None) -> bool:
        return seg is not None and (p == "*" or p == seg)

    if "**" not in pat:
        return len(pat) == len(segs) and all(_seg_ok(p, g) for p, g in zip(pat, segs, strict=True))
    at = pat.index("**")
    head, tail = pat[:at], pat[at + 1 :]
    if len(segs) < len(head) + len(tail):
        return False
    tail_segs = segs[len(segs) - len(tail) :] if tail else []
    return all(_seg_ok(p, g) for p, g in zip(head, segs, strict=False)) and all(
        _seg_ok(p, g) for p, g in zip(tail, tail_segs, strict=True)
    )


def _gap_route_binds(gap_route: str, route: str, page_pattern: str | None = None) -> bool:
    """Whether a ``measured_gaps`` row's ``route`` binds ``route`` — an
    exact route, or a registered route-class pattern. ``/r/**`` keeps its
    record-dossier binder (ADR-254: the browse and index pages under ``/r/``
    keep the ratified ceiling). Any other class row (ADR-257) binds exactly
    the pages the site's page-type manifest classifies under that pattern
    (``page_pattern``); a release-tree page the manifest does not list falls
    back to the registry's match semantics."""
    if "*" in gap_route:
        pat = _GAP_CLASS_BINDERS.get(gap_route)
        if pat is not None:
            return pat.match(route) is not None
        if page_pattern is not None:
            return page_pattern == gap_route
        return _registry_pattern_matches(gap_route, route)
    return gap_route == route


def _document_gap_rows(budgets: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """The ``(index, row)`` pairs of ``measured_gaps`` entries evaluable on
    this leg's static ``documentMaxBytes`` measure — prefiltered once so a
    ~1 M-page scan never re-reads every row per page. A row is evaluable
    only when it describes the same quantity the leg measures:
    ``measure: "wire"`` rows name a transferred-byte quantity ``st_size``
    cannot evaluate (the wire suite owns them), and a ``fixtures``-scoped
    row describes the demo corpus — the release tree is the real export
    corpus (the ``v/``/``s/`` dists are ``SIG_DATA_SOURCE=export`` builds
    at real scale), so unscoped, ``export``- and ``national``-scoped rows
    bind."""
    out: list[tuple[int, dict[str, Any]]] = []
    for i, g in enumerate(budgets.get("measured_gaps") or []):
        if not isinstance(g, dict):
            continue
        if g.get("metric") != "documentMaxBytes":
            continue
        if g.get("measure") == "wire":
            continue
        if g.get("data_source") not in (None, "export", "national"):
            continue
        out.append((i, g))
    return out


def _document_gap(
    gaps: list[tuple[int, dict[str, Any]]], route: str, page_pattern: str | None = None
) -> tuple[int | None, dict[str, Any] | None]:
    """The evaluable ``measured_gaps`` row whose route binds ``route``, or
    ``(None, None)`` — an uncovered page keeps the ratified ceiling
    verbatim. A source-scoped row (``export``/``national``) outranks an
    unscoped one — the same ``find(scoped) ?? find(unscoped)`` precedence
    the wire evaluator applies."""
    unscoped: tuple[int, dict[str, Any]] | None = None
    for i, g in gaps:
        if not _gap_route_binds(str(g.get("route") or ""), route, page_pattern):
            continue
        if g.get("data_source") is not None:
            return i, g
        if unscoped is None:
            unscoped = (i, g)
    return unscoped if unscoped is not None else (None, None)


def _lhci_urls(ctx: VerifyContext) -> list[str]:
    path = ctx.lhci_url_path or (Path(__file__).resolve().parents[3] / "web/lighthouserc.json")
    if not path.is_file():
        return []
    try:
        doc = _load_json(path)
    except ValueError:
        return []
    return [str(u) for u in ((doc.get("ci") or {}).get("collect") or {}).get("url") or []]


def playwright_axe(
    origin_url: str, paths: list[str], *, timeout: float | None = None
) -> dict[str, list[dict[str, Any]]] | None:
    """Run axe-core over ``paths`` on ``origin_url`` through the committed
    playwright+axe deps (``web/node_modules``) — a real browser scan,
    never a stub. ``None`` when node, the script or ``web/node_modules``
    is absent: that absence is an honest skip upstream, never an
    invented pass.

    A runner that IS present but does not produce a result (non-zero
    exit, timeout, unparseable stdout, OS error) raises
    :class:`AxeRunFailed` carrying the exit code / timeout and the tail
    of its stderr — the skip row then records *why* the leg did not run
    (D-P37.65a-1 ninth candidate: the bare "unavailable" reason left the
    cause unmeasurable). ``timeout`` defaults to
    :func:`axe_timeout_s` — scaled to the page count, since the scan
    shares the machine with the rest of a national-scale suite."""
    node = shutil.which("node")
    web_dir = Path(__file__).resolve().parents[3] / "web"
    script = web_dir / "scripts" / "axe_scan.mjs"
    if node is None or not script.is_file() or not (web_dir / "node_modules").is_dir():
        return None
    limit = axe_timeout_s(len(paths)) if timeout is None else timeout
    try:
        out = subprocess.run(
            [node, str(script), origin_url, *paths],
            cwd=str(web_dir),
            capture_output=True,
            text=True,
            timeout=limit,
        )
    except subprocess.TimeoutExpired as exc:
        raise AxeRunFailed(f"timed out after {limit:.0f}s", _tail(exc.stderr)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise AxeRunFailed(f"could not run node: {type(exc).__name__}: {exc}", "") from exc
    if out.returncode != 0:
        raise AxeRunFailed(f"exit {out.returncode}", _tail(out.stderr))
    try:
        doc = json.loads(out.stdout)
    except ValueError as exc:
        raise AxeRunFailed("stdout is not the axe_scan JSON document", _tail(out.stderr)) from exc
    results = doc.get("results") if isinstance(doc, dict) else None
    if not isinstance(results, dict):
        raise AxeRunFailed("axe_scan JSON has no results map", _tail(out.stderr))
    return results


#: The axe leg's subprocess budget: a fixed launch allowance plus a
#: per-page allowance above ``axe_scan.mjs``'s own 30 s navigation cap.
AXE_TIMEOUT_BASE_S = 120.0
AXE_TIMEOUT_PER_PAGE_S = 60.0

#: How much of the runner's stderr a skip reason carries.
AXE_STDERR_TAIL = 600


def axe_timeout_s(n_paths: int) -> float:
    """The default :func:`playwright_axe` timeout for ``n_paths`` pages."""
    return AXE_TIMEOUT_BASE_S + AXE_TIMEOUT_PER_PAGE_S * max(1, n_paths)


class AxeRunFailed(RuntimeError):
    """The axe runner was present but produced no result — ``reason`` is
    the exit code / timeout, ``stderr`` the runner's stderr tail."""

    def __init__(self, reason: str, stderr: str) -> None:
        self.reason = reason
        self.stderr = stderr
        super().__init__(f"{reason}; stderr: {stderr}" if stderr else reason)


def _tail(text: str | bytes | None) -> str:
    """The last :data:`AXE_STDERR_TAIL` chars of a subprocess stream, one line."""
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    flat = " | ".join(line.strip() for line in text.strip().splitlines() if line.strip())
    return flat[-AXE_STDERR_TAIL:]


def check_v11(ctx: VerifyContext) -> dict[str, Any]:
    """Zero-JS, budgets, accessibility — 0 ``<script>`` on T0/unclassified
    pages and only the ``sig.t1-module-entries/1`` allow-listed
    ``/_kit/sig-*.js`` module mounts (plus recorded Astro bootstrap inline
    hashes) on T1 — the same admission ``script-policy.spec.ts`` applies
    (ADR-224, D-P37.65a-13); the ``sig.page-budgets/1`` document + island
    ceilings, with a ``measured_gaps`` row converting a bound route's
    ratified-ceiling document overage into a recorded gap gated by
    ``regression_bound`` (ADR-254); axe 0 serious/critical on the
    Lighthouse URL set + landing + one snapshot page. A leg that cannot
    run (no budgets file, no axe runner/origin) records ``skip`` — and a
    skip blocks."""
    t0 = time.monotonic()
    legs: dict[str, str] = {}
    failures: list[str] = []
    skip_reasons: list[str] = []
    evidence: dict[str, Any] = {}

    ns = _namespace_dirs(ctx.work_dir, ctx.pub)
    types_v = _page_types_map(ctx, "v")
    types_s = _page_types_map(ctx, "s")
    budgets = _page_budgets(ctx)

    patterns_v = _page_patterns_map(ctx, "v")
    patterns_s = _page_patterns_map(ctx, "s")

    def _pattern_of(ns_name: str, route: str) -> str | None:
        """The registry pattern the site's manifest classifies the page under,
        or ``None`` (r/ and releases/ pages, or no manifest)."""
        if ns_name not in ("v", "s"):
            return None
        m = patterns_v if ns_name == "v" else patterns_s
        if m is None:
            return None
        key = route if ns_name == "v" else route.removeprefix(f"/s/{ctx.pub}")
        if not key.startswith("/"):
            key = "/" + key
        return m.get(key) or m.get(key.rstrip("/") + "/")

    def _type_of(ns_name: str, route: str) -> str:
        """The page's ADR-155 type. r/+releases/ pages are archive pages —
        always content. An unclassified site page is treated as content
        (the ban is the safe default)."""
        if ns_name in ("r", "releases"):
            return "T0"
        m = types_v if ns_name == "v" else types_s
        if m is None:
            return "unclassified"
        # manifest paths are site-root-relative; an s/ page's route is
        # /s/<pub>/x but its manifest keys are /x
        key = route if ns_name == "v" else route.removeprefix(f"/s/{ctx.pub}")
        if not key.startswith("/"):
            key = "/" + key
        return m.get(key) or m.get(key.rstrip("/") + "/") or "unclassified"

    zero_js_violations: list[str] = []
    budget_violations: list[str] = []
    # D-P37.65a-13 machinery (ADR-254): the measured_gaps consumer. A page
    # over the ratified document ceiling whose route a recorded gap row
    # binds converts the overage into a recorded measured-gap — reported
    # loud, never a violation — while the recorded regression_bound stays
    # the hard gate and the ratified ceiling still governs uncovered pages.
    doc_gaps = _document_gap_rows(budgets) if isinstance(budgets, dict) else []
    gap_row_stats: dict[int, dict[str, Any]] = {}
    measured_gap_reports: list[dict[str, Any]] = []
    measured_gaps_recorded = 0
    # D-P37.65a-13 machinery: the zero_js leg consults the same allow-list
    # the e2e script policy binds — the registered ``/_kit/sig-*.js`` T1
    # module entries + the recorded Astro bootstrap inline hashes — read
    # from the committed files, never duplicated here.
    t1_entries = _t1_module_entries(ctx)
    inline_hashes = _bootstrap_script_hashes(ctx)
    pages_scanned = 0
    for ns_name, root in ns.items():
        for page in _html_files(root):
            route = _served_route(page, ctx.work_dir, ctx.pub)
            ptype = _type_of(ns_name, route)
            # the site route the budget records describe — the snapshot
            # prefix is stripped so an s/ page binds the same measured_gaps
            # row its byte-identical v/ twin does
            gap_key = route.removeprefix(f"/s/{ctx.pub}") if ns_name == "s" else route
            try:
                text = page.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                failures.append(f"{route}: unreadable html")
                continue
            pages_scanned += 1
            elements = _script_elements(text)
            if ptype in ("T0", "unclassified"):
                if elements:
                    zero_js_violations.append(
                        f"{route}: {len(elements)} <script> tag(s) on a {ptype} page"
                    )
            elif ptype == "T1":
                bad = [
                    el
                    for el in elements
                    if not _t1_script_admitted(
                        el[0],
                        el[1],
                        t1_entries,
                        inline_hashes,
                        base=f"/s/{ctx.pub}" if ns_name == "s" else "",
                    )
                ]
                if bad:
                    descs = []
                    for a, _b in bad[:3]:
                        src = _script_attr(a, "src") if a is not None else None
                        descs.append(f'src "{src}"' if src else "inline")
                    zero_js_violations.append(
                        f"{route}: {len(bad)} non-allow-listed <script> tag(s) "
                        f"on a T1 page ({', '.join(descs)})"
                    )
            # document budget — T0/T1 (and unclassified) 150 KiB; T2 per-surface
            size = page.stat().st_size
            doc_max: int | None = None
            js_max: int | None = None
            if budgets is not None:
                if ptype in ("T0", "T1", "unclassified"):
                    doc_max = int(
                        ((budgets.get("types") or {}).get("T1") or {}).get(
                            "documentMaxBytes", 153600
                        )
                    )
                elif ptype == "T2":
                    surface = _t2_surface(route, ns_name, ctx.pub)
                    row = ((budgets.get("t2Surfaces") or {}).get(surface or "")) or {}
                    doc_max = row.get("documentMaxBytes")
                    js_max = row.get("jsInitialBytes")
            else:
                doc_max = 153600  # the criterion's verbatim ceiling
            gap_i, gap_row = (
                _document_gap(doc_gaps, gap_key, _pattern_of(ns_name, route))
                if doc_max is not None
                else (None, None)
            )
            if gap_i is not None and gap_row is not None:
                st = gap_row_stats.setdefault(
                    gap_i,
                    {
                        "route": gap_row.get("route"),
                        "metric": gap_row.get("metric"),
                        "deferral": gap_row.get("deferral"),
                        "ratified_ceiling": gap_row.get("ratified_ceiling"),
                        "regression_bound": gap_row.get("regression_bound"),
                        "pages_bound": 0,
                        "pages_over_ratified": 0,
                        "max_measured": 0,
                    },
                )
                st["pages_bound"] += 1
                if doc_max is not None and size > doc_max:
                    st["pages_over_ratified"] += 1
                st["max_measured"] = max(int(st["max_measured"]), size)
            if doc_max is not None and size > doc_max:
                if gap_row is None:
                    budget_violations.append(
                        f"{route}: {size} B document > {doc_max} B ({ptype} ceiling)"
                    )
                else:
                    bound = int(gap_row.get("regression_bound") or 0)
                    if size > bound:
                        budget_violations.append(
                            f"{route}: {size} B document > {bound} B recorded "
                            f"regression bound ({gap_row.get('deferral')}; "
                            f"ratified {doc_max} B stands)"
                        )
                    else:
                        measured_gaps_recorded += 1
                        if len(measured_gap_reports) < 20:
                            measured_gap_reports.append(
                                {
                                    "route": route,
                                    "metric": "documentMaxBytes",
                                    "measured": size,
                                    "ratified": gap_row.get("ratified_ceiling"),
                                    "bound": bound,
                                    "deferral": gap_row.get("deferral"),
                                }
                            )
            if ptype == "T2" and js_max is not None:
                js_bytes = _script_bytes(text, root)
                if js_bytes is not None and js_bytes > js_max:
                    budget_violations.append(
                        f"{route}: {js_bytes} B initial script > {js_max} B island ceiling"
                    )
    legs["zero_js"] = "fail" if zero_js_violations else "pass"
    legs["budgets"] = "fail" if budget_violations else ("pass" if budgets is not None else "skip")
    if budgets is None:
        skip_reasons.append("web/tests/e2e/page-budgets.json absent — island ceilings unevaluable")
    failures.extend(zero_js_violations)
    failures.extend(budget_violations)

    # -- axe: landing + the Lighthouse URL set + one snapshot page ------- #
    axe_urls = ["/"]
    lhci = _lhci_urls(ctx)
    for u in lhci:
        if u not in axe_urls:
            axe_urls.append(u)
    snap = next(
        (p for p in _html_files(ns["s"]) if p.name == "index.html"),
        None,
    )
    snap_route = _served_route(snap, ctx.work_dir, ctx.pub) if snap else f"/s/{ctx.pub}/"
    axe_urls.append(snap_route)
    # axe scans what the origin actually serves — the Lighthouse set is
    # the web surface's; a route absent from this release's v/ tree is
    # recorded absent, not scanned-as-passed.
    served_urls: list[str] = []
    absent_urls: list[str] = []
    for u in axe_urls:
        res = ctx.fetcher.get(u)
        (served_urls if res.status == 200 else absent_urls).append(u)
    evidence["axe_urls_scanned"] = served_urls
    evidence["axe_urls_absent"] = absent_urls

    runner = ctx.axe_runner if ctx.axe_runner is not ... else playwright_axe
    if ctx.axe_runner is None:
        runner = None
    axe_serious: list[str] = []
    if runner is None:
        legs["axe"] = "skip"
        skip_reasons.append("no axe runner available (node + web/node_modules + a browser)")
    elif ctx.axe_url is None and ctx.origin_kind == "tree":
        # tree mode still gets a real axe run when a browser exists —
        # the loopback server serves the same bytes.
        with LocalOriginServer(ctx.fetcher) as srv:
            legs["axe"], skip, axe_serious = _run_axe(runner, srv.url, served_urls)
            if skip:
                skip_reasons.append(skip)
    else:
        base = ctx.axe_url or ctx.origin
        legs["axe"], skip, axe_serious = _run_axe(runner, base, served_urls)
        if skip:
            skip_reasons.append(skip)
    failures.extend(axe_serious[:10])

    evidence["legs"] = legs
    evidence["pages_scanned"] = pages_scanned
    evidence["zero_js_violations"] = zero_js_violations[:20]
    evidence["budget_violations"] = budget_violations[:20]
    evidence["t1_module_entries"] = len(t1_entries)
    # the recorded measured-gap posture — loud, never smoothed: every
    # page whose ratified-ceiling overage a gap row bound is counted, and
    # each bound row reports what the class actually measured
    evidence["measured_gaps_recorded"] = measured_gaps_recorded
    evidence["measured_gap_reports"] = measured_gap_reports
    evidence["measured_gap_rows"] = [gap_row_stats[i] for i in sorted(gap_row_stats)]
    evidence["axe_serious"] = axe_serious[:20]
    evidence["skipped_legs"] = skip_reasons
    status = _aggregate(list(legs.values()))
    return _row(
        "V11",
        ctx.mode,
        status,
        "zero-JS/budgets/a11y — "
        + ", ".join(f"{k}={v}" for k, v in legs.items())
        + (f" · {len(failures)} violation(s)" if failures else ""),
        evidence=evidence,
        duration=time.monotonic() - t0,
    )


def _t2_surface(route: str, ns: str, pub: str) -> str | None:
    """``/map/`` → ``map`` — the t2Surfaces row a T2 page's budget reads."""
    if ns == "s":
        route = route.removeprefix(f"/s/{pub}")
    seg = route.strip("/").split("/", 1)[0]
    return seg or None


def _script_bytes(text: str, root: Path) -> int | None:
    """Sum the bytes of every ``<script src>``/modulepreload the page
    references — resolvable inside the same namespace root. ``None`` when
    a reference resolves nowhere (the page's budget is then
    unevaluable — the missing asset is itself a V5 finding)."""
    total = 0
    for _tag, attr, attrs in _page_links(text):
        if attr not in ("src", "href"):
            continue
        is_script = _tag == "script" or (attrs.get("rel") or "") == "modulepreload"
        if not is_script:
            continue
        target = root / attrs[attr].lstrip("/").split("?", 1)[0]
        # _astro paths are site-root-absolute in the served tree
        if not target.is_file():
            name = attrs[attr].split("/")[-1]
            cand = next(root.rglob(name), None)
            if cand is None:
                return None
            target = cand
        total += target.stat().st_size
    return total


def _run_axe(
    runner: AxeRunner, base_url: str, urls: list[str]
) -> tuple[str, str | None, list[str]]:
    """One axe leg — ``(status, skip_reason, serious_violations)``."""
    try:
        results = runner(base_url, urls)
    except AxeRunFailed as exc:
        return "skip", f"axe runner failed on {base_url}: {exc}", []
    except Exception as exc:  # noqa: BLE001 - a runner crash is an honest skip
        return "skip", f"axe runner raised on {base_url}: {type(exc).__name__}: {exc}", []
    if results is None:
        return "skip", "axe runner unavailable (node/web deps/browser absent)", []
    serious: list[str] = []
    for url, violations in (results or {}).items():
        for v in violations or []:
            if v.get("impact") in AXE_SERIOUS:
                serious.append(f"{url}: {v.get('id')} ({v.get('impact')})")
    return ("fail" if serious else "pass"), None, serious


#: Binary containers V12's retired-identifier leg counts but does not decode
#: (D-P37.65a-26 / ADR-256): their bytes are encodings of rows the publish set
#: also carries as scanned text, and decoding them as text splits strings into
#: fragments that can falsely match a short token.
_V12_BINARY_SUFFIXES = frozenset(
    {
        ".parquet",
        ".pmtiles",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".ico",
        ".woff",
        ".woff2",
        ".pdf",
        ".zip",
        ".mvt",
        ".pbf",
    }
)


#: The most text V12 and V13 hold of one ``.jsonl`` file at a time.
_TEXT_PART_CHARS = 32 * 1024 * 1024


def _text_parts(path: Path) -> Iterator[tuple[int, str]]:
    """``(lines before it, text)`` for each part of a file's text. A ``.jsonl``
    file is split between rows — a national ``statements.jsonl`` is over 1 GB,
    and V12's word sets over one took 8 GB — and any other file is one part.
    No pattern V12 or V13 looks for can span two JSON rows."""
    if path.suffix.lower() != ".jsonl":
        yield 0, path.read_text(encoding="utf-8", errors="replace")
        return
    before = 0
    with path.open(encoding="utf-8", errors="replace") as fh:
        while rows := fh.readlines(_TEXT_PART_CHARS):
            yield before, "".join(rows)
            before += len(rows)


def _sqlite_text(path: Path) -> str:
    """Every TEXT value in a SQLite file, newline-joined — opened read-only."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        out: list[str] = []
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for t in tables:
            quoted = '"' + t.replace('"', '""') + '"'
            for row in con.execute(f"SELECT * FROM {quoted}"):  # noqa: S608 — names from the file's own catalog
                out.extend(v for v in row if isinstance(v, str))
        return "\n".join(out)
    finally:
        con.close()


def check_v12(ctx: VerifyContext) -> dict[str, Any]:
    """Scrub and secrets — the J3 TX-01/P35.31 scan over every file in the
    publish set; one secret-shaped hit aborts. The evidence names the
    file, line and pattern CLASS — never the matched value.

    D-P37.65a-26 adds the retired-identifier leg (ADR-178 TS-04, SIG-PUB-002):
    any text the alias layer would rewrite (a retired source/target token, an
    owner handle on the redaction list, a retired phrase) fails the check.
    ``.gz`` members are scanned decompressed and ``.sqlite`` files by their text
    values. Other binary containers (parquet, pmtiles, images, fonts) are
    counted, not scanned: the export writes them from the same projected rows
    as the text siblings this leg scans (ADR-256). The evidence names the file
    and a count — never the token."""
    import gzip

    from policy.source_aliases import RetiredTextScanner
    from policy.transparency import find_secrets

    t0 = time.monotonic()
    hits: list[str] = []
    retired: list[str] = []
    retired_total = 0
    binary_unscanned = 0
    scanned = 0
    scanner = RetiredTextScanner()
    roots = [p for p in _namespace_dirs(ctx.work_dir, ctx.pub).values() if p.is_dir()]
    extra = [ctx.work_dir / "release.json", ctx.work_dir / "release" / "build_report.json"]
    files: list[Path] = [f for r in roots for f in sorted(r.rglob("*")) if f.is_file()]
    files.extend(p for p in extra if p.is_file())
    for path in files:
        scanned += 1
        rel = path.relative_to(ctx.work_dir).as_posix()
        suffix = path.suffix.lower()
        text = ""
        found: set[str] = set()
        for before, text in _text_parts(path):
            hits.extend(f"{rel}:{before + f.line}: {f.pattern_class}" for f in find_secrets(text))
            if suffix == ".jsonl":
                found |= scanner.hits(text)
        if suffix in _V12_BINARY_SUFFIXES:
            binary_unscanned += 1
            continue
        if suffix == ".gz":
            try:
                text = gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace")
            except (OSError, EOFError):
                retired.append(f"{rel}: unreadable gzip — not scanned for retired identifiers")
                retired_total += 1
                continue
        elif suffix in (".sqlite", ".db"):
            try:
                text = _sqlite_text(path)
            except sqlite3.Error:
                retired.append(f"{rel}: unreadable sqlite — not scanned for retired identifiers")
                retired_total += 1
                continue
        n = len(found) if suffix == ".jsonl" else scanner.count(text)
        if n:
            retired_total += 1
            retired.append(f"{rel}: {n} retired identifier(s)")
    failed = bool(hits or retired)
    return _row(
        "V12",
        ctx.mode,
        "fail" if failed else "pass",
        f"{scanned} publish-set files scanned — {len(hits)} secret-shaped hit(s), "
        f"{retired_total} file(s) with retired identifiers",
        evidence={
            "files_scanned": scanned,
            "hits": hits[:50],
            "retired_identifier_files": retired[:50],
            "retired_identifier_files_total": retired_total,
            "binary_containers_not_scanned_for_retired": binary_unscanned,
        },
        duration=time.monotonic() - t0,
    )


def _load_disclosure_texts(path: Path | None) -> dict[str, dict[str, Any]]:
    """``id → {text, targets}`` from the committed disclosures inventory
    (``ops/disclosures.toml`` — the same file the builder digests)."""
    if path is None:
        path = Path(__file__).resolve().parents[3] / "ops" / "disclosures.toml"
    if not path.is_file():
        return {}
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for entry in doc.get("disclosures") or []:
        if entry.get("id"):
            out[str(entry["id"])] = dict(entry)
    return out


def check_v13(ctx: VerifyContext) -> dict[str, Any]:
    """Disclosures — every descriptor ``{id, text_sha256}`` resolves
    against the committed inventory (digest re-checked), and its text
    renders on its target pages; the "API is live" line is on every
    stamped ``data-sig-chrome="full"`` page (D-P37.65a-6); the surface's
    evaluation-status wording never claims more than
    ``evaluation.status`` declares."""
    t0 = time.monotonic()
    descriptor = _descriptor(ctx.work_dir, ctx.pub)
    site = _site_release(ctx.work_dir, ctx.pub) or {}
    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}

    pages = _html_files(*_namespace_dirs(ctx.work_dir, ctx.pub).values())
    texts = _load_disclosure_texts(ctx.disclosures_path)

    # -- per-disclosure render check ------------------------------------ #
    disclosures = descriptor.get("disclosures") or []
    checked_disclosures: list[str] = []
    for d in disclosures:
        did = str(d.get("id") or "")
        want_sha = str(d.get("text_sha256") or "")
        entry = texts.get(did)
        if entry is None:
            failures.append(
                f"disclosure {did!r}: the descriptor declares it but "
                "ops/disclosures.toml carries no such id — the text is "
                "unverifiable"
            )
            continue
        text = str(entry.get("text") or "")
        got_sha = _sha256(text.encode())
        if got_sha != want_sha:
            failures.append(
                f"disclosure {did!r}: text sha256 {got_sha[:12]}… != the "
                f"descriptor's confirmed digest {want_sha[:12]}…"
            )
            continue
        targets = entry.get("targets") or [f"/releases/{ctx.pub}/index.html"]
        rendered = False
        missing: list[str] = []
        for target in targets:
            target = str(target)
            # site routes resolve inside both site trees; the release
            # landing resolves under releases/<pub>/
            cands: list[Path] = []
            if target.startswith(f"/releases/{ctx.pub}/"):
                cands = [ctx.work_dir / target.lstrip("/")]
            elif target.startswith("/"):
                cands = [
                    ctx.work_dir / "v" / ctx.pub / target.lstrip("/"),
                    ctx.work_dir / "s" / ctx.pub / target.lstrip("/"),
                ]
            else:
                cands = [ctx.work_dir / target]
            found_any = False
            for cand in cands:
                body = _index_bytes(cand)
                if body is None:
                    continue
                norm_page = _text_of(body.decode("utf-8", errors="replace"))
                norm_text = " ".join(_html.unescape(text).split())
                if norm_text in norm_page:
                    found_any = True
                    rendered = True
                else:
                    missing.append(str(cand.relative_to(ctx.work_dir)))
            if not found_any:
                missing.append(target)
        if not rendered:
            failures.append(
                f"disclosure {did!r}: confirmed text renders on no target page "
                f"({sorted(set(missing))[:4]})"
            )
        checked_disclosures.append(did)
    evidence["disclosures_checked"] = checked_disclosures

    # -- the "API is live" line on every full-chrome stamped page ------- #
    live_missing: list[str] = []
    stamped = 0
    chrome_excluded = 0
    norm_live = " ".join(_html.unescape(LIVE_API_LINE).split())
    for page in pages:
        text = page.read_text(encoding="utf-8", errors="replace")
        if 'name="sig-release"' not in text:
            continue
        stamped += 1
        # D-P37.65a-6: the §6.1 basis sentence binds full-chrome pages
        # only — a stamped page of any other/absent chrome class is out
        # of scope, counted so the exclusion stays visible.
        if not _FULL_CHROME_RE.search(text):
            chrome_excluded += 1
            continue
        if norm_live not in _text_of(text):
            live_missing.append(page.relative_to(ctx.work_dir).as_posix())
    failures.extend(f"{p}: the stamp's 'API is live' line is absent" for p in live_missing[:10])
    evidence["stamped_pages"] = stamped
    evidence["chrome_excluded"] = chrome_excluded
    evidence["live_line_missing"] = live_missing[:10]

    # -- eval-status wording never outruns evaluation.status ------------ #
    status = str((descriptor.get("evaluation") or {}).get("status") or "")
    site_status = str((site.get("evaluation") or {}).get("status") or "")
    if site and site_status != status:
        failures.append(
            f"release.json evaluation.status {site_status!r} != descriptor's {status!r}"
        )
    overclaims: list[str] = []
    if status != "certified":
        for path in files_under(ctx.work_dir, ctx.pub):
            if path.suffix not in (".html", ".json", ".jsonl"):
                continue
            claimed: set[str] = set()
            for _, part in _text_parts(path):
                body_text = part.lower()
                claimed.update(p for p in CERTIFIED_CLAIMS if p.lower() in body_text)
            overclaims.extend(
                f"{path.relative_to(ctx.work_dir)}: {p!r}" for p in CERTIFIED_CLAIMS if p in claimed
            )
    failures.extend(
        f"claims a certified/final evaluation under status={status}: {o}" for o in overclaims[:10]
    )
    evidence["eval_status"] = status
    evidence["eval_overclaims"] = overclaims[:10]

    legs = ["fail" if failures else "pass"] + ["skip" for _ in skips]
    return _row(
        "V13",
        ctx.mode,
        _aggregate(legs),
        f"{len(checked_disclosures)} disclosure(s) · {stamped} stamped pages "
        f"({chrome_excluded} chrome-excluded) · "
        f"eval={status}" + (f" — {len(failures)} violation(s)" if failures else ""),
        evidence={**evidence, "failures": failures[:30]},
        duration=time.monotonic() - t0,
    )


def files_under(work_dir: Path, pub: str) -> list[Path]:
    out: list[Path] = []
    for root in _namespace_dirs(work_dir, pub).values():
        if root.is_dir():
            out.extend(p for p in sorted(root.rglob("*")) if p.is_file())
    for extra in (work_dir / "release.json",):
        if extra.is_file():
            out.append(extra)
    return out


# --------------------------------------------------------------------------- #
# Suite B (P35.58 / REL-04b) — V6–V10, V14, V15, P1                            #
# --------------------------------------------------------------------------- #

#: The committed manifest the J3 §5.4 figure contract checks a
#: ``data-artifact`` against — the same list ``web/src/lib/figures.ts``
#: enforces at build time; ``<comp>/{sites,statements,record_claims}.jsonl``
#: and ``web/dossiers/<slug>.json`` are pattern-listed, never enumerated.
_FIGURE_MANIFEST_REL = "web/src/lib/figure-artifacts.json"
_FIGURE_STREAM_RE = re.compile(r"^[a-z0-9_]+/(sites|statements|record_claims)\.jsonl$")
#: A dossier slug segment is ``[\p{L}\p{N}-]+`` in ``figures.ts`` (real slugs
#: carry accents: ``la-cañada-flintridge-city-0639003``); ``[^\W_]`` is
#: ``re``'s spelling of the same letters-and-digits class.
_SLUG_PATH = r"(?:[^\W_]|-)+(?:/(?:[^\W_]|-)+)*"
_FIGURE_DOSSIER_RE = re.compile(rf"^web/dossiers/{_SLUG_PATH}\.json$")
#: The remaining pattern-admitted families ``isManifestArtifact`` allows
#: (``web/src/lib/figures.ts`` verbatim — the check mirrors the emit's
#: admission or every real-tree figure reads "not manifest-listed").
_FIGURE_LABEL_STREAM_RE = re.compile(r"^labels/[a-z0-9_]+\.jsonl$")
_FIGURE_ENTITY_TWIN_RE = re.compile(
    r"^web/entity/[a-z0-9-]+/[a-z0-9][a-z0-9-]*--[a-z0-9]+/index\.[a-z0-9_]+\.json$"
)
_FIGURE_TRANSPARENCY_SOURCE_RE = re.compile(
    r"^transparency/sources/[a-z0-9_-]+/"
    r"((executions|captures|targets|issues)\.jsonl|(versions|index|entities|changelog)\.json)$"
)
_FIGURE_DOSSIER_SOURCES_RE = re.compile(rf"^web/dossier_sources/{_SLUG_PATH}\.json$")

#: V6's parsed-artifact cache is LRU-bounded — the same artifact answers
#: hundreds of figure refs (``transparency/counts.json`` on every source
#: page), so one parse serves them; the resident set is O(cap × doc),
#: never O(figures) whole-document parses plus the O(figures)
#: accumulation list that made the release-scale check OS-killable
#: (D-P37.65a-12).
_FIGURE_DOC_CACHE_CAP = 32

#: The retained V6 failure strings cap — evidence surfaces the first 30;
#: ``failures_total`` keeps the honest count when the cap truncates.
_V6_FAILURE_CAP = 30


def _figure_elements(path: Path) -> list[dict[str, str]]:
    """``data-artifact``-carrying elements on one page — the rendered figure
    contract (``web/src/components/Figure.astro`` verbatim)."""
    parser = _TagCollector()
    try:
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - malformed markup yields no figures
        return []
    return [attrs for _tag, attrs in parser.tags if attrs.get("data-artifact")]


def _figure_manifest(ctx: VerifyContext) -> tuple[set[str] | None, str]:
    """The figure-addressable artifact set — the committed list plus the
    pattern-listed streams/dossiers ``isManifestArtifact`` allows."""
    cands: list[Path] = []
    if ctx.repo_root is not None:
        cands.append(Path(ctx.repo_root) / _FIGURE_MANIFEST_REL)
    cands.append(Path(__file__).resolve().parents[3] / _FIGURE_MANIFEST_REL)
    for p in cands:
        if p.is_file():
            doc = _load_json(p)
            return {str(a) for a in doc.get("artifacts") or []}, str(p)
    return None, "no figure-artifacts.json reachable"


def _manifest_listed(path: str, listed: set[str]) -> bool:
    if _FIGURE_STREAM_RE.match(path):
        return True
    if _FIGURE_DOSSIER_RE.match(path) and path != "web/dossiers/index.json":
        return True
    if _FIGURE_LABEL_STREAM_RE.match(path):
        return True
    if _FIGURE_ENTITY_TWIN_RE.match(path):
        return True
    if _FIGURE_TRANSPARENCY_SOURCE_RE.match(path):
        return True
    if _FIGURE_DOSSIER_SOURCES_RE.match(path):
        return True
    return path in listed


def _artifact_file(root: Path, artifact_path: str) -> Path | None:
    """The site-tree file ``/artifact/<export-path>[.json]`` serves — the
    route the web build emits (``artifact/[...path].json``). A ``.jsonl``
    row stream serves at its ``.json`` twin — the route serialises the
    parsed rows array (``web/src/pages/artifact/[...path].json.ts``), so
    ``transparency/freshness.jsonl`` answers at
    ``artifact/transparency/freshness.json``."""
    rel = artifact_path.lstrip("/")
    for cand in (
        root / "artifact" / rel,
        root / "artifact" / f"{rel}.json",
        root / "artifact" / f"{rel.removesuffix('.json')}.json",
        root / "artifact" / f"{rel.removesuffix('.jsonl')}.json",
    ):
        if cand.is_file():
            return cand
    return None


def _json_pointer(doc: Any, pointer: str) -> Any:
    """Resolve a ``/a/b/0`` JSON pointer; raises :class:`VerifyError` on a
    miss — a pointer that resolves to nothing is a failed figure."""
    if pointer in ("", "/"):
        return doc
    if not pointer.startswith("/"):
        raise VerifyError(f"{pointer!r} is not a JSON pointer")
    cur = doc
    for raw_seg in pointer.lstrip("/").split("/"):
        seg = raw_seg.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if seg not in cur:
                raise VerifyError(f"pointer {pointer!r} misses at segment {seg!r}")
            cur = cur[seg]
        elif isinstance(cur, list):
            try:
                cur = cur[int(seg)]
            except (ValueError, IndexError) as exc:
                raise VerifyError(f"pointer {pointer!r} misses at index {seg!r}") from exc
        else:
            raise VerifyError(f"pointer {pointer!r} descends into a scalar")
    return cur


#: The site's ``MATERIAL_NUMERAL_PATTERN`` (``web/src/lib/dossier-figures.ts``),
#: verbatim; ``re.ASCII`` because JavaScript's ``\w``/``\d`` without the
#: ``u`` flag are ASCII. ``test_v6_numeral_pattern_matches_the_site`` pins it to
#: the TypeScript source so the two never drift.
_MATERIAL_NUMERAL = re.compile(
    r"(?<![\w&#§.\-:\/–—≥])\d+(?:,\d{3})*(?:\.\d+)?(?![\w&.:\-–—\/%])", re.ASCII
)


def _first_numeral(text: Any) -> str | None:
    """``firstNumeral`` (``web/src/lib/dossier-figures.ts``): the first
    material numeral in ``text``, or ``None``."""
    if not isinstance(text, str):
        return None
    m = _MATERIAL_NUMERAL.search(text)
    return m.group(0) if m else None


# The text cells whose figure the site's own registries define as the cell's
# first material numeral: ``(artifact, pointer pattern)``. Only these cells
# take the numeral rule; any other prose pointer still fails, as
# D-P37.65a-19 pinned (a figure points at a number, never a sentence). The
# operator scoped it so on 2026-12-05 ("Scoped check + twins next"); the
# export's numeric twin cells retire these entries (D-P37.65a-28).
_TEXT_CELL_NUMERAL_SITES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # dossier rows — web/src/lib/dossier-figures.ts (firstNumeral, note fallback)
    ("web/dossiers.json", re.compile(r"^/\d+/sections/\d+/rows/\d+/value$")),
    # the express-terms basis sentence — web/src/pages/sources.astro (basisNumeral)
    ("web/terms_disclosure.json", re.compile(r"^/basis/adopted_sentence$")),
)


def _is_text_cell_numeral_site(artifact: str, pointer: str) -> bool:
    art = artifact.lstrip("/")
    return any(art == a and pat.match(pointer) is not None for a, pat in _TEXT_CELL_NUMERAL_SITES)


def _text_cell_numeral(doc: Any, pointer: str, cell: Any) -> str | None:
    """The value a figure carries when its pointer names a TEXT cell
    (D-P37.65a-28). The site's registries define it as the cell's first
    material numeral (``firstNumeral``: dossier rows in ``dossier-figures.ts``,
    the express-terms basis sentence in ``pages/sources.astro``). A dossier
    row whose value has no numeral takes its note's numeral, as
    ``dossier-figures.ts`` does, so the note fallback applies only to a
    ``…/value`` pointer whose sibling ``note`` is a string. Anything else
    returns ``None``, and the figure is compared as before. Callers apply it
    only at a ``_TEXT_CELL_NUMERAL_SITES`` cell."""
    if cell is not None and not isinstance(cell, str):
        return None
    numeral = _first_numeral(cell)
    if numeral is None and pointer.endswith("/value"):
        try:
            parent = _json_pointer(doc, pointer[: -len("/value")] or "/")
        except VerifyError:
            return None
        if isinstance(parent, dict):
            numeral = _first_numeral(parent.get("note"))
    return numeral


def _figure_value_equal(rendered: str, computed: Any) -> bool:
    """``data-figure-value`` is ``String(value)`` — compare verbatim, then
    numerically (a ``1,200`` render vs a ``1200`` artifact cell)."""
    if str(computed) == rendered:
        return True
    try:
        return float(str(rendered).replace(",", "")) == float(computed)
    except (TypeError, ValueError):
        return False


def _artifact_as_of(doc: Any) -> str | None:
    """The freshness marker a figure artifact declares (when it declares
    one) — ``as_of_world`` / ``as_of`` / ``generated_at`` anywhere in the
    document's envelope."""
    if not isinstance(doc, dict):
        return None
    for key in ("as_of_world", "as_of", "asOf", "generated_at", "built_at"):
        v = doc.get(key)
        if isinstance(v, str) and v.strip():
            return v
    for key in ("snapshot", "release", "meta"):
        sub = doc.get(key)
        if isinstance(sub, dict):
            v = sub.get("as_of_world") or sub.get("as_of")
            if isinstance(v, str) and v.strip():
                return v
    return None


def check_v6(ctx: VerifyContext) -> dict[str, Any]:
    """Number truth — every ``data-artifact`` figure on the site trees
    resolves its pointer into the served artifact and the rendered value
    equals the recomputed one; the artifact is manifest-listed (J3 §5.4)
    and its declared as-of matches the release's ``as_of_world``.

    Bounded-resident (D-P37.65a-12): figures are evaluated as the page
    walk finds them — no O(figures) accumulation list; parsed artifacts
    sit in an LRU of ``_FIGURE_DOC_CACHE_CAP`` docs (repeated refs parse
    once); retained failure strings cap at ``_V6_FAILURE_CAP`` with the
    full count kept in ``failures_total``. A pointer that resolves to a
    scalar gets the recompute leg; a pointer resolving to a whole
    document/array names the derivation root — resolution is the audited
    leg there (the emit's contract uses ``/`` and ``/<row>`` for
    whole-artifact derivations, so equality against the doc itself is
    undefined, never a fabricated failure)."""
    t0 = time.monotonic()
    failures: list[str] = []
    failures_total = 0
    skips: list[str] = []
    evidence: dict[str, Any] = {}
    ns = _namespace_dirs(ctx.work_dir, ctx.pub)

    listed, manifest_src = _figure_manifest(ctx)
    if listed is None:
        skips.append(manifest_src)
    evidence["figure_manifest"] = manifest_src
    desc = _descriptor(ctx.work_dir, ctx.pub)
    desc_as_of = str((desc.get("snapshot") or {}).get("as_of_world") or "")

    docs: OrderedDict[Path, Any] = OrderedDict()

    def _fail(msg: str) -> None:
        nonlocal failures_total
        failures_total += 1
        if len(failures) < _V6_FAILURE_CAP:
            failures.append(msg)

    def _doc(fpath: Path) -> Any:
        cached = docs.get(fpath)
        if cached is not None:
            docs.move_to_end(fpath)
            return cached
        doc = _load_json(fpath)
        docs[fpath] = doc
        while len(docs) > _FIGURE_DOC_CACHE_CAP:
            docs.popitem(last=False)
        return doc

    figures = 0
    derivation = 0
    text_cell = 0
    checked = 0
    for nsname in ("v", "s"):
        for page in _html_files(ns[nsname]):
            relpage = page.relative_to(ctx.work_dir).as_posix()
            for attrs in _figure_elements(page):
                figures += 1
                where = f"{relpage}#{attrs.get('data-figure-id') or 'fig'}"
                artifact_path = str(attrs["data-artifact"])
                pointer = attrs.get("data-pointer") or "/"
                if listed is not None and not _manifest_listed(artifact_path, listed):
                    _fail(f"{where}: data-artifact {artifact_path!r} not manifest-listed")
                    continue
                fpath = _artifact_file(ns[nsname], artifact_path)
                if fpath is None:
                    _fail(
                        f"{where}: artifact {artifact_path!r} is not in "
                        f"{nsname}/{ctx.pub}/artifact/"
                    )
                    continue
                try:
                    doc = _doc(fpath)
                except (ValueError, OSError) as exc:
                    _fail(f"{where}: artifact {artifact_path!r} unreadable: {exc}")
                    continue
                try:
                    computed = _json_pointer(doc, pointer)
                except VerifyError as exc:
                    _fail(f"{where}: {exc}")
                    continue
                value = attrs.get("data-figure-value")
                if isinstance(computed, (dict, list)):
                    # the pointer names the derivation root — the emitted
                    # value is a derivation over it, never the doc itself;
                    # resolution is verified, recompute inapplicable.
                    derivation += 1
                elif value is not None and not _figure_value_equal(str(value), computed):
                    numeral = (
                        _text_cell_numeral(doc, pointer, computed)
                        if _is_text_cell_numeral_site(artifact_path, pointer)
                        else None
                    )
                    if numeral is not None and _figure_value_equal(str(value), numeral):
                        text_cell += 1
                    else:
                        _fail(
                            f"{where}: rendered {value!r} != recomputed "
                            f"{numeral if numeral is not None else computed!r} "
                            f"at {artifact_path}{pointer}"
                        )
                marker = _artifact_as_of(doc)
                if marker is not None and desc_as_of and str(marker)[:10] != desc_as_of[:10]:
                    _fail(
                        f"{where}: artifact as-of {marker!r} != release as_of_world {desc_as_of!r}"
                    )
                checked += 1
    evidence["figures"] = figures
    evidence["figures_checked"] = checked
    evidence["figures_derivation"] = derivation
    evidence["figures_text_cell_numeral"] = text_cell
    evidence["failures"] = failures
    evidence["failures_total"] = failures_total
    return _row(
        "V6",
        ctx.mode,
        _aggregate(["fail" if failures_total else "pass"] + ["skip"] * len(skips)),
        f"{checked}/{figures} figure(s) recompute clean ({derivation} derivation-root)",
        evidence={**evidence, "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


def _header(headers: Mapping[str, str], name: str) -> str:
    """Case-insensitive header read — wire casing differs per server."""
    want = name.lower()
    for k, v in headers.items():
        if k.lower() == want:
            return v
    return ""


#: The keys of the registry identity block the API stamps on every served
#: slice document (``ReleaseIdentity.block`` in ``api/release_serving.py``).
_V7_RELEASE_KEYS = frozenset({"publication_id", "label", "as_of_world"})


def _v7_unenvelope(served: Any, want: Any, pub: str) -> tuple[Any, Any, str | None]:
    """Remove only the API's declared serving envelope from a served slice
    document and its release file, so the rest compares byte-equal
    (D-P37.65a-27). The envelope is exactly two transforms:

    * ``basis`` — ``BasisLabelMiddleware`` adds the basis block to every JSON
      body. Dropped from the served side only, and only when the file has none.
    * ``release`` — ``_serve_document`` re-stamps the registry identity
      (``publication_id``, ``label``, ``as_of_world`` at date grain) over the
      file's embedded block. Both blocks are checked, then dropped: the served
      block names exactly this publication, carries no other key, and agrees
      with the file on ``label`` and on ``as_of_world`` (equal, or the date
      prefix of the file's instant).

    Anything else — a changed value, an added or missing key elsewhere, an
    alias-rewritten string — stays in the compare and fails it. Returns the
    two comparable values and a failure reason (``None`` when the envelope
    itself is well-formed)."""
    if not isinstance(served, dict) or not isinstance(want, dict):
        return served, want, None
    s = dict(served)
    w = dict(want)
    if "basis" in s and "basis" not in w:
        if not isinstance(s["basis"], dict):
            return s, w, "served basis envelope is not an object"
        del s["basis"]
    if "release" in s:
        srel = s["release"]
        if not isinstance(srel, dict):
            return s, w, f"served release block is not an object: {srel!r}"
        extra = sorted(set(srel) - _V7_RELEASE_KEYS)
        if extra:
            return s, w, f"served release block has undeclared keys {extra}"
        if srel.get("publication_id") != pub:
            return s, w, f"served release block names {srel.get('publication_id')!r}, not {pub}"
        wrel = w.get("release")
        if wrel is not None:
            if not isinstance(wrel, dict) or not set(wrel) <= _V7_RELEASE_KEYS:
                return s, w, "file release block is not a registry identity block"
            if wrel.get("publication_id") not in (None, pub):
                return s, w, f"file release block names {wrel.get('publication_id')!r}, not {pub}"
            if "label" in wrel and srel.get("label") != wrel["label"]:
                return s, w, f"served label {srel.get('label')!r} != file label {wrel['label']!r}"
            wa = wrel.get("as_of_world")
            if wa is not None:
                sa = srel.get("as_of_world")
                same_day = (
                    isinstance(sa, str)
                    and isinstance(wa, str)
                    and len(sa) == 10
                    and wa.startswith(sa + "T")
                )
                if sa != wa and not same_day:
                    return s, w, f"served as_of_world {sa!r} does not match file {wa!r}"
        del s["release"]
        w.pop("release", None)
    return s, w, None


def check_v7(ctx: VerifyContext) -> dict[str, Any]:
    """API parity (G3 §6.4) — the staged slice is ``api_parity_check``'s
    own verdict (P35.57's machinery, never re-implemented); the served
    legs compare the API's answers byte-equal as canonical JSON to the
    release's ``r/<pub>/api/`` files (every dossier scope + a 20-coverage
    sample), ``/`` + ``/health`` name the release, live-spine routes carry
    their basis label. S mode's fetcher is sig-api-staging; P mode's is
    the live API — absent, the leg skips (a skip blocks)."""
    t0 = time.monotonic()
    from exports.manifest import canonical_json

    from . import release_publish_verify as rpv

    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}

    # -- leg 1: the staged slice ↔ release files -------------------------- #
    try:
        staged = rpv.api_parity_check(ctx.work_dir, ctx.pub, _integrity_artifacts(ctx.work_dir))
    except rpv.PublishVerificationError as exc:
        failures.append(f"api_parity_check refuses: {exc}")
        staged = None
    if staged is not None:
        evidence["staged_parity"] = staged.get("status")
        if staged.get("status") == "deferred":
            # the release carries no slice AND no parity-bound pages — the
            # absence is itself verified (an undeclared slice refuses above);
            # recorded, never silently green (D-P35.57-1's documented gap).
            evidence["staged_parity_detail"] = str(staged.get("detail") or "")[:200]
        elif staged.get("status") != "pass":
            failures.append(f"api_parity_check returned {staged.get('status')!r}")

    # -- leg 2: the served API -------------------------------------------- #
    api = ctx.api_fetcher
    if api is None:
        skips.append("no api fetcher — S needs sig-api-staging, P needs the live API")
    else:
        index_path = ctx.work_dir / "r" / ctx.pub / "api" / "index.json"
        compared = 0
        if index_path.is_file():
            index = _load_json(index_path)
            docs = [d for d in index.get("documents") or [] if isinstance(d, dict)]
            api_root = f"r/{ctx.pub}/api/"
            dossier_docs = [d for d in docs if "/dossier/" in str(d.get("path") or "")]
            coverage_docs = sorted(
                (d for d in docs if "/coverage/" in str(d.get("path") or "")),
                key=lambda d: _sha256(str(d.get("path")).encode()),
            )[:20]
            rest = [d for d in docs if d not in dossier_docs and d not in coverage_docs]
            selected = dossier_docs + coverage_docs + rest
            for doc in selected:
                route = str(doc.get("route") or "")
                rel = str(doc.get("path") or "")
                res = api.get(route)
                if res.status != 200:
                    failures.append(f"api {route}: HTTP {res.status}, expected 200")
                    continue
                want_path = ctx.work_dir / rel
                if not rel.startswith(api_root) or not want_path.is_file():
                    failures.append(f"api {route}: slice file {rel!r} absent from the release")
                    continue
                try:
                    served_obj = json.loads(res.body)
                except ValueError:
                    failures.append(f"api {route}: body is not JSON")
                    continue
                served_cmp, want_cmp, env_err = _v7_unenvelope(
                    served_obj, _load_json(want_path), ctx.pub
                )
                if env_err is not None:
                    failures.append(f"api {route}: {env_err}")
                    continue
                if canonical_json(served_cmp) != canonical_json(want_cmp):
                    failures.append(
                        f"api {route}: served JSON != {rel} "
                        "(canonical compare, declared envelope removed)"
                    )
                    continue
                basis = _header(res.headers, "X-SIG-Basis")
                if basis != "release":
                    failures.append(f"api {route}: X-SIG-Basis {basis!r} != 'release'")
                rid = _header(res.headers, "X-SIG-Basis-Release") or _header(
                    res.headers, "X-SIG-Release"
                )
                if ctx.pub not in rid:
                    failures.append(
                        f"api {route}: release basis header names {rid!r}, not {ctx.pub}"
                    )
                compared += 1
            evidence["slice_docs_compared"] = compared
            evidence["slice_docs_total"] = len(docs)
        else:
            evidence["slice_docs_compared"] = 0
            evidence["slice"] = f"r/{ctx.pub}/api/index.json absent — no release-backed slice"

        # the naming legs — ``/`` + ``/health`` name the release ----------
        for route in ("/", "/health"):
            res = api.get(route)
            if res.status != 200:
                failures.append(f"api {route}: HTTP {res.status}, expected 200")
                continue
            try:
                body = json.loads(res.body)
            except ValueError:
                failures.append(f"api {route}: body is not JSON — the release is unnamed")
                continue
            rel_doc = body.get("release") or body.get("basis", {}).get("release") or {}
            named = rel_doc.get("publication_id") if isinstance(rel_doc, dict) else None
            if named != ctx.pub:
                failures.append(f"api {route}: names release {named!r}, expected {ctx.pub}")
        # live-spine basis — a non-release route labels itself live-spine
        res = api.get("/terms")
        if res.status == 200:
            basis = _header(res.headers, "X-SIG-Basis")
            if basis != "live-spine":
                failures.append(f"api /terms: X-SIG-Basis {basis!r} != 'live-spine'")
        else:
            skips.append(f"api /terms answered {res.status} — the live-spine basis leg cannot run")

    return _row(
        "V7",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"staged={evidence.get('staged_parity', 'refused')} · "
        f"{evidence.get('slice_docs_compared', 0)} slice doc(s) served-equal",
        evidence={
            **evidence,
            "failures": failures[:30],
            "failures_total": len(failures),
            "skipped_legs": skips,
        },
        duration=time.monotonic() - t0,
    )


def _record_jsons(work_dir: Path, pub: str) -> list[Path]:
    """Every published-record JSON under ``r/<pub>/c/<comp>/entity/``."""
    root = work_dir / "r" / pub / "c"
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*.json") if "/entity/" in p.as_posix())


def _record_source_ids(work_dir: Path, pub: str) -> set[str]:
    out: set[str] = set()
    for p in _record_jsons(work_dir, pub):
        try:
            doc = _load_json(p)
        except (ValueError, OSError):
            continue
        for sref in doc.get("source_refs") or []:
            sid = str(sref.get("source_id") or "").strip()
            if sid:
                out.add(sid)
    return out


#: How many unparseable row-stream lines V8's failure names (the full count
#: is always reported).
_V8_UNPARSEABLE_EXAMPLES = 10


def _v8_json_object(path: Path) -> dict[str, Any] | None:
    """``path``'s JSON object, or ``None`` when it does not read, does not
    parse, or parses to something other than an object."""
    try:
        doc = _load_json(path)
    except (ValueError, OSError):
        return None
    return doc if isinstance(doc, dict) else None


_HANDLE_RE = re.compile(r"^(@[A-Za-z0-9_.-]+|[A-Za-z][A-Za-z0-9_.-]*_[0-9]{2,})$")


def check_v8(ctx: VerifyContext) -> dict[str, Any]:
    """Attribution sanity — zero rows with ``attribution_required`` and an
    empty attribution; the served ``LICENCES.json`` names one licence plus
    an attribution per compartment; the map pages name their upstream
    holders; no rendered source is a bare identifier or a personal handle
    (``policy.source_aliases`` — a handle-shaped or retired name fails).

    No leg passes on empty input (SIG-ENG-042): 0 records, 0 map pages,
    0 upstream holders, or no source table each record a skip."""
    t0 = time.monotonic()
    from policy.source_aliases import load_source_aliases

    from policy import licensing

    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}
    ns = _namespace_dirs(ctx.work_dir, ctx.pub)
    facts = licensing.load_table("licenses").get("licenses") or {}
    aliases = load_source_aliases()

    # The source tables legs 3 and 4 read, parsed once each: a table that
    # does not read or parse to a JSON object fails by name, once.
    source_table_docs: dict[Path, dict[str, Any] | None] = {}

    def _source_table(src: Path) -> dict[str, Any] | None:
        if src not in source_table_docs:
            source_table_docs[src] = _v8_json_object(src)
            if source_table_docs[src] is None:
                failures.append(
                    f"{src.relative_to(ctx.work_dir).as_posix()}: source table does not "
                    "read or parse as a JSON object"
                )
        return source_table_docs[src]

    # -- leg 1: rows — record JSONs + any exported row streams ----------- #
    flagged_rows: list[str] = []
    scanned = 0
    for p in _record_jsons(ctx.work_dir, ctx.pub):
        try:
            doc = _load_json(p)
        except (ValueError, OSError) as exc:
            failures.append(f"{p.relative_to(ctx.work_dir)}: unreadable record: {exc}")
            continue
        scanned += 1
        lic = str(doc.get("license") or (doc.get("licence") or {}).get("id") or "")
        required = bool(facts.get(lic, {}).get("attribution_required", True))
        for sref in doc.get("source_refs") or []:
            if required and not str(sref.get("attribution") or "").strip():
                flagged_rows.append(
                    f"{p.relative_to(ctx.work_dir)}: source {sref.get('source_id')!r} "
                    f"under attribution-required licence {lic!r} carries no attribution"
                )
    rights_rows = 0
    # Every row-stream line is a published JSON object; a line (or a whole
    # stream) that does not read or parse to one is a defect, counted and
    # recorded as one failure — never stepped over silently.
    bad_stream_lines: list[str] = []
    rel_root = ctx.work_dir / "r" / ctx.pub
    if rel_root.is_dir():
        for jf in sorted(rel_root.rglob("*.jsonl")):
            jf_rel = jf.relative_to(ctx.work_dir).as_posix()
            try:
                stream_lines = jf.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError) as exc:
                bad_stream_lines.append(f"{jf_rel}: unreadable row stream: {exc}")
                continue
            for i, line in enumerate(stream_lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    row = None
                if not isinstance(row, dict):
                    bad_stream_lines.append(f"{jf_rel}:{i + 1}")
                    continue
                rights = row.get("_rights") or {}
                if rights:
                    rights_rows += 1
                if (
                    rights.get("attribution_required")
                    and not str(rights.get("attribution") or "").strip()
                ):
                    flagged_rows.append(
                        f"{jf.relative_to(ctx.work_dir)}:{i + 1}: _rights declares "
                        "attribution_required with an empty attribution"
                    )
    failures.extend(flagged_rows[:10])
    if bad_stream_lines:
        examples = bad_stream_lines[:_V8_UNPARSEABLE_EXAMPLES]
        more = len(bad_stream_lines) - len(examples)
        failures.append(
            f"{len(bad_stream_lines)} row-stream line(s) under r/<pub>/ do not read or parse "
            f"as a JSON object (an unreadable stream counts once): {', '.join(examples)}"
            + (f" (+{more} more)" if more else "")
        )
    if scanned == 0:
        # SIG-ENG-042: the per-record source_refs attribution leg read no
        # record — an honest skip, never a vacuous pass. (Row-stream
        # ``_rights`` lines are still checked above; they do not stand in
        # for the published records.)
        skips.append(
            "0 records to check — no readable record JSON under r/<pub>/c/<comp>/entity/ "
            f"({rights_rows} row-stream _rights line(s) checked); the per-record "
            "attribution leg is unevaluable"
        )
    evidence["records_scanned"] = scanned
    evidence["rights_rows_scanned"] = rights_rows
    evidence["unparseable_row_stream_lines"] = {
        "count": len(bad_stream_lines),
        "examples": bad_stream_lines[:_V8_UNPARSEABLE_EXAMPLES],
    }
    evidence["attribution_failures"] = flagged_rows[:10]

    # -- leg 2: LICENCES.json — one licence + one attribution per --------- #
    #    compartment, served by this origin (the publish layer maps the
    #    bucket-root route; an origin that cannot answer it cannot prove
    #    the index — a recorded skip that blocks). D-P37.65a-22: the
    #    candidate itself carries ``{v,s}/<pub>/artifact/LICENCES.json``
    #    (``release build`` derives it; ``release sites`` places it), so the
    #    tree fallback finds it; a present but unreadable index fails.
    lic_doc: dict[str, Any] | None = None
    lic_src = ""
    res = ctx.fetcher.get("/LICENCES.json")
    if res.status == 200:
        try:
            lic_doc = json.loads(res.body)
            lic_src = "origin /LICENCES.json"
        except ValueError:
            failures.append("/LICENCES.json serves non-JSON bytes")
    else:
        for root in (ns["v"], ns["s"]):
            for cand in (root / "LICENCES.json", root / "artifact" / "LICENCES.json"):
                if cand.is_file():
                    lic_src = str(cand.relative_to(ctx.work_dir))
                    try:
                        lic_doc = _load_json(cand)
                    except (ValueError, OSError) as exc:
                        failures.append(f"{lic_src}: unreadable licence index: {exc}")
                    break
            if lic_src:
                break
    if lic_doc is not None and not isinstance(lic_doc, dict):
        failures.append(f"{lic_src}: the licence index is not a JSON object")
        lic_doc = None
    evidence["licence_index"] = lic_src or None
    # a present but malformed index is a recorded failure (above), never a skip
    if lic_doc is None and not lic_src:
        skips.append(
            "no LICENCES.json on this origin — the compartment licence index is unverifiable"
        )
    elif lic_doc is not None:
        comps = lic_doc.get("compartments") or []
        if not comps:
            failures.append("LICENCES.json declares no compartments")
        for c in comps:
            name = c.get("compartment") or "?"
            if not str(c.get("license") or "").strip():
                failures.append(f"LICENCES.json compartment {name!r}: no licence")
            if not str(c.get("attribution") or "").strip():
                failures.append(f"LICENCES.json compartment {name!r}: no attribution")
        evidence["compartments"] = len(comps)

    # -- leg 3: map/tile attribution names the upstream holders ---------- #
    # P37.65a (D-P37.65a-14): the holders the map must name are the
    # attribution strings its own rendered style declares —
    # ``map/style*.json`` ``sources[*].attribution`` (map-tiles.ts's
    # tileSourceAttribution — the same lines the page's
    # sig-map-attribution element joins). The pre-fix leg read a
    # ``map_contributor`` field off ``artifact/web/sources.json`` — the
    # licence table carries no such field, so the holder set silently
    # emptied. A style-less tree falls back to the fixture-era
    # ``map_contributor`` rows when present.
    # A map page is one with a ``map`` path segment; a substring test also
    # takes every place whose slug starts with "map" (Maplewood, Maple Grove).
    map_pages = [
        p for p in _html_files(ns["v"], ns["s"]) if "map" in p.relative_to(ctx.work_dir).parts[:-1]
    ]
    holders = set()
    holders_source = None
    style_files: list[Path] = []
    for root in (ns["v"], ns["s"]):
        style_files.extend(sorted((root / "map").glob("style*.json")))
    for style in style_files:
        # A style that does not parse to an object is a published defect —
        # and the holders it declares are lost with it — so it fails by
        # name rather than being stepped over.
        doc = _v8_json_object(style)
        if doc is None:
            failures.append(
                f"{style.relative_to(ctx.work_dir).as_posix()}: map style does not read or "
                "parse as a JSON object — its upstream holders are unknowable"
            )
            continue
        style_sources = doc.get("sources") or {}
        if not isinstance(style_sources, dict):
            failures.append(
                f"{style.relative_to(ctx.work_dir).as_posix()}: map style 'sources' is not "
                "an object — its upstream holders are unknowable"
            )
            continue
        for source in style_sources.values():
            if isinstance(source, dict):
                attribution = str(source.get("attribution") or "").strip()
                if attribution:
                    holders.add(attribution)
                    holders_source = "map/style*.json"
    if not holders:
        for root in (ns["v"], ns["s"]):
            src = root / "artifact" / "web" / "sources.json"
            if src.is_file():
                src_doc = _source_table(src)
                if src_doc is None:
                    continue
                for row in src_doc.get("sources") or src_doc.get("rows") or []:
                    if isinstance(row, dict) and row.get("map_contributor"):
                        name = str(row.get("name") or "").strip()
                        if name:
                            holders.add(name)
                            holders_source = str(src.relative_to(ctx.work_dir))
    for page in map_pages:
        text = _text_of(page.read_text(encoding="utf-8", errors="replace"))
        parser = _TagCollector()
        parser.feed(page.read_text(encoding="utf-8", errors="replace"))
        credited = any(
            "attribution" in (a.get("class") or "") or "attribution" in (a.get("id") or "")
            for _t, a in parser.tags
        )
        if not credited:
            failures.append(
                f"{page.relative_to(ctx.work_dir)}: a map page carries no attribution element"
            )
        for holder in sorted(holders):
            if holder not in text:
                failures.append(
                    f"{page.relative_to(ctx.work_dir)}: map attribution omits {holder!r}"
                )
    # SIG-ENG-042: a leg that compared nothing records a skip. 0 map pages
    # leaves nothing to credit; 0 holders leaves every page's holder check
    # with nothing to look for (the attribution-element check above still
    # runs on each page). 0 holders is a skip, not a pass, even though a
    # map that draws no upstream tile could honestly have none: the holder
    # set comes from the style alone, so V8 cannot tell that case from a
    # style that lost its attribution, and DR-C3-09 asks that the map name
    # every compartment's upstream holder. An operator waiver covers the
    # honest case.
    if not map_pages:
        skips.append(
            "0 map pages to check — no map page under v/<pub>/ or s/<pub>/; the "
            "map/tile attribution leg is unevaluable"
        )
    elif not holders:
        where = (
            f"{len(style_files)} map/style*.json file(s) declare no attributed source"
            if style_files
            else "no map/style*.json and no artifact/web/sources.json map_contributor row"
        )
        skips.append(
            f"0 upstream holders found for {len(map_pages)} map page(s) — {where}; the "
            "holder-naming leg is unevaluable"
        )
    evidence["map_pages"] = len(map_pages)
    evidence["upstream_holders"] = sorted(holders)
    evidence["holders_source"] = holders_source

    # -- leg 4: no source renders as a bare id or personal handle -------- #
    # P37.65a (D-P37.65a-14): the rendered source registry is
    # ``artifact/transparency/sources.json`` (``sig.source-row/1`` —
    # ``source_id`` + ``name``); the pre-fix leg read
    # ``artifact/web/sources.json`` expecting the same field names, but
    # that file is the ``sig.source-licence-table/1`` (camelCase
    # ``sourceId``, a licence ``attribution`` credit line, no ``name``)
    # so every row read as a false "bare id". Both artifacts are checked
    # under their own shapes: the registry rows keep the
    # bare/retired/handle rules verbatim; a licence-table row only flags
    # when its licence demands attribution and the credit line is empty
    # (a ``null`` credit on an ``attributionRequired: false`` row — CC0
    # and the like — is the declared absence, not a bare render).
    bare: list[str] = []
    source_tables: list[Path] = []
    for root in (ns["v"], ns["s"]):
        for rel in ("artifact/transparency/sources.json", "artifact/web/sources.json"):
            src = root / rel
            if src.is_file():
                source_tables.append(src)
    source_rows = 0
    for src in source_tables:
        table = _source_table(src)
        if table is None:
            continue
        for row in table.get("sources") or table.get("rows") or []:
            if not isinstance(row, dict):
                continue
            source_rows += 1
            src_rel = src.relative_to(ctx.work_dir)
            if "source_id" in row or "name" in row:
                sid = str(row.get("source_id") or "")
                name = str(row.get("name") or "").strip()
            else:
                sid = str(row.get("sourceId") or "")
                name = str(row.get("attribution") or "").strip()
                if not name and not row.get("attributionRequired"):
                    continue  # declared absence — the licence asks no credit
            if not name or name == sid:
                bare.append(f"{src_rel}: {sid!r} renders as a bare id")
                continue
            if aliases.resolve_token(name) != name or aliases.is_suppressed_value(name):
                bare.append(f"{src_rel}: {sid!r} renders a retired identifier")
            elif _HANDLE_RE.match(name):
                bare.append(f"{src_rel}: {sid!r} renders the handle-shaped {name!r}")
    failures.extend(bare[:10])
    # SIG-ENG-042: no source table, or tables with no rows, leaves the
    # render leg nothing to check — a skip, never a vacuous pass.
    if not source_tables:
        skips.append(
            "no source table — neither artifact/transparency/sources.json nor "
            "artifact/web/sources.json under v/<pub>/ or s/<pub>/; the bare-id/handle "
            "render leg is unevaluable"
        )
    elif source_rows == 0:
        skips.append(
            f"0 source rows to check in {len(source_tables)} source table(s); the "
            "bare-id/handle render leg is unevaluable"
        )
    evidence["bare_source_renders"] = bare[:10]
    evidence["source_tables"] = len(source_tables)
    evidence["source_rows"] = source_rows

    return _row(
        "V8",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"{scanned} record(s) · {evidence.get('compartments', 0)} compartment licence(s) · "
        f"{len(map_pages)} map page(s)",
        evidence={**evidence, "failures": failures[:30], "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


#: How many unparseable record/dossier paths V9's failure names (the full
#: count is always reported).
_V9_UNPARSEABLE_EXAMPLES = 10


def _v9_json_object(path: Path, work_dir: Path, unparseable: list[str]) -> dict[str, Any] | None:
    """``path``'s JSON object, or ``None`` with its work-dir-relative path
    appended to ``unparseable`` when it does not read, does not parse, or
    parses to something other than an object."""
    try:
        doc = _load_json(path)
    except (ValueError, OSError):
        doc = None
    if not isinstance(doc, dict):
        unparseable.append(path.relative_to(work_dir).as_posix())
        return None
    return doc


#: The ``placement@1`` checks (K4 §3.3; ``exports.placement.PLACEMENT_CHECKS``)
#: that flag a published point as lying outside its declared jurisdiction —
#: R4's ``outside_declared``/``outside_declared_country`` (located wins, the
#: declared pair kept beside it) and R6's ``outside_all_boundaries``. A
#: record carrying one of these in ``jurisdiction.check`` is the record-file
#: disclosure DR-C3-05 ("the export SHALL flag or withhold") and SIG-JUR-003
#: / SIG-JUR-004 require; the withheld answer is ``location.kind ==
#: "point_withheld"``, which never reaches the boundary leg.
_V9_OUTSIDE_CHECKS: frozenset[str] = frozenset(
    {"outside_declared", "outside_declared_country", "outside_all_boundaries"}
)

#: How many undisclosed out-of-boundary records V9's failure names (the
#: full count is always reported).
_V9_UNDISCLOSED_EXAMPLES = 10


def _v9_record_page(
    rec_path: Path, rec: Mapping[str, Any], work_dir: Path, pub: str
) -> tuple[Path | None, str | None]:
    """``(page, problem)`` — the released record page that renders ``rec``.

    The record names its own page: ``href`` (``PublishedRecord.bind`` —
    ``/r/<pub>/c/<comp>/entity/<type>/<id>/``), the route ``exports.release``
    emits the page at, beside the record JSON
    (``…/<type>/<id>.json`` → ``…/<type>/<id>/index.html``). Point records
    are site records (T0), never an entity-page kind, so they have no
    ``/entity/<url_type>/<slug>--<hash>/`` page; the ``/entity/<type>/<id>/``
    convenience stub is a pointer that renders neither the point nor a
    disclosure, so it is not where the disclosure lives.

    A record with no ``href`` resolves to the page beside its JSON. An
    ``href`` that does not normalise to a page under ``/r/<pub>/``, or names
    a page other than the one beside its JSON, cannot be mapped reliably:
    ``(None, reason)``."""
    sibling = rec_path.with_suffix("") / "index.html"
    href = rec.get("href")
    if href is None:
        return sibling, None
    route = _resolve_href("/", href) if isinstance(href, str) else None
    if route is None or not route.startswith(f"/r/{pub}/") or not route.endswith("/"):
        return None, f"its href {href!r} names no record page under /r/<pub>/"
    page = work_dir / route.strip("/") / "index.html"
    if page != sibling:
        return None, (
            f"its href {href!r} names a page other than the one beside its JSON "
            f"({sibling.relative_to(work_dir).as_posix()})"
        )
    return page, None


def check_v9(ctx: VerifyContext) -> dict[str, Any]:
    """Jurisdiction-coordinate sanity — no null-island or out-of-range
    point ships; the injected ``covers`` boundary oracle catches every
    surviving axis swap (the swapped pair inside the claimed jurisdiction
    while the true pair is outside — the mark43/Nottingham regression
    class); an out-of-boundary point is either withheld
    (``location.kind == "point_withheld"``) or a disclosed conflict on
    both surfaces that serve it — the record JSON's ``jurisdiction.check``
    is an outside-boundary check and its record page (the record's
    ``href``) renders that check's location-conflict sentence (DR-C3-05,
    SIG-JUR-003/004); each dossier artifact's geolocated count equals the
    bulk recomputation.

    No leg passes on empty input (SIG-ENG-042): 0 point records skips the
    point legs, 0 keyed dossiers skips the recompute leg, an out-of-boundary
    record whose record page is not in the tree skips the page-disclosure
    leg (a missing page withholds nothing — never counted as withheld), and
    a record or dossier JSON that does not parse to an object fails."""
    t0 = time.monotonic()
    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}
    ns = _namespace_dirs(ctx.work_dir, ctx.pub)

    # Every published record/dossier JSON this check reads must parse to a
    # JSON object: one that does not is a defect in the published tree,
    # recorded below as a failure — never skipped silently.
    unparseable: list[str] = []
    record_paths = _record_jsons(ctx.work_dir, ctx.pub)
    records: list[tuple[Path, dict[str, Any]]] = []
    for p in record_paths:
        doc = _v9_json_object(p, ctx.work_dir, unparseable)
        if doc is not None:
            # only the fields the legs below read: ~228k whole records held
            # at once took more than 11 GB (the tenth candidate)
            records.append(
                (p, {k: doc[k] for k in ("href", "jurisdiction", "location") if k in doc})
            )

    points = 0
    oracle_used = False
    disclosed_needed: list[tuple[Path, dict[str, Any], str]] = []
    for p, doc in records:
        rel = p.relative_to(ctx.work_dir).as_posix()
        loc = doc.get("location") or {}
        if not isinstance(loc, dict) or loc.get("kind") != "point":
            continue
        points += 1
        try:
            lat = float(loc["lat"])
            lon = float(loc["lon"])
        except (KeyError, TypeError, ValueError):
            failures.append(f"{rel}: point record carries a non-numeric lat/lon")
            continue
        if lat == 0.0 and lon == 0.0:
            failures.append(
                f"{rel}: null-island point (0,0) shipped — placement@1 must withhold it"
            )
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            failures.append(f"{rel}: out-of-range point ({lat}, {lon})")
            continue
        jur = doc.get("jurisdiction") or {}
        claim = str(jur.get("jkey") or jur.get("id") or "")
        if ctx.covers is None:
            continue  # the oracle legs record their skip below
        oracle_used = True
        inside = bool(ctx.covers(claim, lat, lon))
        swapped = bool(ctx.covers(claim, lon, lat))
        if swapped and not inside:
            failures.append(
                f"{rel}: axis swap — ({lat},{lon}) is outside {claim or '?'} but the swapped "
                "pair is inside it (mark43)"
            )
        elif not inside:
            disclosed_needed.append(
                (p, doc, f"{rel}: ({lat},{lon}) outside claimed {claim or '?'}")
            )
    if points == 0:
        # SIG-ENG-042: with no point record the null-island, range,
        # axis-swap and boundary legs evaluated nothing — an honest skip
        # (folded by _aggregate: any skip blocks), never a vacuous pass.
        why_none = (
            f"none of the {len(records)} parseable record JSON(s) carries a point location"
            if records
            else "no parseable record JSON under r/<pub>/c/<comp>/entity/"
        )
        skips.append(
            f"0 point records to check — {why_none}; the null-island, range, axis-swap "
            "and boundary legs are unevaluable"
        )
    elif ctx.covers is None:
        skips.append(
            f"{points} point record(s) but no covers oracle — the boundary legs are unevaluable"
        )
    evidence["record_jsons"] = len(record_paths)
    evidence["point_records"] = points
    evidence["boundary_oracle"] = "injected" if oracle_used else ("absent" if points else "unused")

    # Out-of-boundary survivors (G3 V9 row; DR-C3-05: "the export SHALL
    # flag or withhold" such points). A record that reaches this leg still
    # ships ``location.kind == "point"`` — the withheld answer
    # (``point_withheld``) never gets here — so both surfaces that serve
    # the point must carry the disclosure:
    #   * the record JSON: ``jurisdiction.check`` in _V9_OUTSIDE_CHECKS
    #     (SIG-JUR-003's carried placement check; K4 §3.4's record-level
    #     block);
    #   * its released record page (the record's own ``href``): the
    #     location-conflict sentence the page's quality basis renders for
    #     that check (``exports.record_basis.location_check_text``).
    # A missing record page withholds nothing — the JSON still serves the
    # point — so it is never counted as withheld: the page leg records a
    # skip naming the record (a dead record link itself is V1/V5's to
    # fail), and the JSON leg still decides.
    from exports.record_basis import location_check_text

    undisclosed: list[str] = []
    page_absent: list[str] = []
    page_disclosed = 0
    record_flagged = 0
    for rec_path, rec, why in disclosed_needed:
        jur = rec.get("jurisdiction") or {}
        check = str(jur.get("check") or "") if isinstance(jur, dict) else ""
        problems: list[str] = []
        if check in _V9_OUTSIDE_CHECKS:
            record_flagged += 1
        else:
            problems.append(
                "the record JSON carries no outside-boundary jurisdiction.check "
                f"(got {check or 'none'!r}; want one of {sorted(_V9_OUTSIDE_CHECKS)})"
            )
        page, map_problem = _v9_record_page(rec_path, rec, ctx.work_dir, ctx.pub)
        if page is None:
            problems.append(f"its record page cannot be resolved — {map_problem}")
        elif not page.is_file():
            page_absent.append(
                f"{why}: record page {page.relative_to(ctx.work_dir).as_posix()} is not in "
                "the tree (the record JSON still serves the point — not withheld)"
            )
        else:
            text = _text_of(page.read_text(encoding="utf-8", errors="replace"))
            sentence = (
                location_check_text(check, jurisdiction_name=jur.get("id"))
                if check in _V9_OUTSIDE_CHECKS
                else ""
            )
            if sentence and " ".join(sentence.split()) in text:
                page_disclosed += 1
            else:
                problems.append(
                    f"its record page {page.relative_to(ctx.work_dir).as_posix()} renders "
                    "no location-conflict disclosure"
                )
        if problems:
            undisclosed.append(f"{why} — served undisclosed: " + "; ".join(problems))
    if undisclosed:
        examples = undisclosed[:_V9_UNDISCLOSED_EXAMPLES]
        more = len(undisclosed) - len(examples)
        failures.append(
            f"{len(undisclosed)} out-of-boundary point record(s) served without a "
            "disclosed-conflict rendering (neither withheld nor flagged — DR-C3-05): "
            + " | ".join(examples)
            + (f" (+{more} more)" if more else "")
        )
    if page_absent:
        examples = page_absent[:_V9_UNDISCLOSED_EXAMPLES]
        more = len(page_absent) - len(examples)
        skips.append(
            f"{len(page_absent)} out-of-boundary point record(s) have no record page in the "
            "tree — the page-disclosure leg is unevaluable for them: "
            + " | ".join(examples)
            + (f" (+{more} more)" if more else "")
        )
    evidence["out_of_boundary"] = [w for _p, _d, w in disclosed_needed][:10]
    evidence["out_of_boundary_disclosure"] = {
        "out_of_boundary": len(disclosed_needed),
        "record_flagged": record_flagged,
        "page_disclosed": page_disclosed,
        "page_absent": len(page_absent),
        "undisclosed": len(undisclosed),
    }

    # per-dossier geolocated counts vs the artifact ---------------------- #
    # The tree publishes one row per camera; ``rollup.records`` counts the
    # member records, so it is higher where members were merged. The rollup
    # names its published rows: those must equal the recount exactly, and the
    # member-record counts may exceed it by at most the records merged away.
    dossiers_checked = 0
    recs_by_slug: dict[str, int] = {}
    recs_by_jkey: dict[str, int] = {}
    geo_by_jkey: dict[str, int] = {}
    for _p, doc in records:
        jur = doc.get("jurisdiction") or {}
        slug = str(jur.get("slug_path") or "unplaced")
        recs_by_slug[slug] = recs_by_slug.get(slug, 0) + 1
        for jkey in jur.get("chain") or ([jur["jkey"]] if jur.get("jkey") else []):
            recs_by_jkey[str(jkey)] = recs_by_jkey.get(str(jkey), 0) + 1
            loc = doc.get("location") or {}
            if isinstance(loc, dict) and loc.get("kind") == "point":
                geo_by_jkey[str(jkey)] = geo_by_jkey.get(str(jkey), 0) + 1
    for root_name in ("v", "s"):
        droot = ns[root_name] / "artifact" / "web" / "dossiers"
        if not droot.is_dir():
            continue
        for dfile in sorted(droot.rglob("*.json")):
            if dfile.name == "index.json":
                continue
            ddoc = _v9_json_object(dfile, ctx.work_dir, unparseable)
            if ddoc is None:
                continue
            dossiers_checked += 1
            rel = dfile.relative_to(ctx.work_dir).as_posix()
            jkey = ddoc.get("jurisdiction_key")
            slug_path = str(ddoc.get("slug_path") or "")
            rollup = ddoc.get("rollup") or {}
            declared_records = int(rollup.get("records") or 0)
            want = recs_by_jkey.get(str(jkey), 0) if jkey else recs_by_slug.get("unplaced", 0)
            inflation = rollup.get("dossier_inflation_vs_lineage_roots") or {}
            merged = 0
            if "measured" in inflation:
                published = int(inflation.get("published_rows") or 0)
                merged = declared_records - published
                if published != want:
                    failures.append(f"{rel}: published_rows {published} != recomputed {want}")
                if merged < 0:
                    failures.append(
                        f"{rel}: rollup.records {declared_records} < published_rows {published}"
                    )
                    merged = 0
            elif declared_records != want:
                failures.append(f"{rel}: rollup.records {declared_records} != recomputed {want}")
            placed_here = int(rollup.get("records_placed_only_here") or 0)
            want_here = recs_by_slug.get(slug_path, 0)
            if not want_here <= placed_here <= want_here + merged:
                failures.append(
                    f"{rel}: rollup.records_placed_only_here {placed_here} "
                    f"!= recomputed {want_here}"
                    + (f" (+ at most {merged} merged)" if merged else "")
                )
            geo_rows = [
                r
                for s in ddoc.get("sections") or []
                for r in (s.get("rows") or [])
                if "geolocated" in str(r.get("label") or "").lower()
            ]
            for r in geo_rows:
                want_geo = geo_by_jkey.get(str(jkey), 0) if jkey else 0
                if not want_geo <= int(r.get("value") or 0) <= want_geo + merged:
                    failures.append(
                        f"{rel}: 'geolocated' row {r.get('value')} != recomputed {want_geo}"
                        + (f" (+ at most {merged} merged)" if merged else "")
                    )
    evidence["dossiers_checked"] = dossiers_checked
    if dossiers_checked == 0:
        # D-P37.65a-23 (SIG-ENG-042): an empty dossier set is not a pass —
        # the per-dossier recompute leg had nothing to evaluate, so it
        # records an honest skip (folded by _aggregate: any skip blocks).
        skips.append(
            "0 keyed dossiers to check — no artifact/web/dossiers/<slug-path>.json "
            "(export not placement-bound); the per-dossier rollup/geolocated "
            "recompute leg is unevaluable"
        )
    if unparseable:
        # A published record or dossier that is not a JSON object is a
        # defect, not an input to step over: one failure naming the count
        # and the first examples (the full count rides the evidence).
        examples = unparseable[:_V9_UNPARSEABLE_EXAMPLES]
        more = len(unparseable) - len(examples)
        failures.insert(
            0,
            f"{len(unparseable)} published record/dossier JSON file(s) do not parse as a "
            f"JSON object: {', '.join(examples)}" + (f" (+{more} more)" if more else ""),
        )
    evidence["unparseable_json"] = {
        "count": len(unparseable),
        "examples": unparseable[:_V9_UNPARSEABLE_EXAMPLES],
    }
    evidence["failures"] = failures[:30]
    return _row(
        "V9",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"{points} point record(s) · {dossiers_checked} dossier artifact(s)",
        evidence={**evidence, "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


def check_v10(ctx: VerifyContext) -> dict[str, Any]:
    """Withdrawal barrier — the CURRENT registry's disposition set
    re-derives to exactly the deny map the served conf generation carries,
    and every declared alias answers 410 with that route's own
    ``sig.tombstone/1`` body under the recorded ``X-SIG-Conf-Gen``.
    S mode probes every alias; P mode probes every alias of a disposition
    new since the prior generation plus a deterministic 20-alias sample
    (§5.5 verbatim)."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="sig-v10-") as work:
        return _check_v10(ctx, Path(work))


def _check_v10(ctx: VerifyContext, work: Path) -> dict[str, Any]:
    """:func:`check_v10` over the throwaway ``work`` directory."""
    t0 = time.monotonic()
    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}
    if ctx.store is None:
        return _row(
            "V10",
            ctx.mode,
            "skip",
            "no registry store — the disposition set is underivable (blocks)",
            evidence={"skipped_legs": ["store absent"]},
            duration=time.monotonic() - t0,
        )
    from . import release_conf as rc
    from . import release_reversal as rr

    gen = rc.current_generation(ctx.store)
    gen_doc = rc.read_generation(ctx.store, gen) if gen else None
    served_pub = str((gen_doc or {}).get("publication_id") or "")
    evidence["conf_gen"] = gen

    # -- the expected barrier — re-derived over a throwaway names-and-
    #    metadata staged view (D-P37.65a-12): the deny map needs
    #    dispositions + names + metadata objects, never the staged
    #    payload bytes (SIG-REL-006's metadata-only contract) ---------- #
    view_root: Path | None = None
    try:
        expected_conf = rr.derive_withdrawal_barrier(
            ctx.store, work, active_pub=served_pub or ctx.pub
        )
        view_root = work / "registry-view"
    except Exception as exc:  # noqa: BLE001 — a store that cannot list/read fails closed
        skips.append(f"barrier underivable on this store: {type(exc).__name__}: {exc}")
        expected_conf = b""
    expected_map = _parse_deny_map(expected_conf)

    # -- the served map — the recorded generation's withdrawn.conf ------- #
    served_map: dict[str, str] | None = None
    if gen:
        body = ctx.store.read(rc._conf_name(gen, "withdrawn.conf"))
        if body is not None:
            served_map = _parse_deny_map(body)
    if served_map is None:
        if expected_map:
            failures.append("the served conf generation carries no withdrawn.conf")
        served_map = {}
    else:
        missing = sorted(set(expected_map) - set(served_map))
        extra = sorted(set(served_map) - set(expected_map))
        for a in missing[:10]:
            failures.append(f"disposition alias {a} is not denied by the served generation")
        for a in extra[:10]:
            failures.append(f"served generation denies {a} with no current disposition")
    evidence["expected_aliases"] = len(expected_map)
    evidence["served_aliases"] = len(served_map)

    # -- the probe legs --------------------------------------------------- #
    if expected_map and ctx.origin_kind == "tree" and not getattr(ctx.fetcher, "deny_map", None):
        skips.append(
            "the tree fetcher carries no deny map — the served barrier is unverifiable "
            "(pass deny_conf + tombstone_root)"
        )
    probed: list[dict[str, Any]] = []
    probe_set = sorted(expected_map)
    if ctx.mode == "P" and gen > 1:
        # all-new-since-last-release plus a deterministic sample of the rest
        prev_body = ctx.store.read(rc._conf_name(gen - 1, "withdrawn.conf"))
        prev_aliases = set(_parse_deny_map(prev_body)) if prev_body else set()
        new = sorted(set(expected_map) - prev_aliases)
        rest = sorted(
            (set(expected_map) & prev_aliases),
            key=lambda a: _sha256(a.encode()),
        )[: ctx.v10_sample or P_V10_SAMPLE]
        probe_set = sorted(set(new) | set(rest))
        evidence["p_sample"] = {"new": len(new), "sampled": len(rest), "total": len(expected_map)}
    for alias in probe_set:
        res = ctx.fetcher.get(alias)
        row: dict[str, Any] = {"alias": alias, "status": res.status}
        expected_body_rel = expected_map[alias].lstrip("/")
        want_body = (
            (view_root / "staged" / expected_body_rel).read_bytes()
            if view_root is not None and (view_root / "staged" / expected_body_rel).is_file()
            else None
        )
        if res.status != 410:
            failures.append(f"{alias}: HTTP {res.status}, expected 410")
        elif want_body is not None and res.body != want_body:
            failures.append(f"{alias}: 410 but not that route's own sig.tombstone/1 body")
        served_gen = _header(res.headers, "X-SIG-Conf-Gen")
        if str(gen) not in served_gen:
            failures.append(f"{alias}: X-SIG-Conf-Gen {served_gen!r} != recorded {gen}")
        probed.append(row)
    evidence["probed"] = probed[:40]
    evidence["failures"] = failures[:30]
    return _row(
        "V10",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"{len(expected_map)} disposition alias(es) · {len(probed)} probed · gen {gen}",
        evidence={**evidence, "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


def check_v14(ctx: VerifyContext) -> dict[str, Any]:
    """Diff sanity — the six deltas vs the current latest (per-compartment
    records, source set, licence set, route set, template fingerprint,
    version/schema), emitted as evidence for the classifier; the §7.3
    drift bounds (−2 %/+15 % total records, −5 %/+50 % per compartment, a
    source losing >20 % of its records) are this check's failures. V14
    emits the evidence; it never assigns the release class."""
    t0 = time.monotonic()
    failures: list[str] = []
    skips: list[str] = []
    deltas: dict[str, Any] = {}

    prev_pub = ctx.previous_pub
    if prev_pub is None and ctx.store is not None:
        body = ctx.store.read("registry/latest.json")
        if body is not None:
            cand = str(json.loads(body).get("publication_id") or "")
            if cand != ctx.pub:
                prev_pub = cand
            else:
                # P posture would compare the release to itself — take the
                # promoted predecessor from the catalog instead.
                cat = ctx.store.read("registry/catalog.json")
                if cat is not None:
                    for e in json.loads(cat).get("publications") or []:
                        if e.get("publication_id") != ctx.pub and e.get("state") == "promoted":
                            prev_pub = str(e["publication_id"])
    prev_dir = ctx.previous_dir
    if prev_dir is None and getattr(ctx.store, "root", None) is not None:
        cand_dir = Path(ctx.store.root) / "staged"
        if (cand_dir / "releases" / (prev_pub or "")).is_dir():
            prev_dir = cand_dir
    if prev_pub is None or prev_dir is None:
        skips.append(
            "no baseline release — the registry names no prior latest or its "
            "tree is unreachable (first release: the deltas are unbounded by contract)"
        )
        deltas["baseline"] = None
        cur_cat = _load_json(ctx.work_dir / "releases" / ctx.pub / "catalog_entry.json")
        deltas["records"] = {
            "total": {"previous": 0, "current": int(cur_cat.get("record_count") or 0)}
        }
        return _row(
            "V14",
            ctx.mode,
            _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
            "baseline absent — deltas unbounded (first release)",
            evidence={"deltas": deltas, "skipped_legs": skips},
            duration=time.monotonic() - t0,
        )

    prev_cat_path = prev_dir / "releases" / prev_pub / "catalog_entry.json"
    cur_cat_path = ctx.work_dir / "releases" / ctx.pub / "catalog_entry.json"
    if not prev_cat_path.is_file() or not cur_cat_path.is_file():
        missing_pub = prev_pub if not prev_cat_path.is_file() else ctx.pub
        skips.append(f"catalog_entry.json absent for {missing_pub}")
        prev_cat, cur_cat = {}, {}
    else:
        prev_cat, cur_cat = _load_json(prev_cat_path), _load_json(cur_cat_path)
    deltas["baseline"] = {"publication_id": prev_pub, "dir": str(prev_dir)}

    # -- records: total + per-compartment, §7.3's verbatim bounds -------- #
    def _comp_counts(cat: dict[str, Any]) -> dict[str, int]:
        return {
            str(c.get("compartment")): int(c.get("record_count") or c.get("records") or 0)
            for c in cat.get("compartments") or []
        }

    prev_comps, cur_comps = _comp_counts(prev_cat), _comp_counts(cur_cat)
    rec_delta: dict[str, Any] = {}
    for comp in sorted(set(prev_comps) | set(cur_comps)):
        p, c = prev_comps.get(comp, 0), cur_comps.get(comp, 0)
        pct = ((c - p) / p * 100.0) if p else (100.0 if c else 0.0)
        rec_delta[comp] = {"previous": p, "current": c, "pct": round(pct, 2)}
        if p and (pct < -5.0 or pct > 50.0):
            failures.append(f"compartment {comp}: {pct:+.1f}% records (§7.3 bound −5%/+50%)")
    pt, ct = sum(prev_comps.values()), sum(cur_comps.values())
    if pt:
        tpct = (ct - pt) / pt * 100.0
        if tpct < -2.0 or tpct > 15.0:
            failures.append(f"total records {pt} → {ct} ({tpct:+.1f}%; §7.3 bound −2%/+15%)")
    deltas["records"] = {"per_compartment": rec_delta, "total": {"previous": pt, "current": ct}}

    # -- source set + per-source record share (a source losing >20 % ----- #
    #    of its records is a §7.3 flag) ----------------------------------- #
    def _source_counts(root_dir: Path, rpub: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in _record_jsons(root_dir, rpub):
            try:
                doc = _load_json(p)
            except (ValueError, OSError):
                continue
            seen = {
                str(s.get("source_id")) for s in doc.get("source_refs") or [] if s.get("source_id")
            }
            for sid in seen:
                out[sid] = out.get(sid, 0) + 1
        return out

    prev_srcs = _source_counts(prev_dir, prev_pub)
    cur_srcs = _source_counts(ctx.work_dir, ctx.pub)
    deltas["sources"] = {
        "added": sorted(set(cur_srcs) - set(prev_srcs)),
        "removed": sorted(set(prev_srcs) - set(cur_srcs)),
    }
    for sid in sorted(set(prev_srcs) & set(cur_srcs)):
        if cur_srcs[sid] < 0.8 * prev_srcs[sid]:
            failures.append(
                f"source {sid}: {prev_srcs[sid]} → {cur_srcs[sid]} records (loses >20% — §7.3 flag)"
            )
    for sid in deltas["sources"]["removed"]:
        if prev_srcs[sid]:
            failures.append(f"source {sid}: {prev_srcs[sid]} → 0 records (dropped — §7.3 flag)")

    # -- licence set ------------------------------------------------------ #
    def _licence_set(root_dir: Path, rpub: str) -> set[str]:
        out = set()
        man = root_dir / "releases" / rpub / "integrity_manifest.json"
        if man.is_file():
            for a in _load_json(man).get("artifacts") or []:
                lic = str(a.get("license") or "")
                if lic:
                    out.add(lic)
        for p in _record_jsons(root_dir, rpub):
            try:
                lic = str(_load_json(p).get("license") or "")
            except (ValueError, OSError):
                continue
            if lic:
                out.add(lic)
        return out

    prev_lic, cur_lic = _licence_set(prev_dir, prev_pub), _licence_set(ctx.work_dir, ctx.pub)
    deltas["licences"] = {
        "added": sorted(cur_lic - prev_lic),
        "removed": sorted(prev_lic - cur_lic),
    }

    # -- route set (the manifest's artifact paths are the release's ---- #
    #    routes verbatim) ------------------------------------------------ #
    def _route_set(root_dir: Path, rpub: str) -> set[str]:
        man = root_dir / "releases" / rpub / "integrity_manifest.json"
        if not man.is_file():
            return set()
        return {str(a.get("path")) for a in _load_json(man).get("artifacts") or []}

    prev_routes, cur_routes = _route_set(prev_dir, prev_pub), _route_set(ctx.work_dir, ctx.pub)
    deltas["routes"] = {
        "added": len(cur_routes - prev_routes),
        "removed": len(prev_routes - cur_routes),
        "added_paths": sorted(cur_routes - prev_routes)[:50],
        "removed_paths": sorted(prev_routes - cur_routes)[:50],
    }

    # -- template fingerprint — REL-06's artifact; absent inputs record -- #
    #    ``unavailable`` evidence, never a fabricated delta --------------- #
    prev_rel = (
        _load_json(prev_dir / "releases" / prev_pub / "release.json")
        if (prev_dir / "releases" / prev_pub / "release.json").is_file()
        else {}
    )
    cur_rel = _site_release(ctx.work_dir, ctx.pub) or {}
    prev_fp = (prev_rel.get("site") or {}).get("template_fingerprint") or prev_rel.get(
        "template_fingerprint"
    )
    cur_fp = (cur_rel.get("site") or {}).get("template_fingerprint") or cur_rel.get(
        "template_fingerprint"
    )
    deltas["template_fingerprint"] = (
        {"previous": prev_fp, "current": cur_fp, "changed": prev_fp != cur_fp}
        if prev_fp is not None or cur_fp is not None
        else {"state": "unavailable", "owner": "REL-06 template-fingerprint machinery (row 337)"}
    )

    # -- version/schema delta — a schema regression is an incompatible --- #
    #    transition (§7.3) ----------------------------------------------- #
    def _versions(root_dir: Path, rpub: str) -> dict[str, Any]:
        desc_path = root_dir / "releases" / rpub / "descriptor.json"
        cat_path = root_dir / "releases" / rpub / "catalog_entry.json"
        out: dict[str, Any] = {}
        if desc_path.is_file():
            d = _load_json(desc_path)
            out["descriptor_schema"] = d.get("schema")
            out["descriptor_version"] = (d.get("descriptor") or {}).get("version")
            out["ruleset_version"] = (d.get("reproducibility") or {}).get("ruleset_version")
        if cat_path.is_file():
            out["catalog_schema"] = _load_json(cat_path).get("schema")
        rel = (
            _load_json(root_dir / "releases" / rpub / "release.json")
            if (root_dir / "releases" / rpub / "release.json").is_file()
            else {}
        )
        out["site_schema"] = rel.get("schema")
        return out

    vdelta = {
        "previous": _versions(prev_dir, prev_pub),
        "current": _versions(ctx.work_dir, ctx.pub),
    }
    deltas["version_schema"] = vdelta
    for key, pv, cv in (
        (
            "descriptor_schema",
            vdelta["previous"].get("descriptor_schema"),
            vdelta["current"].get("descriptor_schema"),
        ),
        (
            "catalog_schema",
            vdelta["previous"].get("catalog_schema"),
            vdelta["current"].get("catalog_schema"),
        ),
        (
            "site_schema",
            vdelta["previous"].get("site_schema"),
            vdelta["current"].get("site_schema"),
        ),
    ):
        if pv and cv:

            def _ver(s: str) -> int:
                m = re.search(r"/(\d+)$", str(s))
                return int(m.group(1)) if m else 0

            if _ver(cv) < _ver(pv):
                failures.append(f"{key} regressed {pv!r} → {cv!r} — an incompatible transition")

    return _row(
        "V14",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"vs {str(prev_pub)[:18]}…: {ct} records ({pt} prior) · "
        f"{len(deltas['sources'].get('added', []))} source(s) added · "
        f"{deltas['routes'].get('added', 0)} route(s) added",
        evidence={"deltas": deltas, "failures": failures[:30], "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


def check_v15(ctx: VerifyContext) -> dict[str, Any]:
    """Quality hook (SIG-CONF-007's release surface) — consume the
    ``sig.quality-report/1`` and run ``exports.quality.run_release_gate``
    over it: zero ratchet regressions, zero enforce failures, zero
    not-evaluable enforce checks (ADR-260's GQ-20 first-release
    baseline-established pass is the gate's, carried in the evidence). A
    ratchet regression surfaces the Class-S signal verbatim. An absent or
    unreadable report is a skip — it blocks. The gate is hosted here, never re-implemented."""
    t0 = time.monotonic()
    from exports.quality import run_release_gate

    report = ctx.quality_report
    if report is None:
        return _row(
            "V15",
            ctx.mode,
            "skip",
            "no quality report — the sig.quality-report/1 input is absent (blocks)",
            evidence={"skipped_legs": ["quality_report absent"]},
            duration=time.monotonic() - t0,
        )
    if isinstance(report, (str, Path)):
        try:
            report = json.loads(Path(report).read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            return _row(
                "V15",
                ctx.mode,
                "skip",
                f"quality report unreadable: {exc} (blocks)",
                evidence={"skipped_legs": [f"unreadable: {exc}"]},
                duration=time.monotonic() - t0,
            )
    try:
        gate = run_release_gate(report)
    except Exception as exc:  # noqa: BLE001 — a malformed report fails the gate
        return _row(
            "V15",
            ctx.mode,
            "fail",
            f"quality gate could not evaluate the report: {exc}",
            evidence={"error": f"{type(exc).__name__}: {exc}"},
            duration=time.monotonic() - t0,
        )
    status = "pass" if gate.get("verdict") == "pass" else "fail"
    detail = (
        f"quality gate {gate.get('verdict')}: {len(gate.get('enforce_failures') or [])} "
        f"enforce failure(s) · {len(gate.get('ratchet_regressions') or [])} ratchet "
        f"regression(s) · {len(gate.get('not_evaluable_enforce') or [])} not-evaluable"
    )
    if gate.get("baseline_established"):
        # ADR-260: GQ-20's first-release pass rests on two recorded signals,
        # not a measured retention figure — said so on the row.
        detail += f" · baseline established (first release): {gate['baseline_established']}"
    if gate.get("invalid_baseline_established"):
        detail += (
            f" · {len(gate['invalid_baseline_established'])} invalid baseline-established "
            "claim(s) (ADR-260)"
        )
    if gate.get("class_s"):
        detail += " — Class S"
    return _row(
        "V15",
        ctx.mode,
        status,
        detail,
        evidence={
            "gate": {
                "verdict": gate.get("verdict"),
                "enforce_failures": gate.get("enforce_failures"),
                "not_evaluable_enforce": gate.get("not_evaluable_enforce"),
                "ratchet_regressions": gate.get("ratchet_regressions"),
                "baseline_established": gate.get("baseline_established"),
                "invalid_baseline_established": gate.get("invalid_baseline_established"),
            },
            "class_s_signal": bool(gate.get("class_s")),
        },
        duration=time.monotonic() - t0,
    )


def check_p1(ctx: VerifyContext) -> dict[str, Any]:
    """The hosted probes (P-mode row) — the origin's ``/releases/latest.json``
    publication id equals its ``/release.json``'s; the release is younger
    than 35 days; the served ``X-SIG-Conf-Gen`` equals the registry's
    recorded generation; and the cadence table declares the P1 trigger
    targets (``sig-release-*`` kinds + the absence probes)."""
    t0 = time.monotonic()
    failures: list[str] = []
    skips: list[str] = []
    evidence: dict[str, Any] = {}
    now = ctx.now or datetime.now(UTC)

    # -- latest.json ↔ release.json -------------------------------------- #
    res = ctx.fetcher.get("/releases/latest.json")
    if res.status != 200:
        failures.append(f"/releases/latest.json answered {res.status}")
        latest_pub = ""
    else:
        try:
            latest_pub = str(json.loads(res.body).get("publication_id") or "")
        except ValueError:
            failures.append("/releases/latest.json is not JSON")
            latest_pub = ""
    res2 = ctx.fetcher.get("/release.json")
    if res2.status != 200:
        failures.append(f"/release.json answered {res2.status}")
    else:
        try:
            rel_pub = str(json.loads(res2.body).get("publication_id") or "")
        except ValueError:
            failures.append("/release.json is not JSON")
            rel_pub = ""
        else:
            if latest_pub and rel_pub != latest_pub:
                failures.append(
                    f"/release.json names {rel_pub} but /releases/latest.json names {latest_pub}"
                )
    evidence["latest_publication_id"] = latest_pub or None

    # -- freshness: release age < 35 days --------------------------------- #
    stamp: str | None = None
    if res.status == 200:
        try:
            stamp = json.loads(res.body).get("activated_at")
        except ValueError:
            stamp = None
    if stamp is None:
        site = _site_release(ctx.work_dir, ctx.pub) or {}
        stamp = (
            str(
                site.get("as_of_world")
                or (site.get("snapshot") or {}).get("as_of_world")
                or site.get("built_at")
                or ""
            )
            or None
        )
    if stamp is None:
        skips.append("no activated_at/as_of_world — release age unverifiable")
    else:
        parsed = RI.parse_instant(stamp)
        if parsed is None:
            skips.append(f"release timestamp {stamp!r} unparsable — age unverifiable")
        else:
            age_days = (now - parsed).total_seconds() / 86400.0
            evidence["release_age_days"] = round(age_days, 2)
            if age_days > P1_MAX_AGE_DAYS:
                failures.append(f"release age {age_days:.1f}d exceeds {P1_MAX_AGE_DAYS}d")

    # -- conf generation: served == recorded ------------------------------ #
    if ctx.store is None:
        skips.append("no registry store — the recorded conf generation is unreadable")
    else:
        from . import release_conf as rc

        gen = rc.current_generation(ctx.store)
        res3 = ctx.fetcher.get("/")
        served = _header(res3.headers, "X-SIG-Conf-Gen")
        evidence["conf_gen"] = {"recorded": gen, "served": served or None}
        if not served:
            skips.append("origin serves no X-SIG-Conf-Gen header — the generation leg cannot run")
        elif served != str(gen):
            failures.append(f"origin serves conf-gen {served}, registry records {gen}")

    # -- cadence declarations — the P1 trigger points exist -------------- #
    cadence_path = (
        ctx.cadence_path
        or (Path(ctx.repo_root) / "ops" / "cadence.toml" if ctx.repo_root else None)
        or (Path(__file__).resolve().parents[3] / "ops" / "cadence.toml")
    )
    try:
        from .scheduled import load_cadence

        cfg = load_cadence(cadence_path)
        kinds = {t.kind for t in cfg.probe_targets}
        names = {t.name for t in cfg.probe_targets}
        want = {"sig-release-pointer", "sig-release-age", "sig-conf-gen"}
        missing = sorted(want - kinds)
        if missing:
            failures.append(f"cadence.toml declares no {missing} probe target(s)")
        if not any(n.startswith("absent-api-release") for n in names):
            failures.append(
                "cadence.toml declares no release absence target (absent-api-release-*)"
            )
        evidence["p1_targets"] = sorted(n for n in names if "release" in n or "conf" in n)
    except Exception as exc:  # noqa: BLE001 — an unreadable cadence is a recorded gap
        skips.append(f"cadence.toml unreadable: {type(exc).__name__}: {exc}")

    evidence["failures"] = failures[:30]
    return _row(
        "P1",
        ctx.mode,
        _aggregate(["fail" if failures else "pass"] + ["skip"] * len(skips)),
        f"latest={str(latest_pub)[:14]}… · age={evidence.get('release_age_days')}d · "
        f"gen={evidence.get('conf_gen', {}).get('served')}",
        evidence={**evidence, "skipped_legs": skips},
        duration=time.monotonic() - t0,
    )


_CHECK_FNS = {
    "V1": check_v1,
    "V2": check_v2,
    "V3": check_v3,
    "V4": check_v4,
    "V5": check_v5,
    "V6": check_v6,
    "V7": check_v7,
    "V8": check_v8,
    "V9": check_v9,
    "V10": check_v10,
    "V11": check_v11,
    "V12": check_v12,
    "V13": check_v13,
    "V14": check_v14,
    "V15": check_v15,
    "P1": check_p1,
}


# --------------------------------------------------------------------------- #
# The suite                                                                    #
# --------------------------------------------------------------------------- #

#: The only release class under which a waiver may cover a failed/skipped
#: check — and even then V12 is never waivable (Part VIII's scrub gate
#: has no override).
WAIVABLE_CLASS = "class_s"
NEVER_WAIVABLE = frozenset({"V12"})


def apply_waivers(
    rows: list[dict[str, Any]],
    *,
    release_class: str | None,
    waivers: tuple[str, ...],
) -> dict[str, Any]:
    """The block/waiver contract (deliverable 10): any failure or skip
    blocks promotion; a waiver exists only under Class S and is recorded
    in the readout — ``V12`` is never waivable.

    Returns ``{verdict, promotion_blocked, waivers, uncovered}`` where
    ``verdict`` ∈ ``pass | waived | blocked``.
    """
    verdict = "pass"
    applied: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    uncovered: list[str] = [r["check"] for r in rows if r["status"] != "pass"]
    waiver_map: dict[str, str] = {}
    for w in waivers:
        check, _, ref = w.partition("=")
        waiver_map[check.strip()] = ref.strip()
    for check_id in list(uncovered):
        if check_id in NEVER_WAIVABLE:
            ignored.append({"check": check_id, "reason": "never waivable (Part VIII)"})
            continue
        wref: str | None = waiver_map.get(check_id)
        if wref is None:
            continue
        if release_class != WAIVABLE_CLASS:
            ignored.append(
                {
                    "check": check_id,
                    "ref": wref,
                    "reason": f"class is {release_class!r}, waivers need class_s",
                }
            )
            continue
        applied.append({"check": check_id, "ref": wref, "class": "class_s"})
        uncovered.remove(check_id)
    if uncovered:
        verdict = "blocked"
    elif applied:
        verdict = "waived"
    return {
        "verdict": verdict,
        "promotion_blocked": verdict == "blocked",
        "waivers": applied,
        "waivers_ignored": ignored,
        "uncovered": uncovered,
    }


def run_suite(ctx: VerifyContext) -> dict[str, Any]:
    """Run the mode-applicable checks (the §5.5 table verbatim — S runs
    V1–V15; P runs V1-sample, V3, V4, V5-sample, V7, V10, V13, P1) and
    return the ``sig.release-verify/1`` result document. Every check row
    is appended to ``results`` — the rows are append-only evidence of
    what ran and what it saw."""
    return assemble_suite(ctx, [run_check(ctx, cid) for cid in suite_checks(ctx.mode)])


def suite_checks(mode: str) -> tuple[str, ...]:
    """The §5.5 check ids a ``mode`` runs, in suite order."""
    return tuple(CHECKS_S if mode == "S" else CHECKS_P)


def run_check(ctx: VerifyContext, cid: str) -> dict[str, Any]:
    """Run ONE check over ``ctx`` and return its row, labelled with the
    origin — a raised check is a ``fail`` row, never silent. The unit
    :func:`run_suite` loops and the per-check subprocess child
    (``ops.release_verify_child``, ADR-258) runs alone."""
    try:
        row = _CHECK_FNS[cid](ctx)
    except VerifyError as exc:
        row = _row(cid, ctx.mode, "fail", f"check could not complete: {exc}")
    except Exception as exc:  # noqa: BLE001 - a crashed check is a fail, never silent
        row = _row(cid, ctx.mode, "fail", f"check raised {type(exc).__name__}: {exc}")
    row["origin"] = ctx.origin
    row["origin_kind"] = ctx.origin_kind
    return row


def assemble_suite(ctx: VerifyContext, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The ``sig.release-verify/1`` suite document over ``rows`` (one per
    :func:`suite_checks` id, in order) — the waiver gate, the counts and
    the verdict, identical whether the rows ran in-process or each in its
    own subprocess."""
    checks = suite_checks(ctx.mode)
    gate = apply_waivers(rows, release_class=ctx.release_class, waivers=ctx.waivers)
    counts = {"pass": 0, "fail": 0, "skip": 0}
    for r in rows:
        counts[r["status"]] += 1
    return {
        "schema": RESULT_SCHEMA,
        "mode": ctx.mode,
        "publication_id": ctx.pub,
        "origin": ctx.origin,
        "origin_kind": ctx.origin_kind,
        "release_class": ctx.release_class,
        "checks": list(checks),
        "results": rows,
        "counts": counts,
        **gate,
    }


def write_results(suite: dict[str, Any], out_dir: Path | str) -> list[Path]:
    """Persist every check's JSON row + the suite document — the durable
    per-run evidence the readout names."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", suite.get("origin") or "origin")[:60]
    for row in suite["results"]:
        path = out / f"{suite['mode']}-{row['check']}-{slug}.json"
        path.write_text(json.dumps(row, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(path)
    doc = out / f"suite-{suite['mode']}-{slug}.json"
    doc.write_text(json.dumps(suite, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    written.append(doc)
    return written


__all__ = [
    "AXE_SERIOUS",
    "AXE_WCAG_TAGS",
    "AxeRunFailed",
    "CHECKS_P",
    "CHECKS_S",
    "CERTIFIED_CLAIMS",
    "FetchResult",
    "Fetcher",
    "HttpFetcher",
    "LIVE_API_LINE",
    "LocalOriginServer",
    "NEVER_WAIVABLE",
    "P1_MAX_AGE_DAYS",
    "P_SAMPLE",
    "P_V10_SAMPLE",
    "RESULT_SCHEMA",
    "SAMPLE_RATE",
    "SMALL_ARTIFACT_BYTES",
    "TreeFetcher",
    "VerifyContext",
    "VerifyError",
    "apply_waivers",
    "assemble_suite",
    "axe_timeout_s",
    "check_p1",
    "check_v1",
    "check_v10",
    "check_v11",
    "check_v12",
    "check_v13",
    "check_v14",
    "check_v15",
    "check_v2",
    "check_v3",
    "check_v4",
    "check_v5",
    "check_v6",
    "check_v7",
    "check_v8",
    "check_v9",
    "playwright_axe",
    "run_check",
    "run_suite",
    "suite_checks",
    "write_results",
]
