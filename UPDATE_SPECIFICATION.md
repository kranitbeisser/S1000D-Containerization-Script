# Consolidated update specification

Status: implementation in progress. Source: consolidated_review_report.md.
This document resolves every review task; an accepted requirement is not evidence
that its implementation has been completed.

## Goals and non-goals

Variant publications need consistent grouping and references without losing
member content or broadening applicability. Goals are safe synthesis, retained
source content, reproducible diagnostics and failure-safe publication.
CSDB management, IETP rendering, schema conversion and certification are excluded.

## Pipeline

Discover and preflight → Group → Synthesize into staging → Retarget in staging
→ Validate and publish. Input is read-only. Logs must be outside input.
Members remain in unchanged/changed categories because containers reference them;
no content is embedded. Category 03 is unused, not a pruning destination.

## Review decisions and acceptance

| Task | Decision and verifiable acceptance | Status |
| --- | --- | --- |
| B01 | Missing, unknown or malformed applicability aborts publication. Only explicit supported universal syntax may mean All. Validate every member even after an All member. Reject unsupported logic operators and incomplete assertions. | Pending |
| B02 | Alternatives below explain architectural choices. | Specified |
| B03 | Generate and validate in isolated staging. Preserve previous output on generation/validation failure. Publish with backup and rollback for rename failures. Do not claim crash-atomic replacement of three directories. Test injected failures at each rename. | Implemented; initial failure tests pass, exhaustive rename injection pending |
| B04 | Reject proposed member pruning: referenced member content must remain available. Test every generated member link resolves. | Specified |
| M01 | Five-stage pipeline above. | Specified |
| M02 | Goals and exclusions above. | Specified |
| M03 | Disable entity resolution, network access and huge-tree mode explicitly; reject unsupported entities before synthesis. Tests must prove no external entity content enters output. | Partial |
| M04 | Generate dmodule/identAndStatusSection and content with refs and container/refs; optional referencedApplicGroup. Use container.xsd, not descriptive/procedural schema. Validate against supplied issue-specific XSD before claiming conformity. | Specified; XSD evidence pending |
| M05 | Filename grammar remains the fullmatch regex in parse_dmc_from_filename; add boundary and learning-suffix examples/tests before changing it. | Pending documentation |
| M06 | Preserve foreign attributes (including XLink) and namespace declarations. Namespace-qualified structural elements require URI-aware lookup/construction; never globally strip namespaces. Unsupported structural namespace fails preflight. | Pending |
| M07 | Report uses inline styling only, with no external script/style resources. | Implemented in this update |
| M08 | Input byte hashes unchanged; error exit 1, success 0; syntax usage errors retain argparse exit 2. Test old-output hashes on injected failures. Do not claim stderr-only diagnostics while logging uses stdout. | Pending extended tests |
| M09 | Measure runtime and peak memory on a representative corpus before selecting optimizations. No prescribed concurrency/cache redesign. | Specified |
| N01 | Report contract describes deterministic diagnostics; escaping stays a regression-tested implementation detail. | Specified |
| N02 | Add containerize.py compatibility entrypoint. State tested runtime separately from intended support; never invent a verified version matrix. | Implemented entrypoint; matrix pending |
| N03 | Use config.key, <element> and @attribute notation in future contract revisions. | Specified |
| N04 | Remove ambiguous lifecycle wording; category 03 is unused. | Specified |

## Alternatives considered

In-place output modification is rejected because failures destroy the previous
publication. Staging with rollback is selected for the existing directory layout.
A versioned publication plus one atomic pointer is preferable if crash-atomic
switching becomes mandatory, but changes the consumer interface.

DOM is retained for existing tree transformations. Streaming is deferred until
measurements demonstrate a memory problem; no input size assumption is asserted.
Static generation serves offline packages; dynamic viewer filtering is outside
this command-line tool's scope.

## Risks and mitigations

| Risk | Mitigation and limit |
| --- | --- |
| Applicability broadening | Fail closed; no interpretation of arbitrary display prose. Contradiction detection needs an explicitly supported assertion grammar. |
| Output corruption | Staging, validation, backup/rollback; OS crash durability remains a separate requirement. |
| External XML resources | No network or entity expansion; retained entity declarations need explicit policy. |
| Conflicting member restrictions | Reject conflicting metadata until project-specific merge rules exist. |
| False compliance claims | Report implemented checks only; XSD/BREX acceptance needs supplied reference artifacts. |

## Delivery order

1. Offline reporting and stable entrypoint.
2. Staging and rollback with failure-injection tests.
3. Strict applicability and namespace preflight.
4. Exact member-reference mapping and metadata conflict checks.
5. XML preservation, strict configuration, extended validation and portability.
6. Reconcile SPECIFICATION.md, QUALITY_REVIEW.md and package only after tests.

Earlier NEXT-01 through NEXT-09 remain tracked in SPECIFICATION.md; this update
does not silently mark them complete. Each patch must record tests and remaining
limits before the distribution is rebuilt.
