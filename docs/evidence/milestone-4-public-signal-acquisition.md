# Milestone 4 Public-Signal Acquisition Evidence

## Scope and source status

This milestone implements only local, typed acquisition contracts. SEC EDGAR, Benzinga, issuer
IR RSS/Atom, wire discovery, government, House, and Senate adapters are disabled by default and
make no source, browser, account, credential, or network call. Their names are replaceable adapter
identities, not evidence of permission, entitlement, coverage, or successful acquisition.

No real documents, market data, disclosures, estimates, provider responses, or account data are in
the repository. Tests use synthetic bytes and synthetic timestamps only.

## Retention and provenance

`PublicDocumentEnvelope` retains exact raw bytes only when its immutable retention mode permits
them. Metadata-only captures retain the inert source reference, SHA-256 content identity, byte
length, content type, acquisition metadata, timestamps, quality, and retention-terms version but
discard the bytes. Permitted retained bytes flow only to the existing content-addressed byte store;
the append-only JSONL metadata log deliberately never serializes raw payload bytes.

Retention, source attribution, permitted hosts, MIME/size limits, and evidence state come from a
closed, immutable source-policy set rather than caller-supplied source terms. There is no external
entitlement or permission evidence in this repository: every named external-source policy is
metadata-only and disabled, and unknown policy identifiers fail closed. The only exact-byte policy
is explicitly synthetic-fixture-only and exists solely for local regression evidence; it makes no
claim about an external source or permission.

Every document, calendar entry, estimate revision, release family, and disclosure records explicit
source/local knowledge facts. Historical estimate, calendar, and disclosure access returns every
version visible under the five cutoffs. Calendar-event, transaction, disclosure, and
filing-acceptance timestamps have distinct typed roles and retain quality plus original text/timezone
evidence even when retained only on a document timeline; local processing, first-seen, or alert
facts cannot substitute for them. Calendar and disclosure revisions retain stable record, lineage,
and version identities. Point-in-time selection
fails closed with explicit retained conflict evidence for a missing predecessor, cycle, branch, or
duplicate version instead of silently selecting a current record. A reused raw-artifact identity is
validated as one complete immutable reference across document envelopes and every nested estimate
provenance reference, including provenance-only artifacts, both during append and JSONL reopen.
Release-family membership is append-only: a singleton remains standalone until a distinct document
with the same exact SHA-256 content is retained, then one atomic capture appends immutable
memberships for both documents under a deterministic exact-content family ID unless an explicitly
supplied family already governs those bytes. This is an exact-content deduplication family, never a
claim of independent corroboration or external truth. A competing family ID for the same bytes, or
a reopened duplicate-content document set without complete family membership, is rejected.
Scheduled events, filing acceptance, transaction dates, and disclosure dates cannot establish
public availability.

## Boundary controls

The external boundary uses strict Pydantic models and explicit conversion to frozen, slotted
standard-library domain dataclasses. The domain envelope independently verifies the closed policy:
the complete request-to-final route, redirect count, allowed MIME type, byte limit, content
identity, and source attribution must all agree, so direct construction cannot bypass adapter
checks. Synthetic HTTP-response conversion rejects non-HTTPS or off-allowlist redirects, redirect
loops, URI user information, unacceptable MIME types, excessive bytes, and non-2xx responses.
Issuer-feed parsing uses `defusedxml` with an explicit byte cap; there is no fetcher. JSONL records
use a handled schema version, reject unknown fields, and frame each logical capture with a canonical
start/commit count and digest; reopen rejects a newline-terminated but uncommitted capture. Each
local append takes a fail-closed exclusive local-filesystem lock, reloads the committed log while
holding it, and writes the complete frame before releasing it, so independent writers cannot
interleave start, entry, and commit lines. The log file and its containing directory are both
fsynced on creation and each append; unavailable directory-sync support or a live/stale lock is an
explicit local failure, never a best-effort append. Estimate records carry a distinct observed
metadata identity, so repeated revision identities, including byte-identical observations, remain
retained and reopen as the same explicit unresolved conflict rather than being deduplicated. The
deterministic bounded retry-time calculation records retry timing but does not schedule or retry
work.

The acquisition batch and use case contain no recommendation, approval, order, broker, or
execution type or operation. Public content remains inert evidence only.
