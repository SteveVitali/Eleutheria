# ADR-267 — A per-address page limit on the public site (`sig-web`), in nginx

- Date: 2027-01-02
- Status: accepted (engineering: an nginx rule, two release tools that wait when refused, and tests. This change
  deploys nothing; the roll is a separate step)
- Ticket: none. From the GCP cost audit, like the list-call change in #628
- Base: `main` (`da38a404`)
- Authority: the operator, 2027-01-02, in the GCP cost-audit session. Asked "Should I limit how fast any single address
  can load Eleutheria pages? It costs nothing to run, and I'd set the limit well above normal reading speed. The site
  openly invites crawlers, and this would slow the fast ones too", the operator answered yes (07:52Z). Quoted for
  context; it is not a gate row
- Relates: D-K3-6 (no Cloud Armor; unchanged), SIG-UI-037 (the public record is meant to be crawled and archived),
  P36.13 (the read API's per-client limiter, whose client-address rule this copies), ADR-220 (the release template)

## Context

`sig-web` serves pages from a gcsfuse mount of the release bucket, so each page load costs billed `ListObjects` calls.

At about 22:00Z on 2026-12-31 the site went from about 2,900 to about 17,500 requests an hour and stayed there:
411,668 requests and 1.11 million list calls on 2027-01-01, about $5.50 that day. Most of it is one scraper that uses
two addresses at a time and changes them, so blocking addresses would not hold.

Seven ten-minute samples of Cloud Run's request log (10,182 requests; no scripts or map tiles among them):

| Sample (UTC) | Requests | Addresses | Busiest addresses, pages a minute | Next busiest |
|---|---|---|---|---|
| 12-29 15:00 | 380 | 101 | 25.2 (declared crawler) | 0.4 |
| 12-30 18:00 | 365 | 85 | 25.2 (declared crawler) | 0.4 |
| 12-31 02:00 | 355 | 81 | 25.2 (declared crawler) | 0.4 |
| 12-31 17:00 | 469 | 181 | 25.2 (declared crawler) | 0.5 |
| 01-01 04:00 | 2,873 | 243 | 123.6, 92.0 (scraper), 25.2 (declared crawler) | 0.8 |
| 01-01 19:00 | 2,831 | 197 | 111.7, 100.8 (scraper), 25.2 (declared crawler) | 1.8 |
| 01-02 05:00 | 2,909 | 230 | 146.8, 74.7 (scraper), 25.2 (declared crawler) | 1.9 |

The declared crawler sends its ten minutes' worth in short bursts, so it meets the limit although its average is below it.

## Decision

**1. The limit.** One address may load 30 pages a minute, with 60 more allowed at once. Over that it gets `429` with
`Retry-After: 60` and a short explanation. nginx refuses before it looks for the file, so a refusal costs no bucket call.

Replayed over the samples, this refuses 56–57% of page loads since the jump and 38–50% before it, always from the
scraper's two addresses and the declared crawler, and never from anyone else.

**2. Only pages count.** A URL counts if it ends in `/` or `.html`, or has no extension. Data files, tiles, scripts,
images, feeds and downloads never count and are never refused: one map or search page loads many of them.

**3. Withdrawn pages are exempt.** A withdrawn page answers 410 to everyone, including an address over its limit.
Staging origins (`SIG_STAGING=1`) are not limited.

**4. The client is the second-from-right `X-Forwarded-For` entry,** which the load balancer writes. Entries further left
are the client's own claim. The network peer is useless here: it is Cloud Run's proxy, the same for every visitor.

**5. No exemption by header or user agent.** A scraper could copy one. Our own tools wait instead: `release_verify`'s
fetcher and `axe_scan.mjs` honour `Retry-After`, and a refusal that persists fails the check. It never passes.

## Consequences

- **Shared addresses.** A school, library or newsroom behind one address shares one allowance. Thirty people opening a
  page at the same moment are fine, and so are thirty people reading one page a minute each. Thirty people reading two
  pages a minute each would be refused after about two minutes, until they slow down.
- **Crawlers and archives.** One address can still fetch about 43,000 pages a day.
- **The limit is per instance,** and `sig-web` runs one or two. With two, an address can get up to twice the rate.
- **A scraper can spread over more addresses.** This caps what each one gets; it does not stop a determined one.
- **The `run.app` address can be used to get around it,** because there the client writes more of the header. The
  read API's limiter has the same property.
- **Release checks on the public site take longer.** The 200-route link crawl (V5, P mode) needs about 5 minutes more.
  `post_cutover_probe` and `transparency_acceptance` stay under the limit or don't fetch pages, and the withdrawn-alias
  probe reads 410s, which are exempt.

## Alternatives considered

- **Cloud Armor.** A fixed monthly fee plus a charge per request, and D-K3-6 rules it out for now.
- **Blocking the scraper's addresses.** It changes them every few hours.
- **60 pages a minute.** Refuses 34–36% of page loads instead of 56–57%, and helps no visitor in the samples.
- **`robots.txt`.** The scraper presents itself as a browser, so there is no reason to expect it to obey. The file's
  invitation to crawl stays as it is.

## Revisit trigger

- A reader, library, newsroom or archive reports being refused.
- Refusals reach addresses that load fewer than 30 pages a minute, or more than a handful of addresses a day.
- The site stops paying per page load (for example, pages served from a CDN or from the image).
- D-K3-6 is reopened.
