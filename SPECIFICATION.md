# S1000D Containerization Script — Technical Specification

Version: 1.0, 2026-11-10. Implementation baseline: commit `9fd83bb`.

## Purpose and status

The utility groups variant XML data modules into container modules and updates
references in a publication set. This document describes the implemented contract
and explicitly separates outstanding requirements. It is not the S1000D standard
and does not certify S1000D Issue 4.1/4.2 or project BREX compliance.

The earlier local `remediation_spec.md` is a historical remediation document,
not the release specification. Configuration details are maintained in
[CONFIG_GUIDE.md](CONFIG_GUIDE.md), defaults in the script and
`container_config.json`, and editor validation in `container_config.schema.json`.

## Interface and inputs

```sh
python S1000DContainerizationScript_v2-2-6.py INPUT OUTPUT [options]
```

| Option | Contract |
| --- | --- |
| `-c`, `--config` | JSON configuration path; default `./container_config.json`, or built-in defaults if that file does not exist. A missing explicit path is an error. |
| `--logs_dir` | Log/report directory; default `./logs`. |
| `--debug` | Enable debug logging. |
| `--validate-input` | Validate input only; write logs/report, leave XML unchanged. |
| `--create-single-dm-containers` | Enable single-member groups regardless of configuration. |
| `--update-pm-references`, `--no-update-pm-references` | Retarget publication modules or leave them unchanged, regardless of configuration. |

XML discovery is recursive; the `.xml` extension is matched case-insensitively. Filenames carry the DMC, issue, in-work and language.
The filename parser requires a full match. Nonmatching XML files are not grouped.
The parser detects the encoding (including BOM, UTF-16 and ISO-8859-1); rewritten
files are UTF-8. Namespace-qualified data modules are rejected. Production data must be checked against these limitations.

## Processing contract

| ID | Implemented behavior |
| --- | --- |
| SAFE-01 | Reject identical or nested input/output trees in either direction. |
| SAFE-02 | Before generation cleanup, reject malformed XML and case-insensitive duplicate input basenames. |
| SAFE-03 | Reject output category paths resolving outside the output root. |
| GROUP-01 | Exclude configured infoCodes and existing containers. A container is a module with the configured disassembly variant and a `content/container` element. Other modules with that variant are regular members; one owning the exact code of the planned container stops the run. |
| GROUP-02 | Select the highest numeric issue/in-work per full member DMC and language for grouping. |
| GROUP-03 | Group by model, system/subsystem/sub-subsystem, assembly, disassembly, infoCode/variant, item location and language. System difference, disassembly variant and learning codes do not partition groups. |
| GROUP-04 | With `use_config_info_code`, collapse original infoCodes/variants into the configured code with variant A. |
| GROUP-05 | Include single-member groups when enabled by configuration or CLI; otherwise require two members. |
| CONT-01 | Use the alphabetically first selected member as metadata source. Set container DMC and issue/date from configuration. |
| CONT-02 | Use the strictest `securityClassification` of all members. Differing other security attributes or dataRestrictions are a group conflict (`on_group_conflict`). Preserve the primary member's verification type; apply configured company and reason-for-update overrides. This does not establish verification of the new container. |
| APP-01 | Combine recognized member applicability logic with OR, deduplicate canonical structures and factor common AND terms. Only an explicit "All" (`universal_applic_texts`) or an empty `<applic>` is universal; missing, text-only or malformed applicability is a group conflict. `dmStatus/applicRef` is resolved through the newest applicability repository issue in the input; missing, ambiguous or non-evaluable targets are a group conflict. |
| APP-02 | Optionally generate display text and referenced applicability; removing applicRefId disables referenced applicability generation. |
| REF-01 | Retarget content dmRefs, including a DMC in `xlink:href`, only if the target is an actual member of a container (full DMC and language), excluding configured infoCodes; apply configured issue/language/identExtension/applicRefId removal. |
| REF-02 | Optionally remove issueInfo from content pmRefs. Non-DMC files are copied rather than retargeted. |
| ERR-01 | Stop reference updates if container generation fails. Propagate XML write failures. |
| VAL-01 | Check XML parseability, dmRef target existence and references expected to point to containers. Match explicit or inherited language. A mismatch between `xlink:href` and dmCode is a warning. |
| VAL-02 | Output links whose target was already missing from the input are PREEXISTING_BROKEN_LINK warnings. Links lost by the run or pointing to a container that was not generated are errors and block publication. Include validator exceptions as errors and sort report records deterministically. Escape embedded JSON against HTML script termination. |
| EXIT-01 | Return nonzero on processing/validation errors; warnings alone do not fail the run. |

## Outputs and side effects

Output categories are `01_unchanged`, `02_changed_reference` and
`04_new_container`. Output filenames are flattened into these directories.
Generation and validation run in isolated staging. Publication is one journaled
transaction: an exclusive lock rejects a second run on the same output, files are
flushed to disk, and `.publish_journal.json` records each phase. A failure rolls back
immediately; after a crash the next run rolls back or completes the publication
before doing anything else. Until then the category directories may be incomplete.
Before publication every input file must be accounted for and unchanged since it was
read. Published categories are replaced completely, including non-XML contents.
Input files are not intentionally modified. Logs and `validation_report.html`
are written to the log directory, including in validation-only mode.
The report is self-contained.

## Outstanding requirements and acceptance criteria

These requirements are **not implemented guarantees**. Each is a separate patch
with regression coverage before release acceptance.

| ID | Requirement | Acceptance criterion |
| --- | --- | --- |
| NEXT-01 (implemented for metadata in v2.3.0) | Preserve meaningful XML text and entities. | Mixed-content and internal/external-entity fixtures retain meaning; unsupported declarations fail explicitly. |
| NEXT-02 (implemented in v2.2.8 and v2.3.0) | Prevent applicability broadening from unsupported input. | Namespaced and text-only applicability is handled correctly or rejected before publication. |
| NEXT-03 (implemented in v2.3.0 except verification inheritance) | Resolve metadata conflicts explicitly. | Differing member restrictions cannot silently inherit a less restrictive primary value; verification inheritance has an agreed rule. |
| NEXT-04 (implemented in v2.3.0) | Map actual member identities. | An absent target sharing a grouping key is not retargeted; issue, language and fragment cases have defined tests. |
| NEXT-05 (implemented in v2.3.0) | Publish transactionally. | An injected generation/write/validation failure preserves the previous complete output. |
| NEXT-06 (implemented in v2.3.0) | Validate configuration strictly. | Invalid types, code lengths and dates fail clearly; runtime and JSON schema constraints agree. |
| NEXT-07 | Extend validation. | Add filename/XML identity, required attributes and fragment checks; use supplied XSD/BREX fixtures for conformance tests. |
| NEXT-08 | Establish performance baseline. | Measure runtime and peak memory on a documented representative corpus; compare bounded concurrency and canonicalization caching without changing output semantics. |
| NEXT-09 | Establish portability. | CI verifies declared Python/OS support, extension discovery and interruption behavior. |

Until NEXT-07 is complete, an OK report means only that the implemented checks
found no issue. Detailed evidence and limitations are in [QUALITY_REVIEW.md](QUALITY_REVIEW.md).

## Verification and package contents

Run `python -m unittest discover -s tests -v` and `git diff --check`.
The suite has 47 synthetic behavioral regression tests; `tests/test_critical_fixes.py` covers the v2.2.8 fixes and
`tests/test_v230.py` the v2.3.0 behavior, including a crash at every publication step. They are not
schema-conformant acceptance fixtures. Local execution used Python 3.14.10 and
lxml 6.1.3. README advertises Python 3.8+, but interruption handling currently
uses a newer API; that compatibility claim remains unverified.

A distribution includes the script, configuration JSON and schema, README,
configuration guide, this specification, quality review and regression tests.
Exclude caches, local logs, production input, Git internals and historical scratch
reports. A dated quality-review package is a working distribution, not a certified
S1000D release. Changes to behavior must update the relevant requirement and tests.
