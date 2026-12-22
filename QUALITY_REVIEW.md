# Quality review — 2026-11-10

Review of the local Python script, configuration, schema and documentation.
No production XML corpus, S1000D XSDs or project BREX modules are included.
Consequently this review does not certify S1000D or BREX compliance.
The GitHub page could not be fetched; findings concern the local checkout.

## First patch set: data safety and reliable failure reporting

| Priority | Confirmed defect | Correction |
| --- | --- | --- |
| P1 | Output can be an ancestor of input; category cleanup can delete input XML. | Reject overlapping directory trees in both directions; reject category paths resolving outside output. |
| P1 | Recursive input discovery followed by flat output silently overwrites duplicate basenames. | Reject case-insensitive duplicate names before output cleanup. |
| P1 | Malformed XML can disappear from output while the run succeeds. | Parse every input before cleanup; propagate source processing failures. |
| P1 | Failed container generation still permits retargeting references to absent containers. | Abort before reference updates when generation fails; propagate write errors. |
| P1 | Validation/processing errors do not affect the exit code; validator exceptions disappear from reports. | Exit 1 on errors and add explicit VALIDATION_ERROR records. |
| P2 | Link validation accepts a different language through a wildcard lookup. | Require explicit or inherited language to match. |
| P2 | Collapsed info-code grouping also retargets references to excluded infoCodes. | Apply exclusions to retargeting and incorrect-reference checks. |
| P2 | XML-derived report strings can close the HTML script tag. | Escape `<` in embedded JSON, preserving the data after JavaScript decoding. |
| P2 | Filename parser accepts trailing text after `.xml`. | Require a complete filename match. |

The regression suite covers the above changes, successful container generation,
and a simulated disk failure preventing reference updates. Validation report
ordering is deterministic, and the unused wildcard index has been removed.

## Remaining findings, split into subsequent patches

These findings remain open; the initial patch deliberately does not redefine
publication semantics or redesign output storage.

1. **P1 — Metadata preservation (partially fixed):** the next patch preserves
   the primary member's `dataRestrictions` and verification type instead of
   inventing empty distribution/export-control declarations or forcing `tabtop`.
   A regression test covers this behavior (13 tests now pass). Still open:
   define how conflicting restrictions across members are combined and whether
   source verification may be inherited by a newly generated container.
2. **P1 — XML preservation:** `strip_structural_whitespace` trims leaf text and
   removes non-element nodes (including unresolved entities). New containers use
   an empty DOCTYPE. Test mixed-content paragraphs and internal/external entities;
   implement an explicit, safe policy for declarations from multiple members.
3. **P1 — Applicability and namespaces:** most XPath lookups are namespace-free.
   Namespaced documents can lose identification or restrictions; text-only
   applicability is treated as universal. Add representative input fixtures and
   reject unsupported cases instead of silently broadening applicability.
4. **P1 — Exact reference membership:** retargeting uses only a grouping key.
   Even after the exclusion fix, an absent DM sharing that key can be redirected.
   Build a map of actual member identities, and establish rules for issue-specific
   references, cross-language references and `referredFragment` targets.
5. **P1 — Transactional publication:** cleanup still precedes output generation.
   A later disk failure leaves partial output, now reported with exit 1. Generate
   into a staging directory, validate it and publish only the complete result.
   Clarify how existing containers of different issues are retained or replaced.
6. **P2 — Configuration:** runtime checks are custom type checks, not execution
   of the JSON Schema. Invalid configuration falls back to defaults; code lengths
   and dates are unchecked. Fail explicitly on invalid configuration and align
   the schema, runtime constraints and guide.
7. **P2 — Validation coverage:** no XSD/BREX validation, XML-versus-filename
   identity comparison, fragment-target check or complete required-attribute
   validation exists. A report showing OK currently covers only implemented checks.
8. **P2 — Performance:** files are parsed repeatedly, filename parsing creates
   one Future per file, and common applicability factoring repeatedly canonicalizes
   the same nodes. Benchmark a representative corpus before optimizing; cache
   canonical forms and use bounded work submission. The new safety preflight
   deliberately adds a parsing pass without retaining all XML trees in memory.
9. **P2 — Portability and packaging:** uppercase XML discovery differs by platform;
   interruption handling uses `cancel_futures` despite advertising Python 3.8.
   Add a supported-Python/OS CI matrix and dependency metadata. The distribution
   ZIP was not rebuilt and does not contain this patch set.
10. **P3 — Report and documentation:** report styling loads Tailwind from a CDN,
    so it is not fully self-contained. Replace it with local CSS. Reconcile the
    remaining broad compliance/namespace-preservation claims with tested behavior.

## Reproduction

```sh
python -m unittest discover -s tests -v
git diff --check
```

Tests use synthetic XML fixtures, temporary directories inside the checkout and
the standard-library unittest runner. These are behavioral regression tests, not
schema-conformant S1000D acceptance fixtures. Tested locally with Python 3.14.10
and lxml 6.1.3; other Python versions were not executed.
