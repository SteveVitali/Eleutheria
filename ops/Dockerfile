# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
#
# The SIG read-API + export image (P24.1 / DEPLOY.1 / GL-DEPLOY-01, ADR-075). Built
# + pushed to Artifact Registry by `sig-ops deploy --target gcp`, run on Cloud Run
# (sig-api min-instances 1 — applied 2026-09-25 after the measured cold-start harm;
# the other jobs on this image scale to zero) with managed TLS. Contains NO
# secret: the PG password + API env are injected from Secret Manager at deploy
# time (HG-09).
#
# The same image backs the `sig-exports build` export job (ops/gcp/export.sh), so
# it carries the tile renderer: a **pinned** tippecanoe built from a
# sha256-verified source tarball (ADR-R9-TILES). `sig-exports` falls back to its
# pure-Python z0–z14 encoder when tippecanoe is absent (CI + local builds), so
# nothing downstream depends on the binary existing.

# --- tippecanoe build stage (pinned source, checksum-verified) -----------------
FROM python:3.12-slim AS tippecanoe-build

# tippecanoe 2.79.0 — https://github.com/felt/tippecanoe (tag tarball).
# To bump: update the tag + the tarball sha256 (`curl -fsSL <url> | sha256sum`).
ARG TIPPECANOE_VERSION=2.79.0
ARG TIPPECANOE_SHA256=b0fd9df49b6efc988288ea48774822c6de19eb48428017f27ee0b3b01d44f05d

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl libsqlite3-dev zlib1g-dev \
 && curl -fsSL \
      "https://github.com/felt/tippecanoe/archive/refs/tags/${TIPPECANOE_VERSION}.tar.gz" \
      -o /tmp/tippecanoe.tar.gz \
 && echo "${TIPPECANOE_SHA256}  /tmp/tippecanoe.tar.gz" | sha256sum -c - \
 && tar -xzf /tmp/tippecanoe.tar.gz -C /tmp \
 && make -C "/tmp/tippecanoe-${TIPPECANOE_VERSION}" -j"$(nproc)" tippecanoe \
 && install -Dm0755 "/tmp/tippecanoe-${TIPPECANOE_VERSION}/tippecanoe" \
      /usr/local/bin/tippecanoe \
 && rm -rf "/tmp/tippecanoe-${TIPPECANOE_VERSION}" /tmp/tippecanoe.tar.gz \
 && apt-get purge -y --auto-remove build-essential libsqlite3-dev zlib1g-dev curl \
 && rm -rf /var/lib/apt/lists/*

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_SYSTEM_PYTHON=1

WORKDIR /app

# The uv workspace metadata + sources (built context = repo root). uv resolves
# the workspace from the root pyproject, which declares every member in
# [tool.uv.workspace].members — so each member directory must exist even though
# only sig-api's transitive closure is installed (P24.1 gap-closure, ADR-075).
COPY pyproject.toml uv.lock pylock.toml ./
COPY ontology ./ontology
COPY db ./db
COPY connectors ./connectors
COPY parsing ./parsing
COPY resolution ./resolution
COPY reconcile ./reconcile
COPY inference ./inference
COPY tasks ./tasks
COPY api ./api
COPY exports ./exports
COPY orchestration ./orchestration
COPY policy ./policy
COPY ops ./ops
COPY evidence ./evidence
# P35.23 (SIG-CONF-008): the real-data regression corpus rides the image —
# the scheduled sig-rdc-probe job runs `sig-ops rdc scheduled --corpus
# /app/tests/rdc/data` (ops/rdc_probe.toml), so the image digest pins the
# exact corpus manifest + committed member bytes each run evaluates.
COPY tests/rdc ./tests/rdc

# P37.15 (BL-025 canary part, SIG-PARSE-007/008): the sealed parser-canary
# corpus rides the image — the scheduled sig-parser-canary job runs
# `sig-ops parser-canary scheduled --corpus /app/tests/parser_canary`
# (ops/parser_canary.toml), so the image digest pins the exact family
# registry + committed samples each run replays.
COPY tests/parser_canary ./tests/parser_canary

# D-P37.68d-3: the static figure kit (exports.figures, P36.27/P36.28) binds its
# vocabulary from the shared web lexicon at export time — `load_lexicon()` finds
# web/src/lib/lexicon.json by walking up from the installed source, fail-closed.
# The rest of web/ is the Astro surface and stays out of the image.
COPY web/src/lib/lexicon.json ./web/src/lib/lexicon.json

# Install uv and the read-API package (+ its transitive workspace deps) into the
# system env. Installing ./api pulls sig-reconcile/-inference/-policy/-evidence/
# -db/-resolution/-exports from the local workspace. ./connectors is installed
# too (P25.5): the same image backs `sig-connectors run` Cloud Run jobs (the
# MuckRock Cloudflare WAF challenges local/residential egress but answers GCP
# datacenter egress — probe 2026-09-15), so the live connector path runs in
# cloud. ./ops joins it (P26.1 / OPS.2): the scheduled `sig-probe` +
# `sig-ingest-<source>` Cloud Run jobs run `sig-ops probe-hosted` /
# `sig-ops scheduled-ingest`, which wraps the same gated `connectors.runner`
# path and appends the WORM run rows to gs://…-sig-restricted/ops/. Secret
# values still arrive only from Secret Manager env vars (HG-09).
#
# P31.2: the install is CONSTRAINED to the committed uv.lock (exported as a
# constraints file), so an image build is reproducible and a new upstream release
# cannot break it. Observed 2026-09-24: an unconstrained resolve picked
# sqlalchemy 2.1.0, whose sdist uv refuses (duplicate normalized extra), and the
# build failed; the lock pins 2.0.52.
# P34.40: uv itself is pinned to pyproject.toml's [tool.uv] required-version —
# an unpinned `pip install uv` now fails outright on the version check.
RUN pip install --no-cache-dir "uv==0.12.6" \
 && uv export --frozen --no-emit-workspace --no-hashes --all-packages --no-dev \
      -o /tmp/constraints.txt \
 && uv pip install --system -c /tmp/constraints.txt ./api ./connectors ./ops \
 && rm /tmp/constraints.txt

# P31.15 / ADR-R9-TILES: the pinned tippecanoe the export job renders z0–z14
# per-compartment PMTiles with. tippecanoe links libstdc++/libsqlite3/zlib —
# install the runtime libs explicitly (libstdc++ is not guaranteed in the slim
# base).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libstdc++6 libsqlite3-0 zlib1g \
 && rm -rf /var/lib/apt/lists/*

# P35.19 / JUR-02b (K4 §4.4): the DuckDB `spatial` extension is BUNDLED at
# image build — the placement engine's strict `LOAD spatial` never falls back
# to a runtime INSTALL. The fetched extension matches the lock-pinned DuckDB
# (uv.lock), so the provisioned version is the pinned version.
RUN python -c "import duckdb; duckdb.connect().execute('INSTALL spatial')"
COPY --from=tippecanoe-build /usr/local/bin/tippecanoe /usr/local/bin/tippecanoe

# Cloud Run provides $PORT; bind the read API there. When SIG_CLOUDSQL_CONNECTION
# is set (the Cloud SQL socket instance connection name), assemble the PgReadStore
# DSN at runtime from the parts — the PG password arrives from Secret Manager as
# $SIG_PG_PASSWORD and is NEVER stored in the deploy config or image (HG-09). The
# public API SET ROLEs to $SIG_API_ROLE (default sig_read_public) so RLS serves
# only tier-0 rows. With no Cloud SQL connection the demo store is served (local).
#
# P34.40 / ACT-17: the release registry mount. When a read-only gcsfuse mount
# (or any directory) exists at $SIG_RELEASE_REGISTRY (default
# /mnt/rel/registry — the path G3 §4.3 records), the serve command gains
# `--release-registry <dir>` and the /v1/releases/<pub>/compartments/<comp>/search
# surface reads the staged per-compartment FTS5 indexes (P32.14). No mount ⇒
# no flag ⇒ the registry-less posture is byte-identical to today. The mount
# itself is engineered here but NOT rolled in this ticket (the registry's
# bucket is P35.53's; the roll is P34.46/P35.57's).
ENV SIG_API_HOST=0.0.0.0 \
    SIG_PG_USER=sig \
    SIG_PG_DB=sig \
    SIG_API_ROLE=sig_read_public

# P35.13 / SIG-REL-009 (G3 §6.3): the image names the code it was built
# from — the OCI `revision` label + `SIG_CODE_COMMIT` env the API stamps on
# /health, / and X-SIG-Code. The materialize/deploy build passes
# --build-arg from `git rev-parse HEAD`; an unset arg is the honest
# unpinned default (empty env → the header/field stays absent, never a
# placeholder), and a deploy-time env var still overrides it.
ARG SIG_CODE_COMMIT=""
LABEL org.opencontainers.image.revision="${SIG_CODE_COMMIT}"
ENV SIG_CODE_COMMIT="${SIG_CODE_COMMIT}"
EXPOSE 8080
CMD ["sh", "-c", "REG=${SIG_RELEASE_REGISTRY:-/mnt/rel/registry}; if [ -d \"$REG\" ]; then REG_FLAG=\"--release-registry $REG\"; else REG_FLAG=; fi; if [ -n \"$SIG_CLOUDSQL_CONNECTION\" ]; then exec sig-api serve --host 0.0.0.0 --port ${PORT:-8080} --dsn \"postgresql://${SIG_PG_USER}:${SIG_PG_PASSWORD}@/${SIG_PG_DB}?host=/cloudsql/${SIG_CLOUDSQL_CONNECTION}\" ${SIG_API_ROLE:+--role \"$SIG_API_ROLE\"} $REG_FLAG; else exec sig-api serve --host 0.0.0.0 --port ${PORT:-8080} $REG_FLAG; fi"]
