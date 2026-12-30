# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""Deterministic, zero-JS HTML emitters for the released record routes
(P32.13 / ADR-132, SIG-FIND-002; P34.34a archive chrome + link repair).

Every page is a **complete** static document: no ``<script>``, no external
asset — it renders byte-identical offline from ``file://`` or any static
host. All dynamic strings are HTML-escaped. No wall-clock timestamps are
emitted (the activation record, outside the hashed bytes, is where real
UTC instants live — see ADR-132).

P34.34a (G2 step-4, ACT-16): every exports-rendered page carries the same
three chrome elements the Astro ``BaseLayout`` gives the live surface —
site navigation, a dispute/correction link (SIG-UI-033), and the licence
of the data the page shows (SIG-LIC-011). Same-origin links are emitted
site-root-absolute (``/r/<pub>/…``) wherever the target lives outside the
page's own directory, so no relative-depth arithmetic can drift: the
``validate_release`` link crawl re-verifies every emitted link regardless
of form.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from html import escape
from typing import Any
from urllib.parse import quote, urlencode

from policy.labels import KIND_WORDS, hash4, kind_for

from .provenance_panel import panel_from_statement, panel_html
from .published_record import EvidenceRef, PublishedRecord
from .record_basis import record_basis


def _e(v: Any) -> str:
    return escape("" if v is None else str(v), quote=True)


def _typed_fallback_label(entity_type: Any, entity_id: Any) -> str:
    """P35.29 (L-2/D-K2-5): the typed fallback — kind words + short hash.

    Retires the old ``Unnamed <type>`` string: a label is never "unnamed",
    it is a typed word plus the entity's hash4 — never an identifier.
    """
    kind = kind_for(str(entity_type) if entity_type else None, None)
    word = KIND_WORDS.get(kind, "Record")
    eid = str(entity_id or "")
    return f"{word} #{hash4(eid)}" if eid else word


# --------------------------------------------------------------------------- #
# Archive chrome (P34.34a)                                                      #
# --------------------------------------------------------------------------- #

#: The site-shell navigation every archive page carries (SIG-UI-049): the
#: public Astro routes the release namespace links OUT to. Mirrored against
#: ``web/src/pages`` + ``ops/public_routes.toml`` at test time — a route
#: dropped from the public surface drops from this nav rather than 404ing.
SITE_NAV: tuple[tuple[str, str], ...] = (
    ("Map", "/map/"),
    ("Explore", "/explore/"),  # P37.26 (GX-09a): the T2 graph explorer — /network/ 301s here
    ("Search", "/search/"),
    ("Dossiers", "/dossier/"),
    ("Watch", "/watch/"),
    ("Evidence", "/evidence/"),
    ("Methodology", "/methodology/"),
    ("Sources", "/sources/"),
    ("Corrections", "/corrections/"),
    ("Status", "/status/"),
    ("Releases", "/releases/"),
)

#: The public dispute/correction intake route (SIG-UI-033, §45.1) — the same
#: path ``web/src/lib/corrections.ts``'s ``DISPUTE_PATH`` pins.
DISPUTE_HREF = "/dispute/"

#: The correction receiver's form route (ADR-135) — only ever href'd when a
#: release is built with :data:`INTAKE_DEEPLINK_ENV` set (P34.37, C4 NEW-19).
#: The receiver stays dark in Round 11 (B-8/WV-05), so by default the
#: record-level "report this" link resolves to :data:`DISPUTE_HREF` carrying
#: the record context — the receiver route stays unlinked while it is not
#: operating, and the context params are the intake form's own names so the
#: future operator wiring forwards them verbatim.
INTAKE_FORM_PATH = "/intake/new"
INTAKE_DEEPLINK_ENV = "SIG_INTAKE_DEEPLINK"


def _report_this_record_href(record: PublishedRecord, env: Mapping[str, str] | None = None) -> str:
    """The record-level "report this" deep link (P34.37 / C4 NEW-19): the
    release id, record key and claim anchors prefill the intake form — the
    reporter never hand-types ``p-<64 hex>`` or a ``comp:type:id`` key.

    While the receiver is not operating (``SIG_INTAKE_DEEPLINK`` unset — the
    default and the Round-11 posture) the link lands on ``/dispute/`` with
    the same context, so every emitted href resolves today and nothing ever
    links a dead ``/intake/*`` route from a static page.
    """
    source = os.environ if env is None else env
    params = {
        "publication_id": record.publication_id or "",
        "record_key": record.record_key,
        "claim_ids": ",".join(a.claim_id for a in record.claim_anchors[:10]),
    }
    query = urlencode({k: v for k, v in params.items() if v})
    base = INTAKE_FORM_PATH if source.get(INTAKE_DEEPLINK_ENV) == "1" else DISPUTE_HREF
    return f"{base}?{query}" if query else base


#: Every same-origin route an archive page may link to that lives OUTSIDE the
#: release tree — either a public site-shell route (served by the Astro
#: surface) or a pipeline-overlay route emitted at activation
#: (``_emit_overlay`` owns ``/releases/index.html`` + ``releases/catalog.json``
#: + ``compat_index.json``; ``_entity_overlay`` owns ``/entity/<t>/<id>/``).
#: The ``validate_release`` link crawl treats exactly these as resolved —
#: never a wildcard. Route strings are normalised: no leading slash, no
#: trailing slash (``""`` is the homepage).
EXTERNAL_LINK_ROUTES: frozenset[str] = frozenset(
    {
        "",  # the site homepage
        "releases",  # the pipeline-owned archive index
        "releases/index.html",
        "releases/catalog.json",
        "compat_index.json",
        # The site-root release identity object (P35.13 / SIG-REL-009):
        # emitted at the release-tree root, linked by every stamped page's
        # <link rel="describedby">.
        "release.json",
        # P35.39 (SIG-TRANSP-016 / J3 §6.6): the DCAT-3 series catalog the
        # archive pages link with <link rel="alternate" type="application/ld+json">
        # — an activation overlay object emitted beside releases/catalog.json.
        "releases/catalog.jsonld",
        # P36.50: the latest-view downloads center + API docs the
        # /releases/<pub>/data/ page links to (Astro site-shell routes).
        "data",
        "data/api",
        "data/dictionary",
        # The unplaced dossier's next step (``correction.research_queue``,
        # ``spine_export``): a site page, like the ones above.
        "research-queue",
    }
    | {href.strip("/") for _, href in SITE_NAV}
    | {DISPUTE_HREF.strip("/")}
    # The receiver form route — only emitted when a build sets
    # SIG_INTAKE_DEEPLINK=1, at which point the receiver is routed and the
    # crawl may treat it as resolved like any other out-of-tree surface.
    | {INTAKE_FORM_PATH.strip("/")}
)

#: Route prefixes the activation overlay emits that archive pages may link to
#: (the ``/entity/<type>/<id>/`` convenience stubs — mutable pointers, never
#: citations). Checked after :data:`EXTERNAL_LINK_ROUTES`.
EXTERNAL_LINK_PREFIXES: tuple[str, ...] = ("entity/",)

#: Routes the activation overlay emits that archive pages may link to but
#: cannot enumerate verbatim — the publication id only exists once the cut
#: lands. P35.39 (SIG-TRANSP-016 / J3 §6.6): every stamped page carries a
#: second ``<link rel="describedby">`` at
#: ``releases/<pub>/datapackage.json`` — the publication-bound Frictionless
#: descriptor ``_emit_activation_metadata`` writes at activation, the same
#: overlay class as ``releases/catalog.jsonld`` above. D-P37.65a-11: the
#: pub-parametric ``releases/<pub>/catalog.jsonld`` joins it — the JSON-LD
#: catalog the overlay stamps per publication (the verbatim
#: ``releases/catalog.jsonld`` route covers only the unscoped index).
#: ``fullmatch``-checked, never a wildcard under ``releases/``.
EXTERNAL_LINK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"releases/p-[0-9a-f]{64}/datapackage\.json"),
    re.compile(r"releases/p-[0-9a-f]{64}/catalog\.jsonld"),
)


def _site_nav() -> str:
    links = ' <span aria-hidden="true">·</span> '.join(
        f'<a href="{_e(href)}">{_e(label)}</a>' for label, href in SITE_NAV
    )
    return (
        '<nav class="site-nav" aria-label="Site">'
        f'<a href="/"><strong>SIG</strong></a> <span aria-hidden="true">·</span> {links}'
        "</nav>"
    )


_STYLE = """\
body{font-family:system-ui,sans-serif;max-width:56rem;margin:0 auto;padding:1rem;color:#1a1a1a}
header{border-bottom:2px solid #444;padding-bottom:.5rem;margin-bottom:1rem}
h1{font-size:1.4rem;margin:.2rem 0}h2{font-size:1.05rem;margin-top:1.2rem}
table{border-collapse:collapse;width:100%;margin:.4rem 0}
td,th{border:1px solid #bbb;padding:.25rem .45rem;text-align:left;font-size:.9rem;
vertical-align:top}
.mut{color:#555;font-size:.85rem}
.warn{background:#f7f2e0;border:1px solid #c9a227;padding:.5rem;margin:.5rem 0}
.tomb{background:#fdeeee;border:1px solid #a33;padding:.6rem;margin:.6rem 0}
code{word-break:break-all}
footer{border-top:1px solid #bbb;margin-top:1.5rem;padding-top:.5rem;font-size:.8rem;color:#444}
.site-nav{font-size:.85rem;margin-bottom:.6rem}.site-nav a{margin-right:.2rem}
.dispute{margin-top:.9rem}
.licence{font-size:.85rem}
.stamp{margin:.35rem 0}
nav a{margin-right:.8rem}.k{color:#555;display:inline-block;min-width:9rem}
"""


def _stamp_instant(value: Any) -> str:
    """Render an ISO instant for the stamp — ``2026-10-15 06:02 UTC`` (G3 §6.1
    style); seconds stay when they are non-zero. A value that does not parse
    renders verbatim — the stamp never invents a date."""
    from .release_identity import parse_instant

    instant = parse_instant(value)
    if instant is None:
        return str(value or "")
    fmt = "%Y-%m-%d %H:%M:%S UTC" if instant.second else "%Y-%m-%d %H:%M UTC"
    return instant.strftime(fmt)


def release_stamp_view(
    site_release: Mapping[str, Any] | None,
    *,
    describedby: str,
    variant: str = "latest",
) -> dict[str, str] | None:
    """Project a ``sig.site-release/1`` document into the layout's stamp view.

    The stamp's data source is the site-release object (a descriptor
    rendering — SIG-MEM-011): label, publication id, the two instants and the
    code commit all come straight from it. ``variant`` picks the §6.1 wording:
    ``"latest"`` for a mutable page that names the current release (it must
    cite the fixed copy — the immutable ``/r/<pub>/`` namespace), ``"fixed"``
    for a page already inside a pinned namespace (``/r/<pub>/``,
    ``/releases/<pub>/``, or a future ``/s/<pub>/``) — it IS the citation.
    ``describedby`` is the release's own ``release.json`` href
    (``/release.json`` on latest-view pages, ``/releases/<pub>/release.json``
    inside the namespaces) — the ``<link rel="describedby">`` and the stamp's
    release-record link share it. ``None`` in → ``None`` out: an
    unstamped (v1) release stays honestly unstamped.
    """
    if not isinstance(site_release, Mapping):
        return None
    label = site_release.get("label")
    pub = site_release.get("publication_id")
    if not isinstance(label, str) or not isinstance(pub, str) or not pub:
        return None
    code = site_release.get("code") or {}
    commit = str(code.get("commit") or "")
    return {
        "label": label,
        "publication_id": pub,
        "pub_short": f"{pub[:10]}…",
        "as_of": _stamp_instant(site_release.get("as_of_world")),
        "built": _stamp_instant(site_release.get("built_at")),
        "commit8": commit[:8],
        "commit_href": str(code.get("url") or ""),
        "describedby": describedby,
        "variant": variant,
    }


def _stamp_html(stamp: Mapping[str, str]) -> str:
    """The §6.1 provenance line — label, data as-of, build instant, the linked
    commit, the publication id, and the release-record link — plus the
    latest-view/fixed-copy wording. Everything escaped except the two hrefs
    (both built from validated descriptor fields upstream)."""
    variant = stamp.get("variant")
    if variant == "fixed":
        basis = (
            "This is the fixed copy of this release — cite this URL. "
            'The public API also serves newer, unreleased records, labelled "live".'
        )
    else:
        basis = (
            f"This is the latest view. Cite the fixed copy: "
            f'<a href="/r/{_e(stamp["publication_id"])}/"><code>'
            f"/r/{_e(stamp['publication_id'])}/</code></a>. The public API also "
            'serves newer, unreleased records, labelled "live".'
        )
    return (
        '<p class="stamp">Release '
        f"{_e(stamp['label'])} · data as of {_e(stamp['as_of'])} · "
        f"built {_e(stamp['built'])} from code "
        f'<a href="{_e(stamp["commit_href"])}"><code>{_e(stamp["commit8"])}</code></a> · '
        f"<code>{_e(stamp['pub_short'])}</code> · "
        f'<a href="{_e(stamp["describedby"])}"><code>release.json</code></a></p>'
        f'<p class="stamp mut">{basis}</p>'
    )


def _layout(
    *,
    title: str,
    body: str,
    publication_id: str | None,
    footer_note: str = "",
    licence: str | None = None,
    report_href: str | None = None,
    description: str | None = None,
    stamp: Mapping[str, Any] | None = None,
    alternate_ld: str | None = None,
) -> bytes:
    """The shared archive page skeleton (P34.34a): site nav, the title +
    immutable-release stamp, then a footer carrying the dispute/correction
    link (SIG-UI-033) and — when the page shows compartment data — the
    licence that governs it (SIG-LIC-011). ``licence`` is an SPDX id or an
    explicit human-readable basis (e.g. "per compartment"); ``None`` is the
    honest state for pages that show no data (tombstones, error pages).
    ``report_href`` is the record-level deep link (P34.37): emitted only on
    record pages, where the record context is known. ``description`` is the
    page's ``<meta name="description">`` (P34.41 — the namespace landing's
    one-line answer to "what is this URL").

    ``stamp`` is a :func:`release_stamp_view` view (P35.13 / SIG-REL-009):
    when supplied the page carries ``<meta name="sig-release">``, a
    ``<link rel="describedby" type="application/json">`` pointing at the
    release's own ``release.json``, and the §6.1 footer line. ``None``
    leaves the page unstamped — the honest state for a v1 release that has
    no label to print."""
    pub = (
        f'<p class="mut">Immutable release <code>{_e(publication_id)}</code> — '
        "these bytes are version-pinned; cite this URL, not a &ldquo;latest&rdquo; alias.</p>"
        if publication_id
        else ""
    )
    licence_line = (
        f'<p class="licence">Licence of the data on this page: <strong>{_e(licence)}</strong></p>'
        if licence
        else ""
    )
    report_link = f' <a href="{_e(report_href)}">Report this record</a>.' if report_href else ""
    desc = f'<meta name="description" content="{_e(description)}">' if description else ""
    # P35.13 / SIG-REL-009 (G3 §6.1): the machine + human provenance pair —
    # <meta name="sig-release"> and the describedby link live in <head>, the
    # full stamp line in the footer. Both absent on an unstamped release.
    stamp_head = ""
    stamp_foot = ""
    if stamp is not None:
        stamp_head = (
            f'<meta name="sig-release" content="{_e(stamp["label"])} '
            f'{_e(stamp["publication_id"])}">'
            f'<link rel="describedby" type="application/json" '
            f'href="{_e(stamp["describedby"])}">'
        )
        stamp_foot = _stamp_html(stamp)
    # P35.39 (SIG-TRANSP-016 / J3 §6.6, D-J3-7): the dataset catalog is LINKED,
    # never inlined — the DCAT JSON-LD document lives in its own file.
    alt_head = (
        f'<link rel="alternate" type="application/ld+json" href="{_e(alternate_ld)}">'
        if alternate_ld
        else ""
    )
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{_e(title)} — SIG released record</title>"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"{desc}"
        f"{stamp_head}"
        f"{alt_head}"
        f"<style>{_STYLE}</style></head><body>"
        f"<header>{_site_nav()}<h1>{_e(title)}</h1>{pub}</header>"
        f"<main>{body}</main>"
        f'<footer>{stamp_foot}{licence_line}<p class="dispute">Something wrong, or a privacy '
        f'or safety concern? <a href="{_e(DISPUTE_HREF)}">Dispute or correct this '
        f"record</a> — reports arrive by e-mail.{report_link}</p>"
        f"<p>Surveillance Infrastructure Graph (SIG) — evidence-first public record. "
        f"{escape(footer_note)}</p></footer></body></html>"
    )
    return html.encode("utf-8")


# --------------------------------------------------------------------------- #
# Record page                                                                  #
# --------------------------------------------------------------------------- #


def record_page(
    record: PublishedRecord,
    *,
    latest_stub: str,
    evidence_compartment: Mapping[str, str] | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """The complete released record page — ``<uuid>/index.html``.

    ``evidence_compartment`` maps an evidence ``artifact_id`` to the
    compartment its anchor page was emitted under (the artifact's own
    licence slice — P34.34a fix-forward): a record in ``osm_physical`` may
    cite an artifact published under ``web``/``sig_graph``, so the link must
    name that compartment, not the record's. When the map is supplied, an
    artifact absent from it renders the honest "not published" cell instead
    of a dead link. ``None`` keeps the record's own compartment (direct
    renderer callers outside the release build).

    ``stamp`` is the §6.1 provenance view (P35.13 / SIG-REL-009) — the
    release build supplies it for every page inside a v2 namespace; a
    ``None`` (v1) release's pages stay honestly unstamped."""
    pub = record.publication_id or ""
    comp = record.compartment
    loc = record.location
    if loc.get("kind") == "point":
        loc_html = (
            f'<p><span class="k">Point</span> {_e(loc.get("lat"))}, '
            f'{_e(loc.get("lon"))} <span class="mut">(published precision: '
            f"{_e(loc.get('precision'))})</span></p>"
        )
    elif loc.get("kind") == "unresolved_point":
        loc_html = (
            '<p><span class="k">Point</span> unresolved — the released '
            f"record could not publish a resolved point ({_e(loc.get('precision'))}).</p>"
        )
    else:
        loc_html = (
            '<p><span class="k">Point</span> <strong>not reported</strong> — '
            "this record does not publish a location.</p>"
        )

    # P34.34a (SIG-UI-024): an access-edge claim anchor renders its §12.2 type
    # (configured_access / observed_use / declared_policy — or an honest
    # "unclassified"), never an untyped sharing_access label.
    show_access = any(a.access_kind for a in record.claim_anchors)
    claim_rows = "".join(
        "<tr>"
        # P35.36: the #claim-<id> anchor moved onto the per-claim
        # ProvenancePanel below — the data contract the anchor names. The
        # claim table links it (fragment-only href, never crawled).
        f'<td><a href="#claim-{_e(a.claim_id)}"><code>{_e(a.claim_id)}</code></a></td>'
        "<td>"
        + (
            _e(a.predicate_id)
            if a.predicate_id
            else "<em>detail not published in this release</em>"
        )
        + "</td>"
        + (f"<td>{_e(a.access_kind) if a.access_kind else '—'}</td>" if show_access else "")
        + f"<td>{_e(a.observed_at) if a.observed_at else '—'}</td>"
        f"<td>{_e(a.source_id) if a.source_id else '—'}</td>"
        "</tr>"
        for a in record.claim_anchors
    ) or (
        f'<tr><td colspan="{5 if show_access else 4}"><em>No observation claims are '
        "attached to this record.</em></td></tr>"
    )

    def _ev_cell(e: EvidenceRef) -> str:
        if not e.artifact_id:
            return "<td><em>artifact not published in this release</em></td>"
        ev_comp = (
            evidence_compartment.get(e.artifact_id) if evidence_compartment is not None else comp
        )
        if ev_comp is None:
            return "<td><em>artifact not published in this release</em></td>"
        # P34.34a: site-root-absolute — relative-depth links from the
        # entity/<type>/<id>/ route resolved one level too shallow (C4
        # NEW-1); and the evidence anchor lives under ITS compartment, not
        # the citing record's (the composed-PG release caught a cross-
        # compartment dead link the fixture suites never produced). The
        # validate_release crawl re-checks every link.
        return (
            f'<td><a href="/r/{_e(pub)}/c/{_e(ev_comp)}/evidence/{_e(e.artifact_id)}/">'
            + f"<code>{_e(e.artifact_id)}</code></a></td>"
        )

    ev_rows = "".join(
        "<tr>"
        f"<td><code>{_e(e.claim_id)}</code></td>"
        f"<td><code>{_e(e.capture_id) if e.capture_id else '<em>unlocated</em>'}</code></td>"
        + _ev_cell(e)
        + f"<td>{_e(e.role) if e.role else '—'}</td>"
        f"<td>{_e(e.access)}</td></tr>"
        for e in record.evidence_refs
    ) or (
        '<tr><td colspan="5"><em>No evidence captures are published with this '
        "record — the claim anchors above are the spine-level citations; capture "
        "locators are explicit <code>unlocated</code> state, not an omission.</em></td></tr>"
    )

    src_rows = "".join(
        f"<tr><td>{_e(s.get('source_id'))}</td><td>{_e(s.get('attribution'))}</td>"
        f"<td>{_e(s.get('terms_url')) if s.get('terms_url') else '—'}</td></tr>"
        for s in record.source_refs
    )

    # P35.36 (R11-K13-TX-08a / J3 §5.1–5.2, K13 §7 W1 / UXR-33,
    # SIG-TRANSP-011): one shared ProvenancePanel per claim anchor, rendered
    # from the record's embedded ``sig.statement/1`` rows — the same contract
    # the release's statements file and the web surfaces carry. The anchor
    # lives on the panel; a claim with no published statement renders the
    # named-absence panel, never a fabricated binding.
    stmt_by_claim = {
        str(s.get("claim_id")): s
        for s in record.claim_statements
        if isinstance(s, dict) and s.get("claim_id")
    }

    # P37.39 (R11-K13-QB-01, L3 §5.2, SIG-CONF-011): the record's dedup
    # publication block lands inside each claim's provenance panel as the
    # per-record quality basis — the same ``sig.record-basis/1`` block the
    # web surfaces render. The location-check rides the record's own
    # placement verdict; the evidence line fills per claim from its
    # statement's binding. A pre-P35.47 ``dedup: None`` stays absent,
    # never fabricated.
    def _panel_basis(stmt: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if record.dedup is None:
            return None
        binding = str((stmt or {}).get("binding_status") or "")
        copy_kept = (
            True
            if binding in ("actual_capture", "replayed")
            else False
            if binding in ("document_only", "legacy_synthetic")
            else None
        )
        return record_basis(
            record.dedup,
            placement_check=record.jurisdiction.get("check"),
            jurisdiction_name=record.jurisdiction.get("id"),
            technology=record.technology.get("id"),
            technology_status=record.technology.get("basis"),
            evidence_source_name=(stmt or {}).get("source_name") or (stmt or {}).get("source_id"),
            evidence_fetched=((stmt or {}).get("capture") or {}).get("retrieved_at"),
            evidence_copy_kept=copy_kept,
        )

    panels_html = "".join(
        panel_html(
            panel_from_statement(
                stmt_by_claim.get(a.claim_id),
                claim_id=a.claim_id,
                source_href="/sources/",
                dispute_href=_report_this_record_href(record),
                json_href=record.json_href,
                basis=_panel_basis(stmt_by_claim.get(a.claim_id)),
            )
        )
        for a in record.claim_anchors
    )
    stmt_link = (
        f" The compartment's statements file: "
        f'<a href="/r/{_e(pub)}/c/{_e(comp)}/statements.jsonl">'
        f"<code>statements.jsonl</code></a> (<code>sig.statement/1</code>)."
        if stmt_by_claim
        else ""
    )

    cov = record.coverage
    label_txt = record.label.get("text") or _typed_fallback_label(
        record.entity_type, record.entity_id
    )
    title = f"{label_txt} · {record.entity_type}"
    cite_url = record.href or ""
    access_th = "<th>Access edge</th>" if show_access else ""
    body = f"""
<p><span class="k">Record key</span> <code>{_e(record.record_key)}</code></p>
<p><span class="k">Compartment</span> {_e(record.compartment)} ·
   <span class="k">Licence</span> {_e(record.license)}</p>
<h2>What this record describes</h2>
<p><span class="k">Entity type</span> {_e(record.entity_type)} ·
   <span class="k">Entity id</span> <code>{_e(record.entity_id)}</code></p>
<p><span class="k">Jurisdiction</span> {_e(record.jurisdiction.get("id")) or "<em>unreported</em>"}
   <span class="mut">(basis: {_e(record.jurisdiction.get("basis"))})</span></p>
<p><span class="k">Technology</span> {_e(record.technology.get("id")) or "<em>unreported</em>"}
   <span class="mut">(basis: {_e(record.technology.get("basis"))})</span></p>
{loc_html}
<h2>Claim anchors</h2>
<p class="mut">Each anchor is a spine-issued claim id — the claim-level citation.
Anchors without published detail state so explicitly. Each resolves to its
provenance panel below (<code>#claim-&lt;id&gt;</code>).</p>
<table><tr><th>Claim anchor</th><th>Predicate</th>{access_th}<th>Observed</th><th>Source</th></tr>
{claim_rows}</table>
<h2>Claim provenance</h2>
<p class="mut">One provenance panel per claim — J3 §5.1's binding states,
verbatim. A claim SIG cannot evidence shows the named absence, never an
implied document.{stmt_link}</p>
{panels_html}
<h2>Evidence anchors</h2>
<table><tr><th>Claim</th><th>Capture</th><th>Artifact</th><th>Role</th><th>Access</th></tr>
{ev_rows}</table>
<h2>Sources and rights</h2>
<table><tr><th>Source</th><th>Attribution</th><th>Terms</th></tr>{src_rows}</table>
<h2>Coverage</h2>
<p><span class="k">Observation claims</span> {_e(cov.get("observation_claims"))} ·
   <span class="k">Sources</span> {_e(cov.get("source_count"))} ·
   <span class="k">Sensitivity tier</span> {_e(cov.get("sensitivity_tier"))}</p>
<p class="mut">{_e(cov.get("note"))}</p>
<h2>Review</h2>
<p><span class="k">Status</span> {_e(record.review.get("status"))} ·
   <span class="k">Resolution eval</span> {_e(record.review.get("resolution_eval"))}<br>
   <span class="mut">{_e(record.review.get("note"))}</span></p>
<h2>Cite this record</h2>
<p>Canonical released URL: <code>{_e(cite_url)}</code><br>
Machine-readable: <a href="{_e(record.json_href)}"><code>{_e(record.json_href)}</code></a></p>
<p class="mut">Convenience alias (current view — <strong>never cite</strong>):
<a href="{_e(latest_stub)}"><code>{_e(latest_stub)}</code></a></p>
"""
    return _layout(
        title=title,
        body=body,
        publication_id=record.publication_id,
        footer_note=f"Licence {_e(record.license)} — compartment {_e(record.compartment)}.",
        licence=record.license,
        # C4 NEW-19: the record-level "report this" deep link — the record key,
        # release id and claim anchors prefill the intake form; while the
        # receiver is dark the link resolves to /dispute/ (see
        # _report_this_record_href).
        report_href=_report_this_record_href(record),
        stamp=stamp,
    )


def _record_li(item: Mapping[str, Any], *, publication_id: str, compartment: str) -> str:
    label = item.get("label") or _typed_fallback_label(
        item.get("entity_type"), item.get("entity_id")
    )
    # P34.34a: site-root-absolute — the browse/jurisdiction pages sit three
    # levels under the compartment root, where ../../entity/… resolved to the
    # browse/ subtree (C4 NEW-1).
    href = f"/r/{publication_id}/c/{compartment}/entity/{item['entity_type']}/{item['entity_id']}/"
    return (
        f'<li><a href="{_e(href)}">'
        f'{_e(label)}</a> <span class="mut">{_e(item["entity_type"])} · '
        f"{_e(item['jurisdiction']) or '—'}</span></li>"
    )


def browse_page(
    *,
    publication_id: str,
    compartment: str,
    kind: str,
    page: int,
    page_count: int,
    items: Sequence[Mapping[str, Any]],
    total: int,
    licence: str,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """One ``/r/<pub>/c/<comp>/browse/<kind>/<page>/`` index page."""
    lis = "".join(
        _record_li(i, publication_id=publication_id, compartment=compartment) for i in items
    )
    pager = _pager(f"/r/{publication_id}/c/{compartment}/browse/{kind}", page, page_count)
    body = f"""
<p><span class="k">Compartment</span> {_e(compartment)} ·
   <span class="k">Licence</span> {_e(licence)} ·
   <span class="k">Kind</span> {_e(kind)} ·
   <span class="k">Records</span> {_e(total)}</p>
<nav><a href="/r/{_e(publication_id)}/c/{_e(compartment)}/">Compartment overview</a></nav>
<ul>{lis}</ul>
{pager}
"""
    return _layout(
        title=f"{kind} records — {compartment} (page {page}/{page_count})",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


def _pager(prefix: str, page: int, page_count: int) -> str:
    parts = []
    if page > 1:
        parts.append(f'<a href="{prefix}/{page - 1}/">&larr; previous</a>')
    parts.append(f"page {page} of {page_count}")
    if page < page_count:
        parts.append(f'<a href="{prefix}/{page + 1}/">next &rarr;</a>')
    return f'<nav class="mut">{" · ".join(parts)}</nav>'


def jurisdiction_page(
    *,
    publication_id: str,
    compartment: str,
    jurisdiction: str,
    page: int,
    page_count: int,
    items: Sequence[Mapping[str, Any]],
    total: int,
    licence: str,
    jurisdiction_name: str | None = None,
    jkey: str | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    lis = "".join(
        _record_li(i, publication_id=publication_id, compartment=compartment) for i in items
    )
    pager = _pager(
        f"/r/{publication_id}/c/{compartment}/jurisdiction/{jurisdiction}",
        page,
        page_count,
    )
    # P35.45: ``jurisdiction`` is the dossier slug path (``usa/ca``); the
    # display name comes from the registry via the key map — the path stays
    # visible under it so the route's identity is never ambiguous. The
    # ``unplaced`` segment names its honest data-quality meaning.
    name_line = ""
    if jurisdiction_name and jurisdiction_name != jurisdiction:
        name_line = f'<p><span class="k">Name</span> {_e(jurisdiction_name)}</p>'
    jkey_line = (
        f'<p><span class="k">Canonical key</span> <code>{_e(jkey)}</code></p>' if jkey else ""
    )
    unplaced_note = (
        '<p class="warn"><strong>Not yet placed.</strong> Records in this list '
        "could not be placed in a jurisdiction dossier — the evidence did not "
        "support a location claim. This is a data-quality state, not a "
        "guessed home; see the unplaced report for the check breakdown.</p>"
        if jurisdiction == "unplaced"
        else ""
    )
    body = f"""
<p><span class="k">Jurisdiction</span> {_e(jurisdiction)} ·
   <span class="k">Compartment</span> {_e(compartment)} ·
   <span class="k">Licence</span> {_e(licence)} ·
   <span class="k">Records</span> {_e(total)}</p>
{name_line}{jkey_line}{unplaced_note}
<nav><a href="/r/{_e(publication_id)}/c/{_e(compartment)}/">Compartment overview</a></nav>
<ul>{lis}</ul>
{pager}
"""
    return _layout(
        title=f"{jurisdiction_name or jurisdiction} — {compartment} (page {page}/{page_count})",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


#: A folder with this many files in one download group is listed as one row.
FOLDER_ROW_MIN = 25

#: The most places one archive list names. A national release has over 5,600
#: (D-P37.68d-3: a compartment overview was 1.9 MB, the ceiling 150 KiB).
PLACE_LIST_MAX = 400


def _top_places(slugs: Collection[str]) -> list[str]:
    """The places a long list still names: countries, their first-level
    subdivisions, and any place none of whose ancestors is listed."""
    present = set(slugs)

    def _has_parent(slug: str) -> bool:
        parts = slug.split("/")
        return any("/".join(parts[:n]) in present for n in range(1, len(parts)))

    return sorted(s for s in present if s.count("/") <= 1 or not _has_parent(s))


def _jurisdiction_li(prefix: str, slug: str, count: int, names: Mapping[str, str] | None) -> str:
    return (
        f'<li><a href="{prefix}{_e(slug)}/1/">'
        f"{_e((names or {}).get(slug) or slug)}</a>"
        f' <code class="mut">{_e(slug)}</code> — {_e(count)}</li>'
    )


def jurisdiction_list_page(
    *,
    publication_id: str,
    compartment: str,
    licence: str,
    page: int,
    page_count: int,
    jurisdictions: Sequence[tuple[str, int]],
    total: int,
    jurisdiction_names: Mapping[str, str] | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """One ``/r/<pub>/c/<comp>/jurisdictions/<page>/`` page: every place with
    records in the compartment, when the overview is too long to name them."""
    base = f"/r/{publication_id}/c/{compartment}"
    lis = "".join(
        _jurisdiction_li(f"{base}/jurisdiction/", j, n, jurisdiction_names)
        for j, n in jurisdictions
    )
    body = f"""
<p><span class="k">Compartment</span> {_e(compartment)} ·
   <span class="k">Licence</span> {_e(licence)} ·
   <span class="k">Places</span> {_e(total)}</p>
<nav><a href="{_e(base)}/">Compartment overview</a></nav>
<ul>{lis}</ul>
{_pager(f"{base}/jurisdictions", page, page_count)}
"""
    return _layout(
        title=f"Places — {compartment} (page {page}/{page_count})",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


def compartment_page(
    *,
    publication_id: str,
    compartment: str,
    licence: str,
    record_count: int,
    kinds: Mapping[str, int],
    jurisdictions: Mapping[str, int],
    jurisdiction_names: Mapping[str, str] | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """``/r/<pub>/c/<comp>/`` — the compartment overview."""
    kind_lis = "".join(
        f'<li><a href="browse/{_e(k)}/1/">{_e(k)}</a> — {_e(n)}</li>'
        for k, n in sorted(kinds.items())
    )
    # P35.45: the key is the slug path (``usa/ca``); the visible label is the
    # registry display name when the key map supplied one — the path itself
    # stays in a <code> so the identity is never display-only.
    long = len(jurisdictions) > PLACE_LIST_MAX
    listed = sorted(j for j in jurisdictions if not long or j.count("/") <= 1)
    jur_lis = "".join(
        _jurisdiction_li("jurisdiction/", j, jurisdictions[j], jurisdiction_names) for j in listed
    )
    all_places = (
        "<p>Countries and their first-level subdivisions are listed here. "
        f'<a href="jurisdictions/1/">All {len(jurisdictions)} places with records</a>.</p>'
        if long
        else ""
    )
    empty_note = (
        '<p class="warn">This compartment releases <strong>no records</strong> in '
        "this release — the licence slice published nothing at the pinned as-of "
        "dates; the empty index below is the honest state, not a rendering "
        "fault.</p>"
        if record_count == 0
        else ""
    )
    body = f"""
<p><span class="k">Compartment</span> {_e(compartment)} ·
   <span class="k">Licence</span> {_e(licence)} ·
   <span class="k">Released records</span> {_e(record_count)}</p>
{empty_note}
<h2>Browse by record kind</h2><ul>{kind_lis}</ul>
<h2>Browse by jurisdiction</h2>{all_places}<ul>{jur_lis}</ul>
<h2>Machine index</h2>
<p><a href="records.index.jsonl"><code>records.index.jsonl</code></a> — every
record in this compartment, one key per line (the completeness manifest
recomputes this index).</p>
"""
    return _layout(
        title=f"Compartment {compartment}",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


# --------------------------------------------------------------------------- #
# Evidence + dossier pages                                                     #
# --------------------------------------------------------------------------- #


def _upstream_cell(upstream: Mapping[str, Any]) -> str:
    """The S-6 publication form as a table cell (P36.51 / SIG-TRANSP-012):
    full URL where the lane + gate allow, host + path-hash otherwise, the
    named absence when nothing publishable was recorded."""
    status = str(upstream.get("status") or "")
    if status == "full_url" and upstream.get("url"):
        return (
            f'<a href="{_e(upstream["url"])}" rel="nofollow noopener">'
            f"<code>{_e(upstream['url'])}</code></a>"
        )
    if status == "host_only" and upstream.get("host"):
        host = _e(upstream["host"])
        return (
            f'<a href="https://{host}/" rel="nofollow noopener"><code>{host}</code></a>'
            f' <span class="mut">#path_sha256:{_e(upstream.get("path_sha256"))}</span>'
        )
    return f"<em>{_e(status or 'no_upstream_url_recorded')}</em>"


def _view_original_cell(vo: Mapping[str, Any]) -> str:
    """The J3 §5.3 view-original label (+ href where the kind may carry one)."""
    label = _e(vo.get("label") or "not_recorded")
    if vo.get("href"):
        label = f'<a href="{_e(vo["href"])}" rel="nofollow noopener">{label}</a>'
    if vo.get("note"):
        label += f' <span class="mut">({_e(vo["note"])})</span>'
    return label


def evidence_page(
    *,
    publication_id: str,
    compartment: str,
    artifact: Mapping[str, Any],
    licence: str,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """``/r/<pub>/c/<comp>/evidence/<artifact_id>/`` — the released evidence
    anchor page (metadata only — capture bytes never travel, §17.5).

    P36.51 (R11-K13-TX-08b / K8 §4.2, SIG-EVUI-004/007, SIG-TRANSP-012): the
    anchor carries its disclosure lane + the S-6 upstream form, and the
    recorded **capture history** — one row per capture with digest, bytes,
    media type, HTTP status, method, classification (a ``synthetic`` capture
    is labelled a run record) and the J3 §5.3 view-original state per row.
    """
    upstream = artifact.get("upstream") or {}
    up_html = _upstream_cell(upstream)
    captures = [c for c in (artifact.get("captures") or []) if isinstance(c, Mapping)]

    def _cap_row(c: Mapping[str, Any]) -> str:
        classification = _e(c.get("capture_classification") or "unclassified")
        if str(c.get("capture_classification") or "") == "synthetic":
            classification += (
                ' <span class="mut">(run record — SIG did not store this document)</span>'
            )
        tier = str(c.get("storage_tier") or "")
        digest = f"<code>{_e(c.get('content_digest'))}</code>"
        if c.get("digest_blake3"):
            digest += f'<br><code class="mut">b3:{_e(c["digest_blake3"])}</code>'
        tier_note = (
            ' <span class="mut">(metadata only — bytes withheld)</span>' if tier != "public" else ""
        )
        vo = c.get("view_original") or {}
        return (
            "<tr>"
            f"<td><code>{_e(c.get('capture_id'))}</code></td>"
            f"<td>{_e(c.get('retrieved_at') or '—')}</td>"
            f"<td>{digest}</td>"
            f"<td>{_e(c.get('byte_size') if c.get('byte_size') is not None else '—')}</td>"
            f"<td>{_e(c.get('media_type') or '—')}</td>"
            f"<td>{_e(c.get('http_status') if c.get('http_status') is not None else '—')}</td>"
            f"<td>{_e(c.get('capture_method') or '—')}</td>"
            f"<td>{classification}</td>"
            f"<td>{_e(tier or '—')}{tier_note}</td>"
            f"<td>{_view_original_cell(vo)}</td>"
            "</tr>"
        )

    cap_rows = "".join(_cap_row(c) for c in captures) or (
        '<tr><td colspan="10"><em>No captures are published for this artifact in '
        "this release — an explicit empty state, not an omission.</em></td></tr>"
    )
    lane = artifact.get("lane") or "unknown"
    p8 = artifact.get("part_viii_class")
    lane_basis = artifact.get("lane_basis") or "not_recorded"
    body = f"""
<p><span class="k">Artifact</span> <code>{_e(artifact.get("artifact_id"))}</code></p>
<p><span class="k">Title</span> {_e(artifact.get("title"))}</p>
<p><span class="k">Source</span> {_e(artifact.get("source"))} ·
   <span class="k">Type</span> {_e(artifact.get("artifact_type"))} ·
   <span class="k">Directness</span> {_e(artifact.get("directness"))}</p>
<p><span class="k">Capture status</span> {_e(artifact.get("capture_status"))} ·
   <span class="k">Published through</span>
   {_e(artifact.get("published_at_edtf") or artifact.get("currency")) or "—"}</p>
<p><span class="k">Lane</span> {_e(lane)}
   <span class="mut">(basis: {_e(lane_basis)})</span>
   {f'· <span class="k">Part VIII class</span> {_e(p8)}' if p8 else ""}</p>
<p><span class="k">Upstream</span> {up_html}</p>
<p><span class="k">Stable locator</span> <code>{_e(artifact.get("permalink"))}</code></p>
<h2>Capture history</h2>
<p class="mut">One row per recorded capture — the K8 §4.2 block. Bytes never
travel this namespace; a <code>synthetic</code> capture is a run record, not a
stored document.</p>
<table><tr><th>Capture</th><th>Retrieved</th><th>Digest</th><th>Bytes</th>
<th>Media type</th><th>HTTP</th><th>Method</th><th>Classification</th>
<th>Tier</th><th>View original</th></tr>
{cap_rows}</table>
<p class="mut">Capture bytes are not served from this namespace (§17.5 —
sealed captures stay metadata-only). The locator identifies the pinned
evidence object in the custody store.</p>
"""
    return _layout(
        title=f"Evidence artifact {artifact.get('artifact_id')}",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


def dossier_slug(dossier: Mapping[str, Any]) -> str:
    """The route slug one released dossier occupies — the canonical
    ``slug_path`` on a P35.45 keyed dossier (``usa/ca/verdin-county-06037``),
    the flat ``slug`` on a pre-P35.45 dossier, else the jurisdiction label,
    else ``unknown``. Shared by the page emitter and the release landing so
    a link can never drift from its route."""
    return str(
        dossier.get("slug_path") or dossier.get("slug") or dossier.get("jurisdiction") or "unknown"
    )


def dossier_page(
    *,
    publication_id: str,
    dossier: Mapping[str, Any],
    licence: str,
    stamp: Mapping[str, Any] | None = None,
    minted_slugs: frozenset[str] | None = None,
) -> bytes:
    """``/r/<pub>/dossier/<slug-path>/`` — the released dossier overview.

    Ancestor and child links resolve inside the release tree
    (``/r/<pub>/dossier/<slug>/``) and only to dossiers this release mints
    (``minted_slugs``); any other ancestor or child is named, unlinked — a
    registry child with no published records has no page (D-P37.68d-3).

    P35.45 keyed dossiers render their canonical identity (jkey, level,
    name, ancestor chain), the roll-up counts (placed / leaf-only /
    appearing), the child-dossier list, the declared-vs-located
    disagreements, and the published sections verbatim. A pre-P35.45 flat
    dossier keeps the old sections+gaps rendering. Both state the
    **provisional** posture plainly (P34.34a / ADR-152).
    """
    keyed = dossier.get("jurisdiction_key") is not None
    jurisdiction = str(
        dossier.get("display_name")
        or dossier.get("name")
        or dossier.get("jurisdiction")
        or "unknown"
    )
    rows: list[str] = []
    if keyed:
        jkey = str(dossier.get("jurisdiction_key"))
        level = str(dossier.get("level") or "")
        slug_path = str(dossier.get("slug_path") or "")
        chain = dossier.get("chain") or []

        def _dossier_ref(c: Mapping[str, Any], *, relative: bool = False) -> str:
            label = _e(c.get("name") or c.get("jkey"))
            target = str(c.get("slug_path") or "")
            if target and (minted_slugs is None or target in minted_slugs):
                href = f"/r/{_e(publication_id)}/dossier/{_e(quote(target, safe='/'))}/"
                if relative and target.startswith(f"{slug_path}/"):
                    href = f"{_e(quote(target[len(slug_path) + 1 :], safe='/'))}/"
                return f'<a href="{href}">{label}</a>'
            return label

        if chain:
            crumb = (
                " › ".join(_dossier_ref(c) for c in chain[:-1])
                + " › "
                + _e(str(chain[-1].get("name") or chain[-1].get("jkey")))
            )
            rows.append(f'<p class="mut">Chain: {crumb}</p>')
        rollup = dossier.get("rollup") or {}
        rows.append(
            "<table><tr><th>Measure</th><th>Count</th></tr>"
            f"<tr><td>Records under this dossier</td>"
            f"<td>{_e(rollup.get('records'))}</td></tr>"
            f"<tr><td>Placed only here (leaf)</td>"
            f"<td>{_e(rollup.get('records_placed_only_here'))}</td></tr>"
            f"<tr><td>Appearing (placed + declared-only)</td>"
            f"<td>{_e(rollup.get('records_appearing'))}</td></tr>"
            "</table>"
        )
        children = dossier.get("children") or []
        if children:
            # A long list names the children with records; Texas alone has over
            # 1,600 census places without any.
            named = (
                [c for c in children if c.get("records") != 0]
                if len(children) > PLACE_LIST_MAX
                else children
            )
            child_lis = "".join(
                f"<li>{_dossier_ref(c, relative=len(named) > PLACE_LIST_MAX)}"
                f' <code class="mut">{_e(c.get("jkey"))}</code>'
                f" — {_e(c.get('records'))} records</li>"
                for c in named
            )
            unrecorded = len(children) - len(named)
            note = (
                f"<p>{unrecorded} more child jurisdictions have no records in this release.</p>"
                if unrecorded
                else ""
            )
            rows.append(f"<h2>Child jurisdictions</h2><ul>{child_lis}</ul>{note}")
        disag = dossier.get("disagreements") or {}
        d_here = disag.get("declared_here_located_elsewhere")
        l_here = disag.get("located_here_declared_elsewhere")
        if d_here or l_here:
            rows.append(
                "<h2>Declared vs located disagreements</h2>"
                f"<p>{_e(d_here or 0)} record(s) declared here but located "
                f"elsewhere · {_e(l_here or 0)} located here but declared "
                "elsewhere. These are visible contradictions, never silently "
                "resolved.</p>"
            )
        rows.append(
            f'<p class="mut"><span class="k">Canonical key</span> '
            f'<code>{_e(jkey)}</code> · <span class="k">Level</span> {_e(level)} · '
            f'<span class="k">Slug path</span> <code>{_e(slug_path)}</code></p>'
        )
    for section in dossier.get("sections") or []:
        sid = _e(section.get("section_id"))
        rows.append(f"<h2>{sid}</h2>")
        srows = section.get("rows")
        if not srows:
            rows.append(
                '<p class="mut"><em>No published rows in this section for this '
                "release — an explicit absence, not an empty page.</em></p>"
            )
            continue
        rows.append("<table><tr><th>Field</th><th>Value</th><th>Note</th></tr>")
        for r in srows:
            rows.append(
                f"<tr><td>{_e(r.get('label'))}</td><td>{_e(r.get('value'))}</td>"
                f"<td>{_e(r.get('note')) if r.get('note') else '—'}</td></tr>"
            )
        rows.append("</table>")
    gaps = dossier.get("gaps") or []
    gap_lis = "".join(
        f'<li>{_e(g.get("label"))} <span class="mut">({_e(g.get("kind"))})</span></li>'
        for g in gaps
    )
    if gap_lis:
        rows.append(f"<h2>Recorded gaps</h2><ul>{gap_lis}</ul>")
    asof = dossier.get("asOf") or {}
    body = f"""
<p><span class="k">Jurisdiction</span> {_e(jurisdiction)} ·
   <span class="k">As-of world</span> {_e(asof.get("as_of_world"))} ·
   <span class="k">As-of belief</span> {_e(asof.get("as_of_belief"))} ·
   <span class="k">Ruleset</span> {_e(dossier.get("rulesetVersion"))}</p>
<p class="warn"><strong>Posture: provisional.</strong> This dossier is a computed
inventory overview of the released record projection at the as-of dates above —
no human check performed (ADR-152), not an adjudicated finding.
Recorded gaps below are first-class absences, never omissions.</p>
{"".join(rows)}
"""
    return _layout(
        title=f"Dossier {jurisdiction}",
        body=body,
        publication_id=publication_id,
        licence=licence,
        stamp=stamp,
    )


def unplaced_page(
    report: Mapping[str, Any],
    *,
    publication_id: str,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """``/r/<pub>/dossier/unplaced/`` — the unplaced report: an honest
    data-quality page rendering the ``sig.unplaced-report/1`` artifact the
    export emitted — the §5.5 header verbatim, the by-reason table with
    shares and "what would fix it", and the per-source split.

    Never a guessed home — the report exists so the absence of a dossier
    placement is a first-class, auditable fact (K4 §5.4/§5.5)."""
    total = int(report.get("records") or 0)
    reason_rows = report.get("reason_rows") or []
    if not reason_rows:
        # A v1-shaped artifact (by_reason map only) renders the same table
        # without the share/fix columns' data — the row is still named.
        reason_rows = [
            {
                "reason": k,
                "records": n,
                "share_percent": None,
                "sources": [],
                "definition": "",
                "fix": "",
            }
            for k, n in sorted((report.get("by_reason") or {}).items())
        ]

    def _share(r: Mapping[str, Any]) -> str:
        v = r.get("share_percent")
        return f"{v}%" if v is not None else "—"

    reason_html = "".join(
        "<tr>"
        f"<td><code>{_e(r.get('reason'))}</code></td>"
        f"<td>{_e(r.get('records'))}</td>"
        f"<td>{_e(_share(r))}</td>"
        f"<td>{_e(r.get('definition') or '')}</td>"
        f"<td>{_e(r.get('fix') or '')}</td>"
        "</tr>"
        for r in reason_rows
    )
    reason_block = (
        "<h2>By reason</h2>"
        "<table><tr><th>Reason</th><th>Records</th><th>Share</th>"
        "<th>What it means</th><th>What would fix it</th></tr>"
        f"{reason_html}</table>"
        if reason_rows
        else "<p><em>No unplaced records in this release.</em></p>"
    )
    src_rows = "".join(
        f"<tr><td>{_e(s.get('source_id'))}</td><td>{_e(s.get('records'))}</td>"
        f"<td>{_e(', '.join(r.get('reason') for r in (s.get('top_reasons') or [])))}</td></tr>"
        for s in (report.get("by_source") or [])
    )
    src_block = (
        "<h2>By source</h2>"
        "<table><tr><th>Source</th><th>Records</th><th>Reasons</th></tr>"
        f"{src_rows}</table>"
        if src_rows
        else ""
    )
    excluded = ", ".join(str(x) for x in report.get("excluded_from") or [])
    correction = report.get("correction") or {}
    corr_bits = "".join(
        f' · <a href="{_e(h)}">{_e(t)}</a>'
        for h, t in (
            (correction.get("corrections"), "corrections log"),
            (correction.get("research_queue"), "research queue"),
        )
        if h
    )
    header = report.get("header") or report.get("note") or ""
    body = f"""
<p><span class="k">Report</span> {_e(report.get("name") or "Not yet placed")} ·
   <span class="k">Records</span> {_e(total)} ·
   <span class="k">Placement rules</span> {_e(report.get("placement_rules"))}</p>
<p class="warn"><strong>Not yet placed.</strong> {_e(header)}</p>
{reason_block}
{src_block}
{f"<p class='mut'>This report is excluded from: {_e(excluded)}.</p>" if excluded else ""}
{f"<p class='mut'>{_e(correction.get('note') or '')}{corr_bits}</p>" if correction else ""}
"""
    return _layout(
        title="Unplaced records — data-quality report",
        body=body,
        publication_id=publication_id,
        licence="CC-BY-4.0",
        stamp=stamp,
    )


# --------------------------------------------------------------------------- #
# Landing, catalog index, convenience stub, tombstone                          #
# --------------------------------------------------------------------------- #


def release_landing(
    entry: Mapping[str, Any],
    *,
    dossiers: Sequence[Mapping[str, Any]] = (),
    stamp: Mapping[str, Any] | None = None,
    changes: Mapping[str, Any] | None = None,
) -> bytes:
    """``/releases/<pub>/index.html`` — the release landing: descriptor +
    integrity digest + compartment inventory + download pointers.

    P34.34a (C4 NEW-7 / NEW-31): the released dossier overviews are linked
    from here (never orphaned), and a release that publishes zero records
    says so explicitly instead of rendering an empty page."""
    pub = str(entry["publication_id"])
    comp_rows = "".join(
        f'<tr><td><a href="/r/{_e(pub)}/c/{_e(c["compartment"])}/">'
        f"{_e(c['compartment'])}</a></td>"
        f"<td>{_e(c.get('license'))}</td><td>{_e(c.get('record_count'))}</td>"
        f"<td>{_e(c.get('artifact_count'))}</td></tr>"
        for c in entry.get("compartments") or []
    )
    repro = entry.get("reproducibility") or {}
    total_records = int(entry.get("record_count") or 0)
    # C4 NEW-31: an honestly empty release explains itself — the verified,
    # complete state with no records is different from a broken build.
    empty_block = (
        '<div class="warn"><h2>This release publishes no records</h2>'
        "<p>The integrity manifest and descriptor above verify — the export "
        "simply contained no publishable records at the pinned as-of dates "
        "(every input may have been withheld, or the corpus may be empty). "
        "No route under this namespace claims a record that does not exist; "
        "the empty compartment indexes are the honest state, not a rendering "
        "fault.</p></div>"
        if total_records == 0
        else ""
    )

    # C4 NEW-7: released dossier overviews are reachable from the landing —
    # each carries its provisional posture on its own page. P35.45: the route
    # is the canonical slug path (``usa/ca``), ``safe="/"`` keeps the nesting;
    # the display name is the registry's, the jkey/path stays machine-visible.
    def _dossier_label(d: Mapping[str, Any]) -> str:
        return str(
            d.get("display_name") or d.get("name") or d.get("jurisdiction") or dossier_slug(d)
        )

    listed = dossiers
    more = ""
    if len(dossiers) > PLACE_LIST_MAX:
        top = set(_top_places([dossier_slug(d) for d in dossiers]))
        listed = [d for d in dossiers if dossier_slug(d) in top]
        more = (
            f"<p>{len(dossiers) - len(listed)} more dossiers are linked from "
            "their country's or state's dossier.</p>"
        )
    dossier_lis = "".join(
        f'<li><a href="/r/{_e(pub)}/dossier/{_e(quote(dossier_slug(d), safe="/"))}/">'
        f"{_e(_dossier_label(d))}</a>"
        f' <code class="mut">{_e(dossier_slug(d))}</code></li>'
        for d in listed
    )
    dossier_block = (
        f'<h2>Dossiers</h2><p class="mut">Provisional, computed inventory '
        f"overviews — no human check performed.</p>{more}<ul>{dossier_lis}</ul>"
        if dossier_lis
        else ""
    )
    release_json_link = (
        ' ·\n   <a href="release.json"><code>release.json</code></a>' if stamp is not None else ""
    )
    # P36.67 (TX-14, SIG-TRANSP-024): the release-bound changelog section —
    # the id-level diff totals against the previous activated release (or
    # the first release's baseline), linking CHANGELOG.md + the
    # sig.release-changes/1 index under the immutable namespace.
    changes_block = ""
    if changes:
        _tot = changes.get("totals") or {}
        _prev = (changes.get("index") or {}).get("previous")
        _prev_label = (
            f"{_e((_prev or {}).get('label') or (_prev or {}).get('publication_id'))}"
            if _prev
            else "baseline — no previous release"
        )
        changes_block = (
            "<h2>Changes</h2>\n"
            f"<p>Against {_prev_label}: "
            f"<strong>+{_e(_tot.get('added', 0))} added · "
            f"−{_e(_tot.get('removed', 0))} removed · "
            f"~{_e(_tot.get('changed', 0))} changed</strong>.</p>\n"
            '<p><a href="CHANGELOG.md"><code>CHANGELOG.md</code></a> · '
            f'<a href="/r/{_e(pub)}/transparency/changes/index.json">'
            "<code>changes/index.json</code></a> — the record-id-keyed diff "
            "backing <code>/v1/changes</code>.</p>\n"
        )
    body = f"""
<p><span class="k">Publication</span> <code>{_e(pub)}</code></p>
<p><span class="k">Data release</span> <code>{_e(entry.get("data_release_id"))}</code> ·
   <span class="k">Descriptor digest</span> <code>{_e(entry.get("descriptor_sha256"))}</code></p>
<p><span class="k">As-of world</span> {_e(repro.get("as_of_world"))} ·
   <span class="k">As-of belief</span> {_e(repro.get("as_of_belief"))} ·
   <span class="k">Ruleset</span> {_e(repro.get("ruleset_version"))} ·
   <span class="k">Policy</span> {_e(repro.get("policy_version"))}</p>
{empty_block}
{changes_block}
<h2>Compartments</h2>
<table><tr><th>Compartment</th><th>Licence</th><th>Records</th><th>Artifacts</th></tr>
{comp_rows}</table>
{dossier_block}
<h2>Machine-readable</h2>
<p><a href="catalog_entry.json"><code>catalog_entry.json</code></a> ·
   <a href="integrity_manifest.json"><code>integrity_manifest.json</code></a> ·
   <a href="descriptor.json"><code>descriptor.json</code></a>{release_json_link}</p>
<p class="mut">Records live under <code>/r/{_e(pub)}/c/&lt;compartment&gt;/…</code>.
Completeness: {_e(_display_label((entry.get("completeness") or {}).get("state")))}.</p>
"""
    return _layout(
        title=f"Release {pub[:15]}…",
        body=body,
        publication_id=pub,
        licence="per compartment — see the table",
        stamp=stamp,
        alternate_ld="/releases/catalog.jsonld",
    )


def namespace_landing(entry: Mapping[str, Any], *, stamp: Mapping[str, Any] | None = None) -> bytes:
    """``/r/<pub>/index.html`` — the immutable namespace root landing
    (P34.41 / C4 NEW-29): ``/r/<pub>/`` answers this page instead of a
    bare 403 from a directory with no index.

    The page orients a citation visitor at the namespace root: what the
    publication id is, where the compartment record routes live, and the
    release landing + integrity manifest + descriptor pointers — the same
    facts ``/releases/<pub>/`` carries, framed for the namespace itself."""
    pub = str(entry["publication_id"])
    comp_lis = "".join(
        f'<li><a href="/r/{_e(pub)}/c/{_e(c["compartment"])}/">'
        f"{_e(c['compartment'])}</a> — {_e(c.get('license'))} · "
        f"{_e(c.get('record_count'))} records</li>"
        for c in entry.get("compartments") or []
    )
    repro = entry.get("reproducibility") or {}
    release_json_link = (
        f' ·\n   <a href="/releases/{_e(pub)}/release.json"><code>release.json</code></a>'
        if stamp is not None
        else ""
    )
    body = f"""
<p><span class="k">Publication</span> <code>{_e(pub)}</code></p>
<p><span class="k">Data release</span> <code>{_e(entry.get("data_release_id"))}</code> ·
   <span class="k">As-of world</span> {_e(repro.get("as_of_world"))} ·
   <span class="k">As-of belief</span> {_e(repro.get("as_of_belief"))} ·
   <span class="k">Ruleset</span> {_e(repro.get("ruleset_version"))}</p>
<p>This is the immutable record namespace for one activated release: every
route under <code>/r/{_e(pub)}/</code> is pinned to the bytes the
release's integrity manifest covers — cite these URLs directly.</p>
<h2>Compartments</h2>
<ul>{comp_lis}</ul>
<h2>Release record</h2>
<p><a href="/releases/{_e(pub)}/">release landing</a> ·
   <a href="/releases/{_e(pub)}/catalog_entry.json"><code>catalog_entry.json</code></a> ·
   <a href="/releases/{_e(pub)}/integrity_manifest.json"
      ><code>integrity_manifest.json</code></a> ·
   <a href="/releases/{_e(pub)}/descriptor.json"><code>descriptor.json</code></a>
   {release_json_link}</p>
"""
    return _layout(
        title=f"Release namespace {pub[:15]}…",
        body=body,
        publication_id=pub,
        alternate_ld="/releases/catalog.jsonld",
        licence="per compartment — see the release landing",
        description=(
            f"Immutable SIG release namespace {pub} — the pinned record "
            "routes, evidence anchors and compartment indexes of one "
            "activated release."
        ),
        stamp=stamp,
    )


def releases_index(
    entries: Iterable[Mapping[str, Any]],
    *,
    latest: str | None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """``/releases/index.html`` — the catalog of activated immutable releases."""
    lis = (
        "".join(
            f'<li><a href="{_e(e["publication_id"])}/"><code>{_e(e["publication_id"])}</code></a>'
            f" — {_e((e.get('reproducibility') or {}).get('as_of_world'))} · "
            f"{_e(e.get('record_count'))} records · data release "
            f"<code>{_e(e.get('data_release_id'))}</code>"
            f"{' <strong>(latest)</strong>' if e['publication_id'] == latest else ''}</li>"
            for e in entries
        )
        or "<li><em>No releases are activated yet.</em></li>"
    )
    body = f"""
<p>Every activated publication namespace, newest entry last in the catalog.
Each release is immutable: its bytes never change after activation
(withdrawals deny whole artifacts — they never edit them).</p>
<ul>{lis}</ul>
"""
    return _layout(
        title="SIG releases",
        body=body,
        publication_id=None,
        footer_note="The (latest) marker is a convenience pointer, never a citation.",
        licence="CC-BY-4.0 — this catalog page is SIG metadata; record data "
        "carries its compartment licence",
        stamp=stamp,
        alternate_ld="/releases/catalog.jsonld",
    )


def entity_stub(
    *,
    entity_type: str,
    entity_id: str,
    latest_publication: str,
    record_href: str,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """The ``/entity/<type>/<uuid>/`` convenience landing — a mutable current
    view pointer. States plainly that it is NOT a citation."""
    body = f"""
<p class="warn"><strong>This is a convenience alias for the current view</strong> —
it re-targets silently when a newer release is activated. Cite the released
record instead:</p>
<p><a href="{_e(record_href)}"><code>{_e(record_href)}</code></a></p>
<p><span class="k">Entity</span> <code>{_e(entity_type)}/{_e(entity_id)}</code> ·
   <span class="k">Current release</span> <code>{_e(latest_publication)}</code></p>
"""
    return _layout(
        title=f"{entity_type} {entity_id}",
        body=body,
        publication_id=None,
        footer_note="Mutable overlay page — never an immutable citation.",
        licence="this page is a pointer only — the linked record carries its compartment licence",
        stamp=stamp,
    )


#: The corrections page a tombstone links to (P34.41): the public-safe
#: correction route — never an embedded e-mail address (the shared footer
#: already links ``/dispute/`` for the report path).
CORRECTIONS_HREF = "/corrections/"


def tombstone_page(
    *,
    path: str,
    reason_category: str,
    authority: str,
    decided: str,
    policy_version: str,
    target_kind: str | None = None,
    target_id: str | None = None,
    disposition_ref: str | None = None,
    release_label: str | None = None,
    superseded_by: str | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """The deterministic 410 tombstone — content-free, public-safe fields
    only (reason CATEGORY + authority + decided DATE + policy version —
    never the privileged rationale).

    P34.41 carries the full ``sig.tombstone/1`` field set onto the page
    (the JSON body the deny map serves is the same document shape):
    ``target_kind``/``target_id`` name what was withdrawn, ``decided`` is
    the withdrawal instant, ``disposition_ref`` is the content-derived
    reference to the recorded disposition, ``superseded_by`` names a
    recorded successor when one exists, ``release_label`` names the data
    release, and every tombstone links the corrections page — never an
    embedded e-mail address."""
    target_row = (
        f'<p><span class="k">Target</span> {_e(target_kind)} <code>{_e(target_id)}</code></p>'
        if target_kind or target_id
        else ""
    )
    ref_row = (
        f'<p><span class="k">Disposition</span> <code>{_e(disposition_ref)}</code></p>'
        if disposition_ref
        else ""
    )
    release_row = (
        f'<p><span class="k">Data release</span> <code>{_e(release_label)}</code></p>'
        if release_label
        else ""
    )
    superseded_row = (
        f'<p><span class="k">Superseded by</span> <code>{_e(superseded_by)}</code></p>'
        if superseded_by
        else ""
    )
    body = f"""
<div class="tomb">
<h2>This record is not publicly available</h2>
<p><span class="k">Route</span> <code>{_e(path)}</code></p>
{target_row}
<p><span class="k">State</span> withdrawn — the artifact is denied whole under the
current publication-disposition policy; immutable release bytes are never
rewritten.</p>
<p><span class="k">Reason category</span> {_e(reason_category)} ·
   <span class="k">Authority</span> {_e(authority)} ·
   <span class="k">Withdrawn</span> {_e(decided[:10])} ·
   <span class="k">Policy</span> {_e(policy_version)}</p>
{ref_row}{release_row}{superseded_row}
<p class="mut">The recorded identity is retained so citations resolve to an
honest state rather than a generic 404. Withdrawals apply to every release —
including rolled-back ones. Corrections and disputes are handled through
<a href="{_e(CORRECTIONS_HREF)}">the corrections page</a>.</p>
</div>
"""
    return _layout(
        title="Record withdrawn",
        body=body,
        publication_id=None,
        footer_note="Honest unavailability — a tombstone, not silently stale bytes.",
        stamp=stamp,
    )


def entity_stub_tombstone(
    *,
    entity_type: str,
    entity_id: str,
    reason_category: str,
    authority: str,
    decided: str,
    policy_version: str,
    disposition_ref: str | None = None,
    release_label: str | None = None,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """The ``/entity/<type>/<id>/`` convenience stub under a withdrawal
    (P34.41): the mutable alias answers the tombstone honestly instead of
    pointing at denied bytes — generated from the same deny set the nginx
    map carries."""
    ref_row = (
        f'<p><span class="k">Disposition</span> <code>{_e(disposition_ref)}</code></p>'
        if disposition_ref
        else ""
    )
    release_row = (
        f'<p><span class="k">Data release</span> <code>{_e(release_label)}</code></p>'
        if release_label
        else ""
    )
    body = f"""
<div class="tomb">
<h2>This entity is not publicly available</h2>
<p><span class="k">Route</span> <code>{_e(f"/entity/{entity_type}/{entity_id}/")}</code></p>
<p><span class="k">Entity</span> <code>{_e(entity_type)}/{_e(entity_id)}</code></p>
<p><span class="k">State</span> withdrawn — the current-view alias is denied under
the current publication-disposition policy; the convenience pointer is never a
citation.</p>
<p><span class="k">Reason category</span> {_e(reason_category)} ·
   <span class="k">Authority</span> {_e(authority)} ·
   <span class="k">Withdrawn</span> {_e(decided[:10])} ·
   <span class="k">Policy</span> {_e(policy_version)}</p>
{ref_row}{release_row}
<p class="mut">Withdrawn records stay honest rather than silently absent:
corrections and disputes are handled through
<a href="{_e(CORRECTIONS_HREF)}">the corrections page</a>.</p>
</div>
"""
    return _layout(
        title=f"{entity_type} {entity_id} withdrawn",
        body=body,
        publication_id=None,
        footer_note="Mutable overlay page — never an immutable citation.",
        stamp=stamp,
    )


def error_page(*, title: str, detail: str) -> bytes:
    """A small honest error page (404/400/409 bodies for the resolver)."""
    return _layout(
        title=title,
        body=f"<p>{_e(detail)}</p>",
        publication_id=None,
    )


# --------------------------------------------------------------------------- #
# P32.14 (SIG-FIND-003, ADR-133): the no-JS released-corpus search page.
# Served dynamically by the read API from the verified per-compartment FTS5
# index — the static browse/record pages remain the complete offline path.
# Zero JavaScript; every dynamic string escaped; ≤50 rows per page.
# --------------------------------------------------------------------------- #

#: Machine tokens that must never appear as visible labels on a public page
#: (C4 NEW-28). The wire ``value=`` keeps the raw token — only the human text
#: is translated.
_DISPLAY_LABELS = {
    "unreported": "not reported",
    "public-point": "public point",
    "no-public-point": "no public point",
    "not_evaluable": "not evaluable",
}


def _display_label(v: Any) -> str:
    """The human label for a raw enum token (display only — the wire value
    is unchanged)."""
    return _DISPLAY_LABELS.get(str(v), str(v))


def search_error_page(
    *,
    action: str,
    publication_id: str,
    compartment: str,
    status: int,
    code: str,
    detail: str,
    tombstone: Mapping[str, Any] | None = None,
) -> bytes:
    """The HTML error state of the released-corpus search (C4 NEW-13 /
    DR-C4-10, P34.36).

    An HTML client gets a real page — the same zero-JS skeleton as the
    results page — for every error status, never a raw JSON body. The page
    states the status, the machine code and the plain detail, links back to
    the search form, and for a 410 shows the public-safe tombstone fields
    (reason category + authority + decided date — never the privileged
    rationale). No licence line: the page shows no record data.
    """
    titles = {
        400: "the request could not be understood",
        404: "not found",
        409: "the cursor does not belong to this search",
        410: "this release is withdrawn",
        422: "the query was refused",
        429: "the query was rate limited",
        503: "search is not ready",
    }
    state = titles.get(int(status), "the search failed")
    tomb_block = ""
    if tombstone:
        tomb_block = (
            '<p><span class="k">Reason category</span> '
            f"{_e(tombstone.get('reason_category'))} · "
            '<span class="k">Authority</span> '
            f"{_e(tombstone.get('authority'))} · "
            '<span class="k">Policy</span> '
            f"{_e(tombstone.get('policy_version'))}</p>"
        )
    body = f"""
<div class="warn">
<p><strong>{_e(status)} — {_e(state)}.</strong></p>
<p>{_e(detail)}</p>
{tomb_block}
<p class="mut">Error code <code>{_e(code)}</code>. Nothing is lost: the same
answer is available as a JSON body to non-HTML clients.</p>
</div>
<p><a href="{_e(action)}">Back to this compartment's search form</a> ·
   <a href="/r/{_e(publication_id)}/c/{_e(compartment)}/">browse the
   compartment's static pages</a></p>
"""
    # No "immutable release" stamp: an error body is dynamic output, never
    # pinned, citable bytes (the tombstone/error-page precedent).
    return _layout(
        title=f"Search {compartment} — {status}",
        body=body,
        publication_id=None,
    )


def search_page(
    *,
    action: str,
    publication_id: str,
    compartment: str,
    licence: str,
    params: Mapping[str, Any],
    facet_options: Mapping[str, Sequence[tuple[str, int]]],
    result: Mapping[str, Any],
) -> bytes:
    """The complete no-JS search page for one released compartment.

    ``params`` echoes the normalized request (``q`` + facet filters);
    ``result`` is the bounded search response dict (≤50 rows). The form is a
    plain GET — a browser navigates with ``Accept: text/html`` so content
    negotiation selects this representation, no scripting required.
    """
    q = str(params.get("q") or "")
    filters = dict(params.get("filters") or {})
    limit = int(params.get("limit") or 50)

    def _select(name: str, label: str, options: Sequence[tuple[str, int]]) -> str:
        opts = [f'<option value="">{_e(label)} — any</option>']
        for value, count in options:
            sel = " selected" if filters.get(name) == value else ""
            # Display labels are humanised (never a raw enum name); the wire
            # value= keeps the raw token so the form keeps filtering.
            opts.append(
                f'<option value="{_e(value)}"{sel}>'
                f"{_e(_display_label(value))} ({_e(count)})</option>"
            )
        return f'<label>{_e(label)} <select name="{_e(name)}">{"".join(opts)}</select></label>'

    loc_value = filters.get("location") or "any"
    loc_opts = "".join(
        f'<option value="{_e(v)}"{" selected" if loc_value == v else ""}>'
        f"{_e(_display_label(v))}</option>"
        for v in ("any", "public-point", "no-public-point")
    )
    controls = "".join(
        _select(name, label, facet_options.get(name, ()))
        for name, label in (
            ("kind", "Record kind"),
            ("jurisdiction", "Jurisdiction"),
            ("source", "Source"),
            ("technology", "Technology"),
        )
    )
    form = f"""
<form method="get" action="{_e(action)}">
  <p><label>Search <input type="search" name="q" value="{_e(q)}" size="40"
      maxlength="200" placeholder="words or an exact identifier"></label>
     <label>Rows <select name="limit">
       {
        "".join(
            f'<option value="{n}"{" selected" if limit == n else ""}>{n}</option>'
            for n in (10, 25, 50)
        )
    }
     </select></label>
     <label>Location <select name="location">{loc_opts}</select></label></p>
  <p>{controls}</p>
  <p><button type="submit">Search this compartment</button></p>
</form>
"""

    rows: list[str] = []
    for hit in result.get("results") or []:
        # P35.29 (L-2): the typed fallback — never "Unnamed", never an id.
        label = hit.get("label") or _typed_fallback_label(
            hit.get("entity_type"), hit.get("entity_id")
        )
        jur = hit.get("jurisdiction") or "unreported"
        loc = hit.get("location") or ""
        srcs = ", ".join(str(s) for s in (hit.get("sources") or []))
        rows.append(
            "<tr>"
            f'<td><a href="{_e(hit.get("href"))}">{_e(label)}</a>'
            f'<br><code class="mut">{_e(hit.get("record_key"))}</code></td>'
            f"<td>{_e(hit.get('kind'))}</td>"
            f"<td>{_e(_display_label(jur))}</td>"
            f"<td>{_e(_display_label(loc))}</td>"
            f"<td>{_e(srcs)}</td>"
            "</tr>"
        )
    scope = result.get("scope") or {}
    qd = result.get("query") or {}
    exact = " — exact identifier lookup" if qd.get("exact_id") else ""
    # Access-time denials are part of the honest scope (C4 NEW-12): when the
    # current policy withholds indexed records the page names the count and
    # the public-safe reason, never a bare eligible number.
    excluded = scope.get("excluded_records_by_reason") or {}
    excluded_txt = ""
    if excluded:
        excluded_txt = " · withheld under the current policy — " + ", ".join(
            f"{_e(str(k).replace('_', ' '))}: {_e(v)}" for k, v in sorted(excluded.items())
        )
    summary = (
        f'<p class="mut">{_e(len(result.get("results") or []))} row(s) on this page'
        f"{_e(exact)} · {_e(scope.get('indexed_records'))} indexed / "
        f"{_e(scope.get('eligible_records'))} eligible released records in this "
        f"compartment{_e(excluded_txt)}. A page is a bound, not the corpus "
        "size — follow &ldquo;next&rdquo; to continue; total counts are not "
        "computed.</p>"
    )
    if rows:
        table = (
            "<table><thead><tr><th>Record</th><th>Kind</th><th>Jurisdiction</th>"
            "<th>Location</th><th>Sources</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )
    else:
        # C4 NEW-4 / DR-C4-05: the empty state asserts only the query's
        # result — never research status, never a recorded absence.
        table = (
            "<p><em>No released record in this compartment matches.</em> "
            "Try broader terms or fewer filters.</p>"
        )
    cur = result.get("next_cursor")
    if cur:
        import urllib.parse

        qp: dict[str, str] = {}
        if q:
            qp["q"] = q
        for name in ("kind", "jurisdiction", "source", "location", "technology"):
            if filters.get(name):
                qp[name] = filters[name]
        qp["limit"] = str(limit)
        qp["cursor"] = str(cur)
        nav = (
            f'<p><a href="{_e(action)}?{_e(urllib.parse.urlencode(qp))}">'
            f"next {_e(limit)} &rarr;</a> · "
            f'<a href="{_e(action)}">start over</a></p>'
        )
    else:
        nav = f'<p><a href="{_e(action)}">start over</a></p>'

    body = f"""
<p><span class="k">Compartment</span> {_e(compartment)} ·
   <span class="k">Licence</span> {_e(licence)} ·
   <span class="k">Scope</span> {_e(scope.get("indexed_records"))} released records</p>
{form}
{summary}
{table}
{nav}
<p class="mut">Search is lexical retrieval over one licence compartment — a
page order is the stable label+type+id sort, not a relevance score or a
probability of truth. Withdrawn records are denied under the current
publication policy even inside this fixed release. Cross-compartment search
is deliberately not federated: run one compartment at a time, or use the
complete static browse pages under
<code>/r/{_e(publication_id)}/c/{_e(compartment)}/</code> (no service
required).</p>
"""
    return _layout(
        title=f"Search {compartment}",
        body=body,
        publication_id=publication_id,
        licence=licence,
    )


# --------------------------------------------------------------------------- #
# The downloads listing — /releases/<pub>/data/ (P36.50, SIG-TRANSP-014/018)  #
# --------------------------------------------------------------------------- #


def _fmt_size(n: Any) -> str:
    try:
        b = int(n)
    except (TypeError, ValueError):
        return "—"
    if b >= 1 << 20:
        return f"{b / (1 << 20):.1f} MiB"
    if b >= 1 << 10:
        return f"{b / (1 << 10):.1f} KiB"
    return f"{b} B"


def downloads_listing_page(
    listing: Mapping[str, Any],
    *,
    stamp: Mapping[str, Any] | None = None,
) -> bytes:
    """``/releases/<pub>/data/index.html`` — the immutable downloads listing.

    T0 record page (the registry's ``/releases/*/data/**`` row): every
    downloadable file of this release with licence, format, size, row count
    and sha256, grouped the way the listing declares (compartments, per-source
    slices, release + integrity files, transparency metadata), plus the
    signature block and the verify instructions. Renders the bound
    ``sig.download-listing/1`` document verbatim — never a second derivation.
    """
    pub = str(listing.get("publication_id") or "")
    mirror = listing.get("mirror") or {}
    sig = listing.get("signature") or {}
    files = {str(f["path"]): f for f in listing.get("files") or []}

    def _folder(path: str) -> str | None:
        parts = path.split("/")
        if len(parts) <= 2:
            return None
        return parts[0] if parts[0] == "by-dossier" else "/".join(parts[:2])

    def _licences(members: Sequence[Mapping[str, Any]]) -> str:
        return ", ".join(sorted({str(f.get("license") or "") for f in members}))

    def _bytes(members: Sequence[Mapping[str, Any]]) -> str:
        return _fmt_size(sum(int(f.get("byte_size") or 0) for f in members))

    def _group_rows(members: Sequence[Mapping[str, Any]]) -> str:
        """The group's rows: a folder of many files (one JSON document per
        place, over 22,000 nationally) is one row — ``SHA256SUMS`` and
        ``download_listing.json`` name each."""
        folders: dict[str, list[Mapping[str, Any]]] = {}
        for f in members:
            folder = _folder(str(f["path"]))
            if folder is not None:
                folders.setdefault(folder, []).append(f)
        folded = {k: v for k, v in folders.items() if len(v) >= FOLDER_ROW_MIN}
        return "".join(_row(f) for f in members if _folder(str(f["path"])) not in folded) + "".join(
            f"<tr><td><code>{_e(k)}/</code> — {len(v)} files</td><td>—</td>"
            f"<td>{_e(_licences(v))}</td><td>{_e(_bytes(v))}</td><td>—</td>"
            "<td>each in <code>SHA256SUMS</code></td></tr>"
            for k, v in folded.items()
        )

    def _row(f: Mapping[str, Any]) -> str:
        cells = (
            f'<td><a href="{_e(str(f["href"]))}"><code>{_e(str(f["path"]))}</code></a></td>'
            f"<td>{_e(str(f.get('format') or ''))}</td>"
            f"<td>{_e(str(f.get('license') or ''))}</td>"
            f"<td>{_e(_fmt_size(f.get('byte_size')))}</td>"
            f"<td>{_e(str(f['row_count']) if f.get('row_count') is not None else '—')}</td>"
            f"<td><code>{_e(str(f.get('sha256') or '')[:16])}…</code></td>"
        )
        return f"<tr>{cells}</tr>"

    sections: list[str] = []
    places: list[str] = []
    for group in listing.get("groups") or []:
        members = [files[p] for p in group.get("files") or [] if p in files]
        if group.get("kind") == "dossier":
            places.append(
                f"<tr><td>{_e(str(group.get('title') or group.get('id') or ''))}</td>"
                f"<td>{len(members)}</td><td>{_e(_bytes(members))}</td>"
                f"<td>{_e(_licences(members))}</td></tr>"
            )
            continue
        rows = _group_rows(members)
        named = [p for p in group.get("files") or [] if p not in files]
        title = str(group.get("title") or group.get("id") or "")
        lic = str(group.get("license") or "")
        head = (
            f"<h2>{_e(title)}</h2>"
            f'<p class="mut">Licence: <strong>{_e(lic)}</strong>'
            + (
                f" · source <code>{_e(str(group['source_id']))}</code>"
                if group.get("source_id")
                else ""
            )
            + "</p>"
        )
        table = (
            "<table><thead><tr><th>File</th><th>Format</th><th>Licence</th>"
            "<th>Size</th><th>Rows</th><th>sha256</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
            if rows
            else ""
        )
        named_line = (
            "<p>Named integrity members (self-referential — they are named, "
            "not listed): " + ", ".join(f"<code>{_e(p)}</code>" for p in named) + "</p>"
            if named
            else ""
        )
        sections.append(f"<section>{head}{table}{named_line}</section>")
    if places:
        sections.append(
            '<section><h2>Per-place slices</h2><p class="mut">The files are under '
            "<code>by-dossier/</code>; <code>download_listing.json</code> links each.</p>"
            "<table><thead><tr><th>Place</th><th>Files</th><th>Size</th><th>Licence</th></tr>"
            f"</thead><tbody>{''.join(places)}</tbody></table></section>"
        )

    sig = listing.get("signature") or {}
    mirror = listing.get("mirror") or {}
    state = str(sig.get("state") or "unsigned")
    if state == "signed":
        sig_text = (
            "Signed by the SIG release pipeline "
            f"({_e(str(sig.get('algorithm') or 'minisign'))}) — "
            f"the signature proves integrity, never approval (SIG-REL-015). "
            f"Public key: <code>{_e(str(sig.get('public_key_file') or ''))}</code>."
        )
    else:
        sig_text = (
            "Not yet signed — "
            + _e(str(sig.get("reason") or "the pipeline key is not provisioned (OP-20)"))
            + ". "
            "SHA256SUMS still verifies every byte below."
        )
    body = f"""
<p>This is the citable, immutable downloads listing for this release —
{_e(str(listing.get("release_id") or ""))}. The mutable convenience view is
<a href="/data/">/data/</a>; this URL names exactly these bytes forever.</p>
<p class="mut">Every bundle's <code>ATTRIBUTION.txt</code> · <code>LICENCE.txt</code>
states the captured terms and the operator-accepted basis verbatim (ADR-183 —
no withdrawal): a bad bundle is corrected by a new release, never retracted
silently. The public mirror is <code>{_e(str(mirror.get("base_url") or ""))}</code>
({_e(str(mirror.get("provider") or ""))} · {_e(str(mirror.get("status") or ""))});
links are the host's content-hash keys.</p>
<section><h2>Integrity</h2>
<p>{sig_text}</p>
<p>Verify a download: <code>sha256sum -c SHA256SUMS</code> ·
<code>minisign -Vm SHA256SUMS -p sig-release.minisign.pub</code> · the
machine-readable listing is <a
href="/releases/{_e(pub)}/data/download_listing.json"><code>download_listing.json</code></a>.</p></section>
{"".join(sections)}
"""
    return _layout(
        title="Downloads",
        body=body,
        publication_id=pub or None,
        licence="per compartment (each bundle names its licence)",
        stamp=stamp,
        description=(
            "The immutable downloads listing for this release — every file "
            "with its licence, size, row count and sha256."
        ),
    )
