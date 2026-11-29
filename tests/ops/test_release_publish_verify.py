# SPDX-License-Identifier: Apache-2.0
"""Offline tests for the P32.25 accepted-release publish + verification
harness (SIG-TRUST-009, ADR-144).

The run exercises the REAL ``exports.release`` machinery (activate/rollback/
clear_latest_pointer/record_withdrawal/apply_withdrawals/route_access/
resolve_selector/validate_release) over a SYNTHESIZED fixture candidate in
throwaway registries — the committed release trees left the repository under
P35.53's NEW-5 eviction (G3 RM-8), so ``tests/ops/candidate_fixture`` builds
the packet at test time from the still-committed export + recovery inputs.
The production surface is not probed; that is the recorded return pass,
never claimed here.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import candidate_fixture
import pytest
from exports.release import ReleaseError

from exports import release as rel
from ops import release_publish_verify as rpv

REPO = Path(__file__).resolve().parents[2]
PRIOR = (
    REPO
    / "docs"
    / "build"
    / "reports"
    / "p32.24-investigation-journey-verification"
    / "corpus_export"
)


@pytest.fixture(scope="module")
def packet(tmp_path_factory) -> Path:
    """The synthesized candidate packet — built once, copied for tampering."""
    return candidate_fixture.build_candidate_packet(tmp_path_factory.mktemp("packet"))


@pytest.fixture(scope="module")
def gate(tmp_path_factory, packet: Path) -> Path:
    """The fixture gate readout naming this exact synthesized packet."""
    return candidate_fixture.write_gate_readout(
        packet, tmp_path_factory.mktemp("gate") / "GATE-FIXTURE.md"
    )


def _manifest(packet: Path) -> dict:
    """The synthesized packet's manifest — the expectations below are derived
    from it (P34.22a: tests move from pinned values to manifest-derived)."""
    return json.loads((packet / "CANDIDATE_MANIFEST.json").read_text())


@pytest.fixture(scope="module")
def pins(packet: Path) -> rpv.CandidatePins:
    return rpv.pins_from_candidate_dir(packet)


def _integrity_artifacts(packet: Path) -> list[dict]:
    manifest = json.loads(
        next(
            (packet / "candidate_release" / "releases").glob("*/integrity_manifest.json")
        ).read_text()
    )
    return manifest["artifacts"]


@pytest.fixture(scope="module")
def proof(tmp_path_factory, packet: Path, gate: Path) -> dict:
    """One shared bounded-publish run — every assertion reads the SAME
    emitted evidence packet."""
    out = tmp_path_factory.mktemp("rpv") / "report"
    return rpv.run(
        candidate_dir=packet,
        out_dir=out,
        prior_export_dir=PRIOR,
        gate_readout=gate,
        config_path=REPO / "ops" / "config.toml",
    )


def _check(proof: dict, check_id: str) -> dict:
    for c in proof["checks"]:
        if c["id"] == check_id:
            return c
    raise AssertionError(f"check {check_id} absent from the proof")


# ---------------------------------------------------------------------------
# Preflight — the packet must BE the accepted candidate
# ---------------------------------------------------------------------------


def test_preflight_pins_exactly_the_accepted_candidate(
    proof: dict, pins: rpv.CandidatePins, packet: Path
) -> None:
    chk = _check(proof, "PF.candidate_pinned")
    assert chk["status"] == "pass"
    accepted = proof["accepted"]
    manifest = _manifest(packet)
    release = manifest["release"]
    cand = manifest["candidate"]
    assert accepted["publication_id"] == pins.publication_id == release["publication_id"]
    assert accepted["identity_digest"] == pins.identity_digest == cand["identity_digest"]
    assert (
        accepted["frozen_snapshot_digest"]
        == pins.frozen_snapshot_digest
        == cand["frozen_snapshot_digest"]
    )
    assert accepted["ruleset_version"] == "provisional-ruleset/1"
    assert accepted["data_release_id"] == release["descriptor"]["data_release_id"]
    assert accepted["as_of_world"] == release["descriptor"]["as_of_world"]
    assert accepted["as_of_belief"] == release["descriptor"]["as_of_belief"]
    assert accepted["evaluation"] == {
        "status": "deferred",
        "mode": "shadow",
        "applied": [],
    }
    assert accepted["artifact_count"] == len(_integrity_artifacts(packet))


def test_proof_reports_the_superseded_candidate_posture(proof: dict) -> None:
    """P34.22a / B-4: pointed at the p32.23a packet the run reports rehearsal
    evidence of a superseded candidate — never a production verification."""
    assert proof["subject"]["superseded"] is True
    assert proof["subject"]["posture"] == rpv.SUPERSEDED_POSTURE
    assert "superseded" in proof["subject"]["posture"]
    assert "no publish authorised" in proof["subject"]["posture"]
    chk = _check(proof, "PF.publish_authority")
    assert chk["status"] == "deferred"
    assert "superseded candidate" in chk["detail"]
    readme = (Path(proof["publish"]["registry"]).parent / "README.md").read_text()
    assert "no publish authorised" in readme


def test_gate_readout_is_the_publish_authority(proof: dict) -> None:
    assert _check(proof, "PF.gate_signed")["status"] == "pass"


def test_preflight_refuses_a_different_candidate(tmp_path: Path, packet: Path, gate: Path) -> None:
    """A packet claiming a different publication id can never be published by
    this run — the gate-signed readout is the publish authority: a manifest
    naming a publication the readout does not has no publish authority."""
    tampered = tmp_path / "packet"
    shutil.copytree(packet, tampered)
    cman_path = tampered / "CANDIDATE_MANIFEST.json"
    cman = json.loads(cman_path.read_text())
    cman["release"]["publication_id"] = "p-not-the-accepted-one"
    cman_path.write_text(json.dumps(cman))
    with pytest.raises(rpv.PublishVerificationError, match="publish authority"):
        rpv.preflight(tampered, gate, rpv.pins_from_candidate_dir(tampered))


def test_preflight_refuses_tampered_bytes(
    tmp_path: Path, packet: Path, gate: Path, pins: rpv.CandidatePins
) -> None:
    tampered = tmp_path / "packet"
    shutil.copytree(packet, tampered)
    victim = next((tampered / "candidate_release" / "r").rglob("index.html"))
    victim.write_bytes(victim.read_bytes() + b"tampered")
    with pytest.raises(rpv.PublishVerificationError):
        rpv.preflight(tampered, gate, pins)


def test_preflight_refuses_without_a_signed_gate(
    tmp_path: Path, packet: Path, pins: rpv.CandidatePins
) -> None:
    unsigned = tmp_path / "GATE-G3.md"
    unsigned.write_text("# GATE-G3\nStatus: pending\n")
    with pytest.raises(rpv.PublishVerificationError, match="publish authority"):
        rpv.preflight(packet, unsigned, pins)


def test_a_dossier_claiming_completion_is_refused(
    tmp_path: Path, packet: Path, gate: Path, pins: rpv.CandidatePins
) -> None:
    tampered = tmp_path / "packet"
    shutil.copytree(packet, tampered)
    dp = tampered / "candidate_export" / "web" / "research_dossiers.json"
    doc = json.loads(dp.read_text())
    doc["dossiers"][0]["completeness"]["pilot_complete"] = True
    dp.write_text(json.dumps(doc))
    with pytest.raises(rpv.PublishVerificationError, match="pilot completion"):
        rpv.preflight(tampered, gate, pins)


# ---------------------------------------------------------------------------
# The atomic publish
# ---------------------------------------------------------------------------


def test_pointer_flips_after_full_validation(proof: dict, pins: rpv.CandidatePins) -> None:
    assert _check(proof, "P.validate_first")["status"] == "pass"
    pointer = proof["publish"]["pointer"]
    assert pointer["before"] is None
    assert pointer["after"]["publication_id"] == pins.publication_id
    assert pointer["after"]["manifest_sha256"] == pins.release_manifest_sha256
    assert _check(proof, "P.staged_revalidates")["status"] == "pass"
    assert _check(proof, "P.activation_receipt")["status"] == "pass"


def test_publish_refuses_a_non_fresh_registry(
    tmp_path: Path, packet: Path, pins: rpv.CandidatePins
) -> None:
    reg = tmp_path / "registry"
    reg.mkdir()
    (reg / "stale.txt").write_text("x")
    with pytest.raises(rpv.PublishVerificationError, match="not empty"):
        rpv.publish(packet, reg, pins)


# ---------------------------------------------------------------------------
# Public verification
# ---------------------------------------------------------------------------


def test_all_public_checks_pass(proof: dict) -> None:
    expected = {
        "V.digests",
        "V.http_reads",
        "V.citations",
        "V.records_honest_zero",
        "V.search_honest",
        "V.tiles_honest",
        "V.withdrawal_barrier",
        "V.suppressed_slices",
        "V.disclosures",
        "V.intake_unavailable",
        "V.zero_js",
    }
    ids = {c["id"] for c in proof["checks"]}
    assert expected <= ids
    for cid in expected:
        assert _check(proof, cid)["status"] == "pass", cid


def test_unauthenticated_reads_match_approved_digests(proof: dict, packet: Path) -> None:
    chk = _check(proof, "V.http_reads")
    ev = chk["evidence"]
    assert ev["non_200"] == []
    assert ev["digest_mismatches"] == []
    # every manifest artifact + the directory/overlay routes
    assert ev["gets"] >= len(_integrity_artifacts(packet)) + 5
    digests = _check(proof, "V.digests")["evidence"]
    assert digests["mismatches"] == [] and digests["undeclared"] == []


def test_search_is_honestly_absent_not_a_fallback(proof: dict) -> None:
    outcomes = _check(proof, "V.search_honest")["evidence"]["outcomes"]
    by_comp = {(o["pub"], o["comp"]): (o["status"], o["code"]) for o in outcomes}
    for (_pub, _comp), got in by_comp.items():
        assert got[0] == 404
        assert got[1] in {"unknown_compartment", "unknown_publication"}


def test_intake_is_verified_unavailable_only(proof: dict) -> None:
    ev = _check(proof, "V.intake_unavailable")["evidence"]
    assert ev["config_operational"] is False
    assert ev["env_gate"] is False
    assert ev["armed_env_but_uncommitted_config"] is False
    assert ev["new_status"] == 503
    assert ev["post_status"] == 503
    assert ev["staged_intake_refs"] == []
    assert "synthetic" in _check(proof, "V.intake_unavailable")["detail"].lower()


# ---------------------------------------------------------------------------
# Rollback
# ---------------------------------------------------------------------------


def test_prior_release_rollback_is_atomic(proof: dict) -> None:
    ev = _check(proof, "R.prior_release")["evidence"]
    assert ev["post_latest"]["publication_id"] == rpv.PRIOR_RELEASE_ID
    assert ev["post_latest"]["rolled_back"] is True
    # old citations preserve bytes — the candidate's unaffected artifact
    # still serves the approved digest after the rollback
    assert ev["untouched_route_digest_ok"] is True
    # current withdrawals keep denying under the rollback
    assert ev["denied_candidate_route_permitted"] is False
    assert ev["denied_prior_route_permitted"] is False
    assert ev["catalog_publications"] == 2


def test_no_prior_pointer_rollback(proof: dict) -> None:
    ev = _check(proof, "R.no_prior_pointer")["evidence"]
    assert ev["latest_exists"] is False
    assert ev["catalog_publications"] == 1
    assert ev["evidence_route_digest_ok"] is True
    assert ev["receipt"]["cleared"] is True


def test_failed_deploy_leaves_previous_release(proof: dict) -> None:
    ev = _check(proof, "R.refused_deploy")["evidence"]
    assert ev["activate_refused"] is True
    assert ev["latest_unchanged"] is True
    assert ev["catalog_unchanged"] is True


def test_clear_latest_pointer_refuses_when_absent(tmp_path: Path) -> None:
    """clear_latest_pointer is not silently idempotent — a registry with no
    pointer has nothing to clear."""
    registry = tmp_path / "registry"
    registry.mkdir()
    with pytest.raises(ReleaseError, match="already absent"):
        rel.clear_latest_pointer(registry)


def test_tombstoning_never_mutates_the_release_input(tmp_path: Path, packet: Path) -> None:
    """Regression for the hardlink write-through: staged artifacts are
    hardlinks into the release dir, so a tombstone write used to corrupt the
    immutable release input (P32.24's committed corpus_release was hit by
    exactly this). Denying a route must leave the release dir byte-identical."""
    release_dir = tmp_path / "release"
    shutil.copytree(packet / "candidate_release", release_dir)
    registry = tmp_path / "registry"
    rel.activate(registry, release_dir)
    manifest = json.loads(next(release_dir.glob("releases/*/integrity_manifest.json")).read_text())
    art = next(a for a in manifest["artifacts"] if "evidence" in a["path"])
    uuid = art["path"].split("evidence/")[1].split("/")[0]
    before = (release_dir / art["path"]).read_bytes()
    from datetime import UTC, datetime

    from policy.eligibility import (
        Disposition,
        ReasonCategory,
        TargetKind,
        new_disposition,
    )

    rel.record_withdrawal(
        registry,
        [
            new_disposition(
                target_kind=TargetKind.ARTIFACT,
                target_id=uuid,
                disposition=Disposition.WITHDRAW,
                reason_category=ReasonCategory.SAFETY_WITHDRAWAL,
                authority="test",
                decided_at=datetime(2026, 10, 20, tzinfo=UTC),
            )
        ],
    )
    # the staged route is a tombstone now, but the release bytes are untouched
    assert (release_dir / art["path"]).read_bytes() == before
    staged_tomb = registry / "staged" / art["path"].rsplit("index.html", 1)[0] / "index.html"
    assert b"tombstone" in staged_tomb.read_bytes().lower() or (
        b"withdrawn" in staged_tomb.read_bytes().lower()
    )


# ---------------------------------------------------------------------------
# The proof itself
# ---------------------------------------------------------------------------


def test_verdict_and_report_artifacts(proof: dict, tmp_path_factory) -> None:
    assert proof["schema"] == rpv.PROOF_SCHEMA
    assert proof["verdict"] == "pass"
    assert proof["live_verification"] is False
    assert proof["counts"]["fail"] == 0
    # the emitted packet
    out = Path(proof["publish"]["registry"]).parent
    assert (out / "PUBLISH_PROOF.json").exists()
    assert (out / "PUBLIC_VERIFICATION.md").exists()
    assert (out / "ROLLBACK_REHEARSAL.json").exists()
    assert (out / "LIVE_RETURN_PASS.json").exists()
    rp = json.loads((out / "LIVE_RETURN_PASS.json").read_text())
    assert rp["status"] == "prepared_not_executed"
    assert {d["id"] for d in rp["open_deferrals"]} == {
        "D-R10-PUBLISH-1",
        "D-P32.23a-1",
        "D-R10-LIVE-1",
        "D-P32.16-1",
    }
    md = (out / "PUBLIC_VERIFICATION.md").read_text()
    assert "No production exposure is claimed" in md
    assert "NOT DONE" in md


def test_a_non_pass_check_requires_owner_and_landing() -> None:
    with pytest.raises(rpv.PublishVerificationError, match="owner"):
        rpv._check("X.test", "fail", "something", owner=None, landing=None)


def test_cli_wiring() -> None:
    from ops.cli import build_parser

    parser = build_parser()
    # --candidate is required — no production default exists (P34.22a)
    with pytest.raises(SystemExit):
        parser.parse_args(["release-publish", "--out", "x"])
    args = parser.parse_args(
        ["release-publish", "--out", "x", "--candidate", "docs/build/reports/x"]
    )
    assert args.command == "release-publish"
    assert args.candidate == "docs/build/reports/x"


def test_input_packet_is_untouched_by_the_run(proof: dict, packet: Path) -> None:
    """The run stages copies — the candidate packet it read must be
    byte-identical afterwards (a hardlink write-through would corrupt it)."""
    manifest = json.loads(
        next(
            (packet / "candidate_release" / "releases").glob("*/integrity_manifest.json")
        ).read_text()
    )
    for art in manifest["artifacts"]:
        p = packet / "candidate_release" / art["path"]
        import hashlib

        assert hashlib.sha256(p.read_bytes()).hexdigest() == art["sha256"], art["path"]


# ---------------------------------------------------------------------------
# V7 — API parity (P35.57, G3 §6.4, SIG-REL-010)
# ---------------------------------------------------------------------------

_PUB_T = "p-" + "c" * 64


def _mini_release(
    root: Path, pub: str, *, docs: dict[str, dict] | None = None, dossier_pages: int = 0
) -> tuple[Path, list[dict]]:
    """A minimal on-disk release tree + manifest artifacts for the V7 check —
    the check reads paths from the artifact list and bytes from the tree."""
    import hashlib

    release_dir = root / "release"
    artifacts: list[dict] = []

    def emit(rel: str, obj) -> None:
        data = json.dumps(obj, sort_keys=True).encode()
        p = release_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        artifacts.append(
            {
                "path": rel,
                "sha256": hashlib.sha256(data).hexdigest(),
                "byte_size": len(data),
                "compartment": "sig_graph",
                "license": "CC-BY-4.0",
            }
        )

    emit(
        f"releases/{pub}/descriptor.json",
        {"schema": "sig.publication-descriptor/1", "publication_id": pub},
    )
    for i in range(dossier_pages):
        emit(f"r/{pub}/dossier/d{i}/index.html", f"<html>d{i}</html>")
    for doc_rel, body in (docs or {}).items():
        emit(doc_rel, body)
    return release_dir, artifacts


def _slice_index(pub: str, paths: list[str], routes: list[str] | None = None) -> dict:
    routes = routes or ["/v1/export"] * len(paths)
    return {
        "schema": "sig.api-slice/1",
        "publication_id": pub,
        "documents": [{"route": r, "path": p} for r, p in zip(routes, paths, strict=True)],
    }


def test_api_parity_passes_on_the_emitted_slice(proof: dict) -> None:
    """P37.65a (D-P37.65a-14): ``build_release`` now emits the
    ``r/<pub>/api/`` slice, so the committed candidate's api-parity check
    passes on declared, pinned, parseable documents — the emit half of
    D-P35.57-1 has landed."""
    chk = _check(proof, "PF.api_parity")
    assert chk["status"] == "pass"
    assert str(chk["evidence"]["index"]).endswith("/api/index.json")


def test_api_parity_deferred_on_a_pre_slice_release(tmp_path: Path) -> None:
    """A release predating the api-slice emit — no ``api/`` tree, no
    dossier pages — still records the deferred gap honestly (owner+landing),
    never a refusal of a release that predates the contract."""
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T)
    chk = rpv.api_parity_check(release_dir, _PUB_T, artifacts)
    assert chk["status"] == "deferred"
    assert chk["owner"] and chk["landing"]


def test_api_parity_passes_on_a_complete_slice(tmp_path: Path) -> None:
    api = f"r/{_PUB_T}/api"
    docs = {
        f"{api}/index.json": _slice_index(
            _PUB_T, [f"{api}/export.json", f"{api}/dossier/jurisdiction/okc.json"]
        ),
        f"{api}/export.json": {"exports": []},
        f"{api}/dossier/jurisdiction/okc.json": {
            "scope": "jurisdiction:okc",
            "release": {"publication_id": _PUB_T},
        },
    }
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, docs=docs)
    chk = rpv.api_parity_check(release_dir, _PUB_T, artifacts)
    assert chk["status"] == "pass"
    assert len(chk["evidence"]["documents"]) == 2


def test_api_parity_refuses_dossier_pages_with_no_slice(tmp_path: Path) -> None:
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, dossier_pages=2)
    with pytest.raises(rpv.PublishVerificationError, match="api-slice"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)


def test_api_parity_refuses_slice_files_with_no_index(tmp_path: Path) -> None:
    release_dir, artifacts = _mini_release(
        tmp_path, _PUB_T, docs={f"r/{_PUB_T}/api/export.json": {"exports": []}}
    )
    with pytest.raises(rpv.PublishVerificationError, match="no .*index"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)


def test_api_parity_refuses_an_unpinned_document(tmp_path: Path) -> None:
    api = f"r/{_PUB_T}/api"
    docs = {
        f"{api}/index.json": _slice_index(_PUB_T, [f"{api}/phantom.json"]),
        f"{api}/phantom.json": {"x": 1},
    }
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, docs=docs)
    # Drop the doc's manifest pin — the file exists but is not pinned.
    artifacts = [a for a in artifacts if a["path"] != f"{api}/phantom.json"]
    with pytest.raises(rpv.PublishVerificationError, match="not pinned"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)


def test_api_parity_refuses_a_wrong_publication_index(tmp_path: Path) -> None:
    api = f"r/{_PUB_T}/api"
    docs = {
        f"{api}/index.json": _slice_index("p-" + "9" * 64, []),
    }
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, docs=docs)
    with pytest.raises(rpv.PublishVerificationError, match="names publication"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)


def test_api_parity_refuses_dossier_pages_the_slice_does_not_cover(
    tmp_path: Path,
) -> None:
    api = f"r/{_PUB_T}/api"
    docs = {
        f"{api}/index.json": _slice_index(_PUB_T, [f"{api}/export.json"]),
        f"{api}/export.json": {"exports": []},
    }
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, docs=docs, dossier_pages=1)
    with pytest.raises(rpv.PublishVerificationError, match="no api/dossier"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)


def test_api_parity_refuses_a_foreign_release_stamp(tmp_path: Path) -> None:
    api = f"r/{_PUB_T}/api"
    docs = {
        f"{api}/index.json": _slice_index(_PUB_T, [f"{api}/export.json"]),
        f"{api}/export.json": {"exports": [], "release": {"publication_id": "p-" + "9" * 64}},
    }
    release_dir, artifacts = _mini_release(tmp_path, _PUB_T, docs=docs)
    with pytest.raises(rpv.PublishVerificationError, match="embeds release"):
        rpv.api_parity_check(release_dir, _PUB_T, artifacts)
