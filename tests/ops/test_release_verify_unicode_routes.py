# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.68d-3 (W4b): the release link crawl resolves non-ASCII dossier routes.

Three real dossier pages in the 2026-12-23 national export carry non-ASCII
slug paths (``usa/nm/doña-ana-county-35013``,
``usa/ca/la-cañada-flintridge-city-0639003``, ``usa/nm/española-city-3525170``).
A page may link them raw (UTF-8 in the href) or percent-encoded; both must
resolve to the one route the dist file ``…/doña-ana-county-35013/index.html``
maps to.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest
from ops.release_verify import _resolve_href

SLUGS = (
    "usa/nm/doña-ana-county-35013",
    "usa/ca/la-cañada-flintridge-city-0639003",
    "usa/nm/española-city-3525170",
)


@pytest.mark.parametrize("slug", SLUGS)
def test_raw_and_percent_encoded_hrefs_resolve_to_one_route(slug: str) -> None:
    pub = "p-0123abcd"
    route = f"/r/{pub}/dossier/{slug}/"
    raw = _resolve_href("/r/p-0123abcd/dossier/usa/", route)
    encoded = _resolve_href(
        "/r/p-0123abcd/dossier/usa/", f"/r/{pub}/dossier/{quote(slug, safe='/')}/"
    )
    assert raw == encoded == route
    # relative form from the parent page
    parent = "/r/p-0123abcd/dossier/" + slug.rsplit("/", 1)[0] + "/"
    leaf = slug.rsplit("/", 1)[1]
    assert _resolve_href(parent, quote(leaf) + "/") == route
