# Milestone 7 Slice 2 evidence: private Massive availability probe

Requirements: active `REQ-PROVIDER-006` and `REQ-RESEARCH-004`; `REQ-VALIDATION-002` remains active.

The provider-neutral deferred code path is separately documented in
`docs/evidence/milestone-7-real-data-validation-code.md`. The dated metadata below identifies the
initial implementation snapshot, when no complete semantic probe or acquisition had run. Later
sections append subsequent immutable-generation evidence: the post-ARCX generation completed its
same-generation probe and selection and began selected acquisition, then stopped at its first
selected ticker-events response; a later generation stopped before selection on a stale
source-contract scope identity; the next generation passed probe and selection but stopped on
pre-horizon ticker precedence; and the latest v4 process failed during its mandatory probe because
framework Python had no default TLS trust anchors, after four transport attempts with zero provider
bytes and no HTTP status, and reserved no empirical acquisition scope. None reached pre-holdout
evaluation, holdout release, or real-data LEAN validation. Date: 2026-08-20. Base:
`369e53d9c87c7a87e858c279ece28a5286f142e9`. Branch:
`milestone-7-real-data-validation`.

## Local generation-isolation contract

The Slice 2 implementation now creates one fresh UUID generation beneath `generations/` for every client/process invocation while holding one PID-bound reentrant exclusive OS lock at the external root. It never enumerates, parses, adopts, resumes, migrates, repairs, or deletes a prior generation. Startup/control write failure aborts the new generation; interrupted, ambiguous, malformed, or failed generations remain inert forever. Current-generation typed targets validate generation, request, semantic label, sequence, canonical path, and content hash bindings.

Every outer generation or operation lease owes a fresh 12.5-second monotonic startup cooldown that
begins only after acquiring the stable direct-parent OS lock; blocked time earns no credit and
nested operations do not reset it. The lease uses one non-resetting monotonic duration deadline;
equal wall timestamps grant no request permission. Restart cannot reset a prior deadline or elapsed
duration because it cannot resume that generation. Only a fully
successful current-process probe may atomically publish its typed `final-summary.json`; a failed
generation publishes no authoritative final summary. The current UUID-bound `DIRTY`/`RECEIPT`
write journal proves only current-process atomic publication; it is not a restart, legacy, or
cross-process adoption mechanism. Horizon and immutable-manifest schema 3, provider-checkpoint
schema 12, and metrics schema 8 are current-generation formats; metrics schemas 1 through 7 are
rejected before any legacy field traversal. The manifest also binds request, semantic, sequence,
target path, and content hash. The generic JSON
writer reserves `final-summary.json` and normalized aliases. This does not alter the historical
probe result below.

## Authorized scope

The user selected Massive Stocks Basic $0 for personal, educational, non-professional,
non-commercial private/local research. The authorization covered read-only REST GETs to
`api.massive.com` and private local writes under
`~/Private/ai-trading-lab-data/m7-massive`. It did not cover purchases, upgrades,
account changes, publication, alerts, journals, brokerage, execution, deployment, or Milestone 8.

`MASSIVE_API_KEY` was confirmed present without revealing it. The implementation accepts it only
from the environment and uses it only as a Bearer header. No key value was printed, logged,
persisted, hashed, placed in a URL, request ID, error, command, checkpoint, manifest, report, test,
or repository file.

## Preflight

- `main`, `HEAD`, index, and worktree were clean at the exact authorized base; local `origin/main`
  matched it.
- Initial aggregate fingerprint was
  `01c67107026aca9e6e8dd4f43535a17aef68a9d0de35667fdc83fcca9fb93a75`; worktree, index, and
  HEAD tree-content fingerprints all equaled
  `f1b1c2de48ce0eaaa8964d80585c49d8cf0fdf55f9623b66a4c4ddf56c3d3180`.
- The private root existed, was a host-writable directory outside the repository, and had no
  symlink component.
- Free disk was 16,706,281,472 bytes, above the conservative 12 GiB preflight floor implied by the
  5 GiB raw cap, two-times estimate rule, and 2 GiB reserve.

## Probe result

The versioned local calendar produced exactly 500 completed XNYS sessions from 2024-08-21 through
2026-08-19. The first live step was the unadjusted 2026-08-19 grouped-daily canary.

| Metric | Evidence |
|---|---:|
| Network attempts | 4 |
| Provider response bytes | 0 |
| Elapsed duration | 38 seconds |
| Frozen provider artifacts | 0 |
| Private artifact-manifest SHA-256 | `44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a` |
| Private probe-report SHA-256 | `9524477ea76358031bdf6b107062825ef1a4d4da90584442be78009ce1444d6e` |
| Free disk at stop | 16,810,967,040 bytes |

All four attempts failed before an HTTP status or body crossed the credential-bearing HTTPS
boundary. The global 12.5-second rate limit and bounded retry limit remained in force. No dated
membership, pagination, inactive/delisted identity, minute aggregate, split, dividend, ticker-event,
calendar-compatibility, or size-estimate provider evidence was reached.

A separate no-credential GET reached `api.massive.com` and returned an HTTP error category, which
proved general host/TLS reachability without establishing authorization. The execution environment
then denied a credential-bearing diagnostic. No further credential transmission was attempted.

## Later manual smoke evidence

Later on 2026-08-20, the user independently ran an authenticated request from macOS Terminal and
reported HTTP 200 with 500 response bytes. This user-attested smoke result establishes only that the
account, key, host, and host network can complete an authenticated request. It does not alter the
immutable artifact/report hashes above, establish entitlement breadth, validate any semantic probe
category, or provide provider-coverage, reliability, or Basic-tier-sufficiency evidence.

## Disposition

Historical repository-run outcome: credential-bearing transport/execution-environment blocker.
On 2026-08-21 one separately authorized semantic-probe generation exited 2 before transport or any
semantic category. The exact blocker was `provider control transaction failed after pending commit;
atomic probe progress was unavailable (MassiveResponseDriftError)`. Request count, response bytes,
elapsed time, artifacts, and manifest were unavailable, and no final summary was published. Free
disk was 16,324,976,640 bytes before the attempt and 16,318,226,432 bytes at stop, above the
12,884,901,888-byte required reserve.

Synthetic reproduction identified a local transaction-sequencing defect: after durably publishing
the intentional pending checkpoint, the acquisition path redundantly prepared the already-prepared
duration budget and applied the clean-checkpoint invariant to that in-process pending phase. The
adapter now reuses the durably prepared budget while retaining fresh metrics/deadline validation;
an actual-path synthetic regression proves transport, immutable raw/manifest publication, and the
clean completed checkpoint. The failed private generation remains inert and was not inspected,
adopted, resumed, repaired, or deleted. At that historical gate, authenticated transport was
smoke-proven and the local control blocker was repaired, but no semantic category had yet been
established and a complete semantic probe still required separate authorization.

This is not evidence that Massive Basic lacks the required data, and it is not evidence that a paid
tier would fix the failure. The cheapest-paid-tier remedy is **not established; do not upgrade**.
That generation's mandatory probe did not pass, so it performed no bulk acquisition, top-50
universe selection, vectorbt screening, configuration commitment, holdout release, real LEAN
validation, `MATCH`, `WATCH`, or final strategy `REJECT`.

Any next semantic-probe generation requires separate one-time authorization from the confirmed
macOS Terminal environment. No provider-plan or account change is required or authorized by this
evidence.

## Schema-12 SPY exchange-contract attempt

On 2026-09-01, one authorized empirical lifecycle ran from exact clean
`86ad90ada16300754187a67798ee98f6e8ba0ea1`. Locked Python and NuGet restore, pinned .NET
`10.0.302`, and the warnings-as-errors LEAN Release build passed before provider access. The fresh
generation made exactly four requests, retained 1,871,444 private response bytes, and stopped after
approximately 50.8 seconds while adopting the separately dated SPY benchmark detail. It published
no final summary or empirical directory and never reached bulk acquisition, pre-holdout selection,
holdout release, or real-data LEAN execution.

Safe offline validation established that the SPY record satisfied the fixed ticker, active status,
ETF type, terminal-response shape, and stable-identity format checks but did not equal the former
`XNYS` primary-exchange predicate. The generation remained permanently `DIRTY` and inert. The user
subsequently approved the narrow `ARCX` provider primary-exchange correction. SPY remains the same
benchmark-only instrument and the frozen XNYS sessions, membership universe, strategy,
configurations, ranking, costs, scientific gates, and holdout rules are unchanged. No provider tier,
account, credential, request shape, raw payload, private identity, or trading authority changed.

## Post-ARCX empirical engineering failure

One fresh empirical lifecycle ran exactly once at merged `main`
`82e5c6f1b32b5d610974b514eb63b0de8c5fdfd5`. Its locked Python and NuGet preflight, pinned .NET
`10.0.302`, and warnings-as-errors LEAN Release build passed. The schema-12 probe completed and
published its private final summary. The bounded generation made 41 requests, retained 25,115,931
private response bytes, and recorded 575,409,498 microseconds of cumulative duration before
returning the repository-safe blocker `pre-release validation failed closed` with `REJECT` and
trading disabled.

Sanitized structural evidence proves that the generation completed all 22 selection artifacts and
created only the selected-phase calendar artifact. It created no durable raw-holdout binding, no
holdout artifact, no release claim, and no terminal empirical result. Offline aggregate validation
accepted the two-page 1,765-row membership set, including 1,592 identity-eligible names and 173
fully accounted exclusions; all 20 grouped sessions passed their exact calendar and count contract,
and 1,565 non-benchmark identities had complete selection observations. The top-50 freeze therefore
completed independently of any strategy or performance value.

The first selected stable-identity-addressed ticker-events response used the same bounded provider
shape already accepted by the probe: its `results` object contained `events`, one string
stable-identity field, and two inert string metadata fields. The empirical adapter alone required
the object key set to be exactly `events`, so it rejected the provider envelope before any selected
minute, action, holdout, pre-holdout, or scientific evaluation. The narrow repair shares one strict
adapter validator for that exact four-field envelope, binds the returned stable-identity field to
the stable identity in the request, checks the inert metadata types, and retains only the validated
event timeline. Unknown, missing,
wrong-identity, malformed, or non-list event evidence still fails closed. No request, strategy,
ranking, threshold, configuration, cost, benchmark, data-selection, pre-holdout, holdout, provider
tier/account, credential, or trading rule changes.

## Post-envelope acquisition-scope engineering failure

One fresh empirical lifecycle ran exactly once at merged `main`
`95cef92bc109517b8506c2655583b94c42006d50`. Its locked local preflight and pinned LEAN Release
build passed. The current generation then passed its complete schema-12 probe in 17 bounded requests,
publishing 17 private artifacts and 2,745,980 private response bytes over 215 cumulative seconds.
It returned only the repository-safe pre-release `REJECT` with trading disabled.

Sanitized structural inspection found no selection, selected, or holdout artifact and no
current-generation durable scope record, raw-holdout binding, release claim, or terminal attempt.
The durable authority retained exactly two older failed scope records, both inert. The application
derived the reservation identity from the same horizon, topology, and still-v1 private-root source
contract as the preceding failed revision, so durable reservation rejected the collision before the
first bulk request. No selection, pre-holdout evaluation, holdout release, LEAN empirical execution,
or scientific outcome occurred.

The narrow repair advances only the application-owned private-root source-contract version already
bound into the reservation identity. An independently approved acquisition-contract revision can
therefore receive one distinct durable scope, while the same version and horizon remain permanently
non-retryable and every previous scope, failure, generation, artifact, and probe authority remains
inert. The frozen horizon/topology derivation, provider request set, ranking, selection, strategy,
configuration, cost, benchmark, pre-holdout, holdout, release, and trading rules do not change.

## Post-v2 point-in-time ticker-authority engineering failure

One fresh empirical lifecycle ran exactly once at merged `main`
`ff201d2c46852abd71a81a53704f3061d8c4c132`. Its local preflight and independent-engine build
passed. The fresh schema-12 probe passed in 17 requests with 17 private artifacts, 2,745,980 bytes,
and 215 cumulative seconds. The complete attempt made 47 requests, retained 25,117,436 private
bytes, and recorded 657,212,570 microseconds of cumulative duration before the repository-safe
pre-release `REJECT` with trading disabled.

Sanitized structural evidence shows 22 complete selection artifacts, one selected calendar
artifact, no holdout artifact or bytes, and no terminal empirical result. The first selected
ticker-events envelope was exact and structurally valid, and its returned identity exactly matched
the stable identity in the request. It contained one canonical ticker-change event strictly before
session 0 whose ticker text differed from the exact dated session-0 membership ticker. The v2
decoder treated that historical text as a veto, so the generation stopped before selected minutes,
actions, pre-holdout evaluation, holdout release, or scientific evaluation. The generation is
tombstoned and permanently inert.

The approved point-in-time rule makes the exact dated XNYS membership ticker authoritative at
session 0 for the same stable identity. Strictly earlier events remain identity-bound, structurally
validated history only. An exact-session-0 event must agree, and post-session-0 events through the
frozen horizon remain strict canonical, unique, ordered, non-no-op, stable-identity-bound
transitions. The already frozen cohort is neither replaced nor reranked. Application-owned source
contract v3 receives one scope for this repair; v1/v2 remain consumed and inert, and v3 cannot be
retried for the same horizon. No provider request, scientific rule, benchmark, cost, threshold,
configuration, holdout rule, provider tier, credential, recommendation, deployment, or trading
authority changes.

## Code-only post-probe empirical diagnostic v4 repair

After the historical failures above, the approved code repair adds a separate post-probe empirical
diagnostic contract and advances only the application-owned private-root source identity to
`m7-private-root-source-contract-v4`. Versions v1, v2, and v3 remain consumed and inert; the same
v4/equal-horizon scope cannot be retried, and no historical generation receives a diagnostic
migration or backfill.

The empirical diagnostic exposes only exact built-in string failure-class/phase/operation fields
and an exact built-in integer-or-null HTTP status from 100 through 599. It is not a probe
diagnostic and does not extend the schema-12 checkpoint phases. Internal empirical tokens are
non-authoritative and project only by identity to hardcoded literals; legacy probe output uses an
independent identity projection and preserves its schemas, literals, bytes, and semantics. Trusted
operation wrappers enter the single application `_EmpiricalFailureClosureCoordinator`, which alone
stores the raw exception and opaque operation identity. It marks the application reservation
failed, invokes the command-only durable tombstone operation, waits for durable scope failure,
generic tombstone creation, exact scope and tombstone revalidation, invokes command-only generation
abort, and only then assigns its private `CLOSED` state. No port accepts or returns closure evidence;
there is no receipt, token, vault, owner slot, closure handle, or reconstructed capability. Only
after `CLOSED` may the coordinator invoke the stateless Massive classifier with the raw exception
and operation identity. The classifier has no closure/durable authority and returns only the four
primitive fields; the coordinator destroys raw traceback/cause/context/reference state. Any
mandatory pre-`CLOSED` failure discards raw state with zero classifier calls. Classifier/output
failure after `CLOSED`, crash/restart/recomposition, and repeated closure are canonical
all-`UNKNOWN` without repeating closure. The tombstone is the only
durable failure authority; no post-probe diagnostic
sidecar, serialization, readback, migration, recovery, repair, or replacement exists.

This section records code and synthetic-test scope only. No provider request, credential access,
private-generation mutation, empirical run, holdout access, real-data LEAN run, or scientific
result occurred. The diagnostic grants no retry, recovery, adoption, provider capability,
holdout, scientific, recommendation, or trading authority. All historical request counts, bytes,
durations, outcomes, and generation facts elsewhere in this document remain unchanged.

## V4 framework-Python TLS trust-store failure

On 2026-09-03, one authorized empirical lifecycle ran exactly once from clean merged `main`
`174bf5d7df66ca75b67bae52a230a601a1f7f9b5`. Locked Python and NuGet restore, pinned .NET
`10.0.302`, and the warnings-as-errors LEAN Release build passed before provider access. The fresh
500-session horizon covered 2024-09-05 through 2026-09-02. Its mandatory probe made four bounded
transport attempts, retained zero provider bytes, received no HTTP status, and reported the
privacy-safe `transport-failure` class. The generation is tombstoned with one pending request,
zero artifacts, no final summary, and no v4 empirical acquisition-scope reservation. It reached no
bulk acquisition, selection, pre-holdout evaluation, holdout release, LEAN run, or science.

Credential-free diagnostics from the same host established DNS, TCP 443, and TLS 1.3 reachability;
the system OpenSSL trust store verified the peer certificate. The exact framework Python 3.12
`ssl.create_default_context()` contained zero CA certificates and failed the same credential-free
handshake with `CERTIFICATE_VERIFY_FAILED` because it could not find the local issuer. Loading the
host-maintained `/etc/ssl/cert.pem` produced 128 trust anchors and successfully verified the same
peer with Python TLS 1.3. The earliest root is therefore local runtime trust-store integration,
not credentials, account tier, provider data, the v4 failure-closure architecture, or science.

The narrow repair keeps the standard-library HTTPS adapter and first uses Python's default verified
context. Only when that context has no trust anchors does it load `/etc/ssl/cert.pem`; an unreadable
bundle or a still-empty context fails closed before transport. It changes no endpoint, query,
header, response contract, pacing, cap, frozen horizon, strategy, selection, holdout, LEAN, or
scientific rule. Because no empirical scope was reserved and transport trust does not alter the
acquisition/source semantics bound into that identity, source contract v4 remains current and is
not bumped merely to obtain another attempt.

## Later frozen minute-semantics evidence

A later failed schema-8 generation was identified uniquely by the supplied manifest digest. It is
tombstoned, has no final summary, and remains inert; this repair did not adopt, resume, migrate,
modify, or grant it application authority. Its ten-artifact/ten-request prefix reached the first
fixed minute sample before the dense-equality validator stopped it.

Sanitized structural inspection proved the exact mismatch was extended-hours inclusion, not a
provider capability failure and not missing regular minutes in that sample. The five local session
regular counts were 390, 390, 390, 390, and 210 (1,770 total; zero missing). The response also held
86 premarket and 75 after-hours bars, for 1,931 total. Its per-session premarket counts were
29/16/27/10/4 and after-hours counts were 25/17/15/16/2. Timestamps were valid, unique, ascending,
and minute-aligned; OHLCV values were valid; every local date belonged to the sample; the payload
was complete, count-consistent, exact-scope, and unpaginated. Each session's first regular bar began
at its local open (offset zero) and its last began one minute before the local close. The final
sampled session was the authoritative 2025-12-24 early close, whose regular interval ended at
13:00 America/New_York.

The repaired gate therefore validates returned qualifying-trade bars rather than requiring a dense
sequence. It keeps the local XNYS calendar authoritative, explicitly classifies same-session
premarket, regular, and after-hours bars, requires regular evidence in every sampled session, and
leaves absent intervals absent. It rejects timestamp, date, OHLCV, count, pagination, and scope
defects. Estimation uses the 1,770 regular-minute floor plus each sample's observed extended-hours
density, then applies ceiling arithmetic and the worst per-symbol projection to all 51 symbols.
This evidence establishes a probe-validator defect only. It does not establish a provider-tier
deficiency, authorize an upgrade, pass the complete probe, or authorize bulk work or any downstream
research stage.

## Later frozen ticker-events transaction evidence

A later failed schema-8 generation was identified uniquely by the supplied manifest digest and
inspected read-only. It is tombstoned, has no final summary, remains inert, and was not adopted,
resumed, migrated, modified, or granted application authority. Its exact completed prefix contains
14 artifacts and its sequence-29 checkpoint contains one pending transaction: the final
`ticker_events_sample` label. The checkpoint and locked accounting agree on 15 requests and
2,245,088 response bytes.

Sanitized predecessor verification selected bounded candidate 2 as the first valid continuity
witness. Its inactive record and date-scoped session-0 detail carried the same exact nonempty
stable identifier. Sanitized local validation established that the frozen winner's identity satisfies
the provider-specific 12-character uppercase ASCII shape and terminal check digit and differs from
its ticker. The pending request identity matched a ticker-addressed events request and differed
from the request identity obtained by addressing the same endpoint with that proven stable identifier.
The exact predecessor chain otherwise matched. This proves an historical-identity addressing defect,
not a provider capability or paid-tier deficiency.

Provider-checkpoint schema 9 binds the final events request to the proven winner's validated,
ticker-distinct stable identifier
for both pending and completed states. Schema-8 checkpoint authority is incompatible and rejected.
Ticker equality is never fallback continuity evidence. No endpoint or query shape, cap, pacing, accounting,
deadline, generation, or progress semantics changed, and no provider call or upgrade was authorized
by this repair.

## Later stable-identifier ticker-events failure classification

A second fresh probe reached the same final transaction after schema 9 made the request
stable-identifier-addressed. The supplied manifest and progress values uniquely identify an inert,
tombstoned generation with the exact 14-artifact prefix, one pending `ticker_events_sample`
transaction, 15 started requests, and 2,245,088 accounted response bytes. Read-only inspection
confirmed that the pending request identity is the request derived from the already-proven stable
identity and is not the corresponding symbol-addressed request. No provider payload, identifier,
credential, or provider call was used during this inspection.

That frozen state does not retain an HTTP status or a sanitized cause class. Offline synthetic
reproduction showed that a non-retryable HTTP response with a 111-byte error body, a 200 response
whose envelope violates the JSON content contract after the same 111 bytes, and local artifact
persistence failure after reading the same 111 bytes all produce the same generic tombstone,
pending checkpoint, artifact prefix, and request/byte progress. The exact historical failure class
therefore remains unproven; neither provider capability failure nor another semantic request repair
is justified by the frozen evidence.

The adapter originally added only current-process allowlisted classification to a future raised
blocker while preserving the generic durable tombstone and progress semantics. The authorized
bounded propagation repair now publishes a separate immutable sidecar only after the generic
`DIRTY`/tombstone invalidation exists. The sidecar binds the exact tombstone digest and generic
reason digest to the provider-neutral class plus optional exact integer HTTP status 100..599.
Legacy or failed sidecar publication reports `UNKNOWN` and remains permanently inert. The already-committed
pending interval owns the durable reason, so a nested deadline, accounting, raw, manifest, or
guarded-control failure cannot first publish a contradictory specific reason. The detached outward
exception has neither the original cause nor implicit traceback context. Classification is total:
malformed status or diagnostic inputs are reduced to a safe class and optional status rather than
raising before invalidation. It distinguishes provider
HTTP rejection (numeric status only), exhausted retryable status, transport, response contract,
credential response, local accounting/artifact persistence or integrity, deadline/cap/policy, and
unexpected internal failure without retaining arbitrary provider or exception detail. This is
diagnostic evidence only: the ticker-events gate, stable-identity authority, endpoint, request
budget, retries, pacing, accounting, deadlines, caps, checkpoint schema, and fail-closed behavior
are unchanged. It creates no retry, resume, adoption, final-summary, acquisition-scope, downstream,
recommendation, or trading authority. Production-stack regressions cover request/byte metrics publication, raw/manifest,
raw-control, and completed-checkpoint-control publication, deadline expiry during bounded
streaming, malformed redirect targets, missing and non-byte `read1`, malformed retryable status,
and hostile diagnostic values.

## Decoupled ticker-event capability witness

A later fresh probe supplied sanitized current-process diagnostics. It completed the exact first
14 artifacts, started request 15 for the final stable-identifier-addressed
`ticker_events_sample` transaction, and received a non-retryable HTTP 404. This proves that the
request was bound to the inactive continuity winner and that this arbitrary inactive security did
not supply ticker-event capability. It does not prove a paid-tier deficiency and does not weaken
the mandatory ticker-events gate. No retained provider payload, private identifier, credential, or
external request was used in the repair.

`REQ-RESEARCH-004` requires both inactive stable identity and ticker events but does not require one
security to prove both. Provider-checkpoint schema 12 therefore preserves the exact five-candidate
inactive/session-0 stable-identity continuity proof unchanged and adds a separate deterministic
public ticker-change witness. An exact date-scoped XNYS/CS detail for the public SQ-to-XYZ change
effective 2025-01-21 must validate a provider-format, check-digit-valid, ticker-distinct stable
identity before the following events request can be derived from that identifier. The complete
probe suffix remains fixed, while the repaired prefix contains one to five complete membership
pages followed by a separate exact dated SPY benchmark detail. A one-page membership response
therefore produces 16 ordered artifacts and requests. The extra detail transactions are category-bound,
checkpointed, paced, and included in actual request, byte, elapsed-time, progress, cap, and
current-plus-bulk projection semantics.

The repaired common-stock validator excludes only absent or null stable identity with complete
private accounting. It rejects malformed, wrong-type, duplicate, ambiguous, and scope-drift
evidence, requires at least 50 eligible active XNYS common stocks, and never treats ticker text as
identity. The separate SPY detail must prove active ARCX ETF semantics with a distinct valid stable
identity while the evaluation calendar remains XNYS-based. Probe-report schema 4 and the dynamic
schema-12 checkpoint topology make all older
`PASS` evidence inert for that contract. Under the subsequently approved V5 locator correction, a
future authorized generation projects exactly 393 bulk
requests; response bytes and runtime must come from that generation's current metrics under the
unchanged 500-request, 5-GiB, and 3-hour caps.

After both private validators succeed, the probe and empirical selector call the same complete
adapter-owned private-to-neutral projection. Probe text uses only its neutral accounting summary;
private policy, identity representation, and response-field terminology remain inside the adapter.
This conversion changes no request, checkpoint, metrics, or probe-report shape, so the existing
schema-12/schema-4 same-generation rejection remains the applicable probe version gate.

Schema 12 additionally replaces in-place checkpoint-mirror adoption with Alternative 1's frozen
prepared transition. The preparation binds exact generation/PID, semantic label/sequence, prior
checkpoint bytes/state/fingerprint, clean head/count, cached raw/manifest receipt and file
fingerprints, request/artifact/content identities, deadline lineage, and canonical candidate
bytes/state. The exact module-issued object is one-shot; copying, reconstruction, equal-content or
cross-preparation substitution, tampering, and replay fail before the guarded CAS. Accumulated
semantic and content checks finish before the final CAS. Instrumented
production-shaped synthetic coverage proves that the final window neither enumerates or
reconstructs receipt history, rereads prior raw/manifest content, nor reruns the semantic graph.
Subprocess crashes cover each durable boundary and a fresh client proves no old-generation
enumeration or mutation. Schema 11 and all older generations remain inert without migration,
adoption, reconstruction, or resume.

The timeline validator accepts canonical history before the 500-session horizon and the current
XYZ ticker, rejects dates beyond the frozen horizon authority, and requires both the exact
in-horizon 2025-01-21 XYZ transition and distinct earlier SQ evidence. Malformed object, type,
date, or ticker values, empty events, duplicate or conflicting transitions, changed or missing
stable identity, symbol addressing, cross-witness substitution, and wrong predecessor/order fail
closed. This is a probe-design repair only; it does not pass the probe, authorize provider access
or an upgrade, or permit bulk acquisition or downstream research.
