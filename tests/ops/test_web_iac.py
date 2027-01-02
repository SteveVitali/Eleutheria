# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""The repo-owned `sig-web` image + deploy path (P31.15 / SURFACE.2, ADR-R9-TILES).

Deterministic proxies for the compression deliverable: `ops/web/nginx.conf` carries
gzip + Brotli for the text types, the registered `application/vnd.pmtiles` media
type, byte-range serving for the per-compartment archives, and the sane cache
policy; `ops/web/Dockerfile` compiles ngx_brotli against the EXACT nginx version
from sha256-verified sources (Alpine's packaged module is ABI-incompatible);
`ops/gcp/web.sh` reproduces the hand-made service shape on the pinned-digest image.

A real `nginx -t` + byte-range serve test runs when a Docker daemon is present
(else it skips loudly like tests/db does — the structural assertions below always
run).
"""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from email.message import Message
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "ops" / "web"
NGINX_CONF = WEB_DIR / "nginx.conf"
DOCKERFILE = WEB_DIR / "Dockerfile"
WEB_SH = REPO_ROOT / "ops" / "gcp" / "web.sh"


def _no_adc_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "SIG_GCP_PROJECT"}
    env.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    env["CLOUDSDK_CONFIG"] = "/nonexistent-sig-adc"
    return env


def _docker() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        # Bounded (P34.34b): a half-up daemon (socket accepts, API never
        # answers) makes `docker info` hang forever — unreachable is False,
        # not an infinite collection-time block.
        return (
            subprocess.run(
                ["docker", "info"], capture_output=True, check=False, timeout=15
            ).returncode
            == 0
        )
    except subprocess.TimeoutExpired:
        return False


requires_docker = pytest.mark.skipif(not _docker(), reason="no Docker daemon")

# --- the nginx config is linted ------------------------------------------------

_BALANCED = re.compile(r"^[^{}]*$")


def test_nginx_conf_braces_balanced_and_directives_terminated() -> None:
    text = NGINX_CONF.read_text(encoding="utf-8")
    stripped = [ln.split("#", 1)[0].strip() for ln in text.splitlines()]
    stripped = [ln for ln in stripped if ln]
    depth = 0
    pending: str | None = None  # a multi-line directive (e.g. gzip_types … ;)
    for ln in stripped:
        if pending is not None:
            pending += " " + ln
            if "{" in ln or "}" in ln:
                raise AssertionError(f"directive crosses a block boundary: {pending!r}")
            if pending.rstrip().endswith(";"):
                pending = None
            continue
        depth += ln.count("{") - ln.count("}")
        assert depth >= 0, f"brace underflow at {ln!r}"
        if "{" not in ln and "}" not in ln and not ln.endswith(";"):
            pending = ln
    assert depth == 0, "unbalanced braces in nginx.conf"
    assert pending is None, f"unterminated directive: {pending!r}"


def test_nginx_conf_compression_contract() -> None:
    text = NGINX_CONF.read_text(encoding="utf-8")
    assert "load_module /usr/lib/nginx/modules/ngx_http_brotli_filter_module.so;" in text
    assert re.search(r"^\s*gzip\s+on;", text, re.M)
    assert re.search(r"^\s*brotli\s+on;", text, re.M)
    # Both compressors cover the ticket's text types — JSON, CSS, HTML (implicit),
    # SVG (+ the island JS + geo+json).
    for mime in (
        "text/css",
        "application/json",
        "application/javascript",
        "image/svg+xml",
        "application/geo+json",
    ):
        assert mime in text, f"{mime} not in the compression type lists"
    # application/vnd.pmtiles is the REGISTERED media type and is never a
    # compression type (the archive is already gzip-compressed inside).
    assert "application/vnd.pmtiles pmtiles;" in text
    for directive in ("gzip_types", "brotli_types"):
        block = re.search(rf"{directive}\s+([^;]+);", text, re.S)
        assert block is not None
        assert "vnd.pmtiles" not in block.group(1), directive


def test_release_template_never_probes_for_precompressed_siblings() -> None:
    """No release tree carries a precompressed `.gz`/`.br` sibling of a served
    file, and each probe for one on the gcsfuse mount is a billed ListObjects
    plus a stat — so the release template turns both static modules off,
    explicitly and exactly once."""
    text = NGINX_CONF.read_text(encoding="utf-8")
    for directive in ("gzip_static", "brotli_static"):
        values = re.findall(rf"^\s*{directive}\s+(\w+);", text, re.M)
        assert values == ["off"], f"{directive}: {values}"


def test_release_template_limits_pages_only_and_by_the_balancers_client_address() -> None:
    text = NGINX_CONF.read_text(encoding="utf-8")
    assert "limit_req_zone $sig_page_key zone=sig_pages:10m rate=30r/m;" in text
    assert "limit_req zone=sig_pages burst=60 nodelay;" in _server_body(text)
    assert "limit_req_status 429;" in text
    # The peer is Cloud Run's own proxy, one address for every visitor: keying
    # on it alone would put the whole site behind one allowance.
    assert "limit_req_zone $remote_addr" not in text
    assert "limit_req_zone $binary_remote_addr" not in text
    key = re.search(
        r'map\s+"\$\{SIG_STAGING\}\$uri"\s+\$sig_page_key\s*\{(.*?)\n    \}', text, re.S
    )
    assert key is not None
    assert 'default "";' in key.group(1)
    # Withdrawn pages answer 410 to everyone: their bodies match first.
    assert key.group(1).index('"~^0/conf/tombstone/" "";') < key.group(1).index("$sig_client_addr")
    page = re.search(r'"~(\S+)"\s+\$sig_client_addr;', key.group(1))
    assert page is not None
    for uri in ("/", "/place/", "/a/b/index.html", "/releases", "/r/p-1/entity/x/"):
        assert re.search(page.group(1), "0" + uri), uri
        assert not re.search(page.group(1), "1" + uri), uri  # staging origins
    for uri in (
        "/data.json",
        "/tiles/us-sites.0123abcd.pmtiles",
        "/_astro/app.js",
        "/robots.txt",
        "/changes/all.atom",
        "/artifact/web/dossier_sources/usa.runs.jsonl.gz",
    ):
        assert not re.search(page.group(1), "0" + uri), uri


def test_nginx_conf_serves_the_gcsfuse_root_with_ranges_and_cache_policy() -> None:
    text = NGINX_CONF.read_text(encoding="utf-8")
    # P35.54: the file is the G3 §4.2 release-layout template — the latest
    # view roots at the staged v/ tree the per-revision env names; the
    # legacy /mnt/sig-web root lives in nginx-legacy.conf until cutover.
    assert re.search(r"^\s*root\s+/mnt/rel/staged/v/\$\{SIG_LATEST_PUB\};", text, re.M)
    assert re.search(r"^\s*listen\s+8080;", text, re.M)  # Cloud Run $PORT
    assert re.search(r"location\s+/tiles/", text)  # the per-compartment archives
    assert re.search(r"location\s+/_astro/", text)
    assert "immutable" in text  # content-hashed assets only
    assert "must-revalidate" in text  # everything else revalidates on publish
    # Nothing disables ranges: no `max_ranges 0` / chunked transfer games.
    assert "max_ranges" not in text


# --- P36.19 strict response layer (UXK0-3, K0 §4.8, SIG-UI-096, ADR-223) -----

SECURITY_CONF = WEB_DIR / "sig-security.conf"
LEGACY_CONF = WEB_DIR / "nginx-legacy.conf"

SIG_CSP_UNIFORM = (
    "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; script-src-attr 'none'; style-src-attr 'none'"
)
SIG_CSP_SVG = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
SIG_PP_DENY = (
    "geolocation=(), camera=(), microphone=(), payment=(), usb=(), "
    "interest-cohort=(), browsing-topics=()"
)
SIG_PP_MAP = (
    "geolocation=(self), camera=(), microphone=(), payment=(), usb=(), "
    "interest-cohort=(), browsing-topics=()"
)


def _location_bodies(text: str) -> list[str]:
    """Every `location … { … }` block body (brace-matched — the generated
    fragments' error_page lines nest braces inside the block)."""
    out: list[str] = []
    for m in re.finditer(r"location\s+[^\n{]+\{", text):
        depth = 1
        i = m.end()
        while i < len(text) and depth:
            depth += text[i] == "{"
            depth -= text[i] == "}"
            i += 1
        out.append(text[m.end() : i - 1])
    return out


def test_sig_security_conf_carries_the_strict_layer_verbatim() -> None:
    text = SECURITY_CONF.read_text(encoding="utf-8")
    # HSTS — two-year max-age, subdomains in scope; `preload` is deliberately
    # absent (the browser preload-list submission is an operator decision the
    # launch row owns — ADR-223).
    assert (
        'add_header Strict-Transport-Security "max-age=63072000; includeSubDomains" always;' in text
    )
    # The policy values come from the $sig_csp / $sig_permissions_policy maps —
    # interpolated, so the standalone-.svg and /map/ exceptions follow the
    # request under every tree (/r/, /s/, the latest view) without a dedicated
    # location that could drift.
    assert 'add_header Content-Security-Policy "$sig_csp" always;' in text
    assert 'add_header Permissions-Policy "$sig_permissions_policy" always;' in text
    assert 'add_header X-Content-Type-Options "nosniff" always;' in text
    # The fragment itself never names a posture value — the maps own those.
    assert "unsafe" not in text
    # `always` on every directive — errors carry the layer too (the same
    # guarantee §6.3 makes for the provenance pair).
    for ln in text.splitlines():
        if ln.strip().startswith("add_header"):
            assert ln.rstrip().endswith("always;"), ln


@pytest.mark.parametrize("conf", [NGINX_CONF, LEGACY_CONF], ids=["release", "legacy"])
def test_nginx_templates_carry_the_response_policy_maps(conf: Path) -> None:
    text = conf.read_text(encoding="utf-8")
    # The two maps exist at http scope; the values are K0 §4.8 verbatim.
    assert re.search(r"map\s+\$uri\s+\$sig_csp\s*\{", text)
    assert re.search(r"map\s+\$uri\s+\$sig_permissions_policy\s*\{", text)
    # Standalone .svg responses get the dedicated figure policy — scriptless
    # sandboxed documents whose OWN <style> elements and data: rasters
    # still render ('unsafe-inline' exists ONLY in this map value — never
    # on the uniform policy, never on a page).
    assert f'"{SIG_CSP_SVG}"' in text
    assert f'"{SIG_CSP_UNIFORM}"' in text
    assert f'"{SIG_PP_DENY}"' in text
    assert f'"{SIG_PP_MAP}"' in text
    # /map/ is the sole geolocation=(self) route; everything else denies.
    assert re.search(r'~\^/map\(/\|\$\)\s+"' + re.escape(SIG_PP_MAP), text)
    # The uniform page policy names NO 'unsafe-*' source and no script-src /
    # default-src — the per-page hashes live in the emitted <meta> (the
    # header only carries meta-inexpressible + hash-independent guards).
    uniform_block = re.search(r"map\s+\$uri\s+\$sig_csp\s*\{(.*?)\}", text, re.S)
    assert uniform_block is not None
    assert "unsafe-inline" not in uniform_block.group(1).replace(SIG_CSP_SVG, "")
    assert "unsafe-eval" not in uniform_block.group(1)
    assert "default-src" not in uniform_block.group(1).replace(SIG_CSP_SVG, "")
    assert "script-src 'self'" not in uniform_block.group(1)


def _server_body(text: str) -> str:
    """The `server { … }` block body, brace-matched."""
    m = re.search(r"server\s*\{", text)
    assert m is not None, "no server block"
    depth = 1
    i = m.end()
    while i < len(text) and depth:
        depth += text[i] == "{"
        depth -= text[i] == "}"
        i += 1
    return text[m.end() : i - 1]


@pytest.mark.parametrize("conf", [NGINX_CONF, LEGACY_CONF], ids=["release", "legacy"])
def test_every_add_header_location_includes_the_security_layer(conf: Path) -> None:
    text = conf.read_text(encoding="utf-8")
    server = _server_body(text)
    # Server scope carries the include — the locations that declare no
    # add_header of their own inherit the strict layer from it. (Strip the
    # location blocks first so a location-level include can't fake it.)
    outside_locations = server
    for body in _location_bodies(server):
        outside_locations = outside_locations.replace(body, "", 1)
    assert "include /etc/nginx/sig-security.conf;" in outside_locations
    # Every location that declares an add_header ALSO includes the fragment
    # — nginx drops the server-level set there, the same rule
    # sig-headers.conf exists for.
    for body in _location_bodies(server):
        if "add_header" in body:
            assert "include /etc/nginx/sig-security.conf;" in body, body[:200]
    # nosniff has exactly one source — the fragment. A location declaring
    # its own would send the header twice.
    for body in _location_bodies(server):
        assert "X-Content-Type-Options" not in body


def test_the_security_fragment_is_copied_not_rendered() -> None:
    # sig-security.conf is a COMMITTED static fragment (its $sig_csp /
    # $sig_permissions_policy interpolations are nginx variables, never
    # envsubst names) — copied at a real path, not rendered like the
    # provenance-pair template.
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert "COPY ops/web/sig-security.conf /etc/nginx/sig-security.conf" in dockerfile
    entrypoint = (WEB_DIR / "sig-conf-entrypoint.sh").read_text(encoding="utf-8")
    assert "sig_csp" not in entrypoint and "sig_permissions" not in entrypoint


# --- the image is a real compile, not the incompatible Alpine package ----------


def test_dockerfile_compiles_brotli_against_the_runtime_nginx() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    # Runtime base IS the version the modules are built against — never the
    # ABI-mismatched Alpine package.
    assert "FROM nginx:1.27.5-alpine" in text
    assert "NGINX_VERSION=1.27.5" in text
    # Never the ABI-mismatched Alpine package (a comment may name it; no apk add).
    assert not re.search(r"apk\s+add[^\n]*nginx-mod-http-brotli", text)
    assert "--with-compat --add-dynamic-module=" in text
    assert 'make -j"$(nproc)" modules' in text or "make -j$(nproc) modules" in text
    # Every downloaded source is sha256-verified before use.
    for var in ("NGINX_SHA256", "NGX_BROTLI_SHA256", "BROTLI_SHA256"):
        assert re.search(rf"{var}=[0-9a-f]{{64}}", text), var
    assert text.count("sha256sum -c") >= 3
    # The submodule tarball is laid in by hand (GitHub archives drop gitlinks).
    assert "deps/brotli" in text
    # Both modules land where nginx.conf's load_module lines point.
    assert "ngx_http_brotli_filter_module.so" in text
    assert "ngx_http_brotli_static_module.so" in text
    # P35.54: nginx.conf is now the envsubst template — shipped as a
    # template the custom entrypoint renders (never through the stock
    # 20-envsubst glob), with the legacy config + headers include +
    # entrypoint alongside.
    assert "COPY ops/web/nginx.conf /etc/nginx/sig-release.conf.template" in text
    assert "COPY ops/web/sig-headers.conf /etc/nginx/sig-headers.conf.template" in text
    assert "COPY ops/web/nginx-legacy.conf /etc/nginx/sig-legacy.conf" in text
    assert "COPY ops/web/sig-conf-entrypoint.sh /docker-entrypoint.d/40-sig-conf.sh" in text


# --- the deploy path is digest-pinned and reproduces the live shape ------------


def test_web_sh_check_plans_the_repo_owned_deploy() -> None:
    proc = subprocess.run(
        ["bash", str(WEB_SH), "--check", "service"],
        capture_output=True,
        text=True,
        check=False,
        env={**_no_adc_env(), "SIG_GCP_PROJECT": "sig-test-project"},
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    plan = proc.stdout
    # Live-read first (the ticket's contract), then the reproduced shape.
    assert "run services describe sig-web" in plan
    deploy = [ln for ln in plan.splitlines() if "run deploy sig-web" in ln]
    assert deploy, plan
    for ln in deploy:
        assert "--image" in ln and "@sha256:" in ln  # pinned digest (ADR-111)
        assert ":latest" not in ln
        assert "type=cloud-storage,bucket=sig-test-project-sig-web" in ln
        assert "mount-path=/mnt/sig-web" in ln
        assert "--allow-unauthenticated" in ln
        assert "--ingress all" in ln


def test_web_sh_never_names_latest_or_an_untagged_image() -> None:
    text = WEB_SH.read_text(encoding="utf-8")
    assert not re.search(r"--image\s+\S*:latest", text)
    assert "pin_image_digest" in text


# --- real lint + range-serve test when a Docker daemon is present ---------------


@requires_docker
def test_sig_web_image_builds_lints_and_serves_byte_ranges(tmp_path: Path) -> None:
    """docker build + `nginx -t` + a real byte-range GET against a fixture site."""
    tag = "sig-web:test-p3115"
    build = subprocess.run(
        ["docker", "build", "-f", "ops/web/Dockerfile", "-t", tag, "."],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert build.returncode == 0, build.stderr[-3000:]

    lint = subprocess.run(
        ["docker", "run", "--rm", tag, "nginx", "-t"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert lint.returncode == 0, lint.stderr
    assert "syntax is ok" in lint.stderr and "test is successful" in lint.stderr

    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>sig</h1>", encoding="utf-8")
    # > gzip_min_length/brotli_min_length so the response actually compresses.
    (site / "data.json").write_text(
        json.dumps({"sites": [{"id": i, "label": f"site-{i}"} for i in range(50)]}),
        encoding="utf-8",
    )
    payload = bytes(range(256)) * 64  # 16 KiB of addressable bytes
    tiles = site / "tiles"
    tiles.mkdir()
    (tiles / "sig_graph-sites.pmtiles").write_bytes(payload)
    # sig.map-tiles/2 (ADR-156): the content-hashed name is immutable-cacheable.
    (tiles / "sig_graph-sites.0123abcd.pmtiles").write_bytes(payload)
    (tiles / "index.json").write_text('{"archives": []}', encoding="utf-8")

    name = "sig-web-test-p3115"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
    try:
        up = subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                name,
                "-p",
                "18080:8080",
                "-v",
                f"{site}:/mnt/sig-web:ro",
                tag,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert up.returncode == 0, up.stderr
        import time

        deadline = time.time() + 15
        body = None
        while time.time() < deadline:
            r = subprocess.run(
                [
                    "curl",
                    "-fsS",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "http://localhost:18080/",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if r.stdout == "200":
                body = "up"
                break
            time.sleep(0.4)
        assert body == "up", "nginx did not come up"

        def get(url: str, *extra: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["curl", "-sS", "-D", "-", "-o", "/dev/null", *extra, url],
                capture_output=True,
                text=True,
                check=False,
            )

        headers = get("http://localhost:18080/tiles/sig_graph-sites.pmtiles").stdout
        assert "application/vnd.pmtiles" in headers
        assert "accept-ranges: bytes" in headers.lower()
        # P35.52/D12: a content-hashed archive serves immutable; the index and
        # any un-hashed name still revalidate.
        hashed = get("http://localhost:18080/tiles/sig_graph-sites.0123abcd.pmtiles").stdout
        assert "immutable" in hashed.lower()
        assert "max-age=31536000" in hashed
        idx = get("http://localhost:18080/tiles/index.json").stdout
        assert "max-age=300" in idx
        ranged = get(
            "http://localhost:18080/tiles/sig_graph-sites.pmtiles",
            "-r",
            "100-199",
        )
        assert "206" in ranged.stdout.splitlines()[0]
        # No recompression of the archive.
        compressed = get(
            "http://localhost:18080/tiles/sig_graph-sites.pmtiles",
            "-H",
            "Accept-Encoding: gzip, br",
        )
        assert "content-encoding" not in compressed.stdout.lower()
        # JSON is compressed for a client that asks.
        jz = get("http://localhost:18080/data.json", "-H", "Accept-Encoding: gzip")
        assert "content-encoding: gzip" in jz.stdout.lower()
        jbr = get("http://localhost:18080/data.json", "-H", "Accept-Encoding: br")
        assert "content-encoding: br" in jbr.stdout.lower()
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def _build_sig_web(tag: str) -> None:
    build = subprocess.run(
        ["docker", "build", "-f", "ops/web/Dockerfile", "-t", tag, "."],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert build.returncode == 0, build.stderr[-3000:]


def _release_trees(rel: Path, pub: str) -> tuple[Path, Path]:
    """A minimal release bucket: generation 1 promoting `pub`. Returns its
    latest-view and record trees."""
    conf = rel / "registry" / "conf" / "1"
    conf.mkdir(parents=True)
    (conf / "promoted.map").write_text(f"{pub} 1;\n", encoding="utf-8")
    for name in ("withdrawn.conf", "selectors.conf", "labels.conf"):
        (conf / name).write_text("# empty\n", encoding="utf-8")
    latest = rel / "staged" / "v" / pub
    record = rel / "staged" / "r" / pub
    for tree in (latest, record):
        tree.mkdir(parents=True)
    return latest, record


@contextlib.contextmanager
def _serving_release(tag: str, rel: Path, pub: str, *, staging: str = "0") -> Iterator[str]:
    """The image serving `rel` with the release env; yields its base URL once
    `/data.json` answers."""
    env = {
        "SIG_CONF_GEN": "1",
        "SIG_LATEST_PUB": pub,
        "SIG_LATEST_LABEL": "sig-test",
        "SIG_STAGING": staging,
    }
    container = subprocess.run(
        ["docker", "run", "-d", "--rm", "-p", "127.0.0.1::8080"]
        + [arg for k, v in env.items() for arg in ("-e", f"{k}={v}")]
        + ["-v", f"{rel}:/mnt/rel:ro", tag],
        capture_output=True,
        text=True,
        check=False,
    )
    assert container.returncode == 0, container.stderr
    cid = container.stdout.strip()
    try:
        port = subprocess.run(
            ["docker", "port", cid, "8080/tcp"], capture_output=True, text=True, check=True
        ).stdout.split(":")[-1]
        base = f"http://127.0.0.1:{port.strip()}"
        deadline = time.time() + 20
        while True:
            try:
                with urllib.request.urlopen(f"{base}/data.json", timeout=10):
                    break
            except OSError:
                assert time.time() < deadline, "nginx did not come up"
                time.sleep(0.3)
        yield base
    finally:
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False)


@requires_docker
def test_release_template_compresses_on_the_fly_and_ignores_siblings(tmp_path: Path) -> None:
    """The release template over a fixture release tree: a client that accepts
    gzip or br gets the object's own bytes compressed by the filters, never a
    `.gz`/`.br` neighbour's (the decoys below would be served by `*_static on`).
    A `*.runs.jsonl.gz` download, requested by its full name, is served as the
    stored bytes whatever the client accepts."""
    tag = "sig-web:test-static-probes"
    _build_sig_web(tag)

    pub = "p-" + "a" * 64
    latest, record = _release_trees(tmp_path / "rel", pub)
    body = json.dumps({"sites": [{"id": i, "label": f"site-{i}"} for i in range(200)]}).encode()
    for tree in (latest, record):
        (tree / "data.json").write_bytes(body)
        (tree / "data.json.gz").write_bytes(gzip.compress(b"decoy"))
        (tree / "data.json.br").write_bytes(b"decoy")
    runs = gzip.compress(b'{"run": 1}\n' * 500)
    download = "artifact/web/dossier_sources/usa.runs.jsonl.gz"
    (latest / download).parent.mkdir(parents=True)
    (latest / download).write_bytes(runs)

    with _serving_release(tag, tmp_path / "rel", pub) as base:

        def get(path: str, accept: str | None) -> tuple[str | None, bytes]:
            request = urllib.request.Request(base + path)
            if accept:
                request.add_header("Accept-Encoding", accept)
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.headers.get("Content-Encoding"), response.read()

        for path in ("/data.json", f"/r/{pub}/data.json"):
            assert get(path, None) == (None, body)
            encoding, gz = get(path, "gzip")
            assert encoding == "gzip" and gzip.decompress(gz) == body, path
            encoding, br = get(path, "br")
            assert encoding == "br" and br != b"decoy" and len(br) < len(body), path

        for accept in (None, "gzip", "br", "gzip, br"):
            request = urllib.request.Request(f"{base}/{download}")
            if accept:
                request.add_header("Accept-Encoding", accept)
            with urllib.request.urlopen(request, timeout=10) as response:
                assert response.status == 200
                assert response.headers["Content-Type"] == "application/octet-stream"
                assert response.headers["Content-Encoding"] is None, accept
                assert response.headers["Content-Length"] == str(len(runs))
                assert response.headers["ETag"]
                assert response.read() == runs, accept


@requires_docker
def test_release_template_limits_page_loads_per_client_address(tmp_path: Path) -> None:
    """One address gets 1 + 60 page loads at once, then 429 with Retry-After.
    Other addresses, data files and staging origins are unaffected, and an
    invented leading X-Forwarded-For entry doesn't buy a fresh allowance."""
    tag = "sig-web:test-page-limit"
    _build_sig_web(tag)
    pub = "p-" + "b" * 64
    latest, _ = _release_trees(tmp_path / "rel", pub)
    (latest / "place").mkdir()
    (latest / "place" / "index.html").write_text("<p>place</p>", encoding="utf-8")
    (latest / "data.json").write_text("{}", encoding="utf-8")
    (tmp_path / "rel/registry/conf/1/withdrawn.conf").write_text(
        "location = /gone/ { error_page 410 /conf/tombstone/gone.html; return 410; }\n",
        encoding="utf-8",
    )
    tombstones = tmp_path / "rel/staged/conf/tombstone"
    tombstones.mkdir(parents=True)
    (tombstones / "gone.html").write_text("<p>withdrawn</p>", encoding="utf-8")
    lb = "203.0.113.9"

    def status(base: str, path: str, forwarded: str) -> tuple[int, Message, bytes]:
        request = urllib.request.Request(base + path, headers={"X-Forwarded-For": forwarded})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    with _serving_release(tag, tmp_path / "rel", pub) as base:
        busy = f"198.51.100.7, {lb}"
        codes = [status(base, "/place/", busy)[0] for _ in range(70)]
        # The bucket drains one page every two seconds, so a slow runner may
        # fit a few more than 61 in; it can never fit fewer.
        assert codes[:61] == [200] * 61
        assert 429 in codes[61:]

        # Refused whatever the page URL looks like, including one that is missing.
        for path in ("/place/", "/place/index.html", "/place", "/nope/"):
            code, headers, text = status(base, path, busy)
            assert code == 429, path
            assert headers["Retry-After"] == "60"
            assert headers["Cache-Control"] == "no-store"
            assert headers["Content-Type"].startswith("text/plain"), path
            assert headers["X-SIG-Release"] and headers["Strict-Transport-Security"]
            assert b"wait a minute" in text

        # A withdrawn page still says so.
        assert status(base, "/gone/", busy)[::2] == (410, b"<p>withdrawn</p>")
        # A client-supplied entry further left is not the client.
        assert status(base, "/place/", f"192.0.2.55, {busy}")[0] == 429
        # Data files don't count and aren't refused.
        assert {status(base, "/data.json", busy)[0] for _ in range(80)} == {200}
        # Someone else, on IPv4, IPv6 or straight to the service, is unaffected.
        for other in (f"198.51.100.8, {lb}", f"2001:db8::7, {lb}", "198.51.100.9"):
            assert status(base, "/place/", other)[0] == 200, other

    with _serving_release(tag, tmp_path / "rel", pub, staging="1") as base:
        assert {status(base, "/place/", busy)[0] for _ in range(80)} == {200}
