# -*- coding: utf-8 -*-
r"""
S1000D Data Module Containerization and Reference Update Script.

Purpose:
This script automates the process of identifying related S1000D data modules (DMs),
grouping them into a new container DM, updating references in the source DMs,
and validating the data for issues like broken links.

Execution Procedure:
Run the script using Python from the command line:
    python S1000DContainerizationScript_v2-2-6.py <input_dir> <output_dir> [flags]

Common examples:
1. Run input data validation only (no files generated or modified):
    python S1000DContainerizationScript_v2-2-6.py "F:\path\to\input" "F:\path\to\output" --validate-input
2. Run grouping, container generation, reference updating, and output validation:
    python S1000DContainerizationScript_v2-2-6.py "F:\path\to\input" "F:\path\to\output"
3. Run container generation for single-member groups too:
    python S1000DContainerizationScript_v2-2-6.py "F:\path\to\input" "F:\path\to\output" --create-single-dm-containers
4. Enable verbose debug logging:
    python S1000DContainerizationScript_v2-2-6.py "F:\path\to\input" "F:\path\to\output" --debug

Version History:
- v2.3.2 (2026-12-22):
  - New options --update-pm-references and --no-update-pm-references choose for a single run
    whether publication modules reference the containers. They override update_pm_references.
- v2.3.1 (2026-12-22):
  - Entity and DTD file names with spaces or other characters that are not allowed in a URI
    no longer make a file unreadable with the libxml2 version used by lxml on Windows.
- v2.3.0 (2026-12-22):
  - Publication is journaled: an exclusive lock prevents parallel runs, and an interrupted
    publication is rolled back or completed by the next run. Output is flushed to disk first.
  - Before publishing, every input module must be accounted for and the input must be unchanged.
  - Containers take the strictest security classification of their members. Conflicting or
    non-evaluable member metadata is a GROUP_CONFLICT (see on_group_conflict).
  - Only references to actual container members are retargeted. References to a fragment stay
    on the member. Address items of retargeted references describe the container.
  - A container already present in the input is continued with the next issue number.
  - Invalid configuration stops the run instead of falling back to defaults.
  - Larger inputs are processed by worker processes (see max_workers).
- v2.2.8 (2026-12-22):
  - XML encoding is detected by the parser: BOM, UTF-16 and ISO-8859-1 input is accepted.
    Rewritten files are UTF-8 and their XML declaration says so.
  - Links whose target was already missing from the input are reported as
    PREEXISTING_BROKEN_LINK warnings. Only links broken by the run block publication.
  - Retargeting updates xlink:href together with dmCode; mismatches are reported.
  - Existing containers are recognized by content/container, not by the filename alone,
    so real modules using the container disassembly variant are no longer dropped.
  - dmStatus/applicRef is resolved through the applicability repository in the input;
    an unresolved reference stops the run instead of widening applicability to "All".
- v2.2.7 (2026-11-02):
  - Fixed logging initialization: setup_logging is now called before ScriptConfig.load_from_file
    and basicConfig uses force=True, resolving 0-byte log files and missing console output.
  - Runtime configuration schema validation: ScriptConfig validates property names, value types,
    and normalizes DMC codes to uppercase with clear warnings/errors.
  - Fixed universal applicability ("All"): prevented fallback overwrite by primary member restrictions
    when any group member has universal applicability.
  - Fixed boolean absorption in applicability factoring: factoring common AND conditions correctly
    handles empty remainder sets and avoids single-child <evaluate> wrappers.
  - Clean C14N deduplication and uniform container indentation: isolated applicability logic from
    editor PIs/whitespace for exact structural matching and applied clean 2-space indentation.
  - Complete BREX BRDP-S1-00547 compliance: verified non-empty displayText in container <applic>
    and <referencedApplicGroup> member copies.
  - Fixed reasonForUpdate retention: when use_fixed_reason_for_update is false, source reasonForUpdate
    elements are preserved instead of omitted.
  - Fixed validation false positives and error reporting:
    - Resolved widespread false BROKEN_LINK errors on DMs where issueInfo/language was stripped
      under BREX rules by adding DMC-core matching and language inheritance.
    - Fixed INCORRECT_REFERENCE false warnings: references already pointing to the container,
      references in container DMs to child DMs, and references in identAndStatusSection are
      now correctly handled.
    - Reported XML parsing failures as XML_PARSE_ERROR in validation reports.
    - Included learnCode/learnEventCode check in is_already_container.
  - Safe root element detection in read_xml_file: correctly skips prolog comments and internal DOCTYPE subsets.
  - Output directory safety: prevented nested input/output collisions and cleared stale output XML files.
  - infoCodeVariant: included in get_grouping_key() and reference updating to prevent
    collision between different info variants (e.g., 251A vs 251B).
  - Dynamic schema detection: containers derive their schema location from the source DM.
  - Prevent duplicate container output: existing containers that are being regenerated in
    04_new_container are no longer duplicated into 01_unchanged.
- v2.2.6:
  - Added JSON schema validation and structured configuration guide.
- v2.2.5 (2025-09-24):
  - Improved logging to provide a status line for every file processed during
    the reference update phase, indicating whether it was changed or not.
- v2.2.4 (2025-09-24):
  - Validation report now includes an "OK" status for every file that passes
    all checks, ensuring the report is never empty and provides a complete status
    overview.
- v2.2.3 (2025-09-24):
  - Fixed a critical bug in the reference update logic where the language of the
    referenced DM was not being correctly determined, causing all key lookups
    to fail. The script now correctly inherits the language from the source DM
    if it's not specified in the <dmRef>.
- v2.2.2 (2025-09-24):
  - Fixed a critical bug where the container map key was created with the original
    infoCode, but lookups were performed with the container infoCode, causing
    the reference update step to always fail.
- v2.2.1 (2025-09-24):
  - Corrected applicability aggregation to ensure multiple conditions are always
    wrapped in a single <evaluate> block, preventing invalid XML structures.
- v2.2.0 (2025-09-24):
  - Changed the main workflow to generate/update files first, then run validation
    on the output and create a report.
"""

# --- Standard Library Imports ---
import argparse
import json
import logging
import multiprocessing
import os
import re
import shutil
import sys
import time
import uuid
from contextlib import contextmanager
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote
from typing import Any, Dict, List, Optional, Set, Tuple
from copy import deepcopy

# --- Third-Party Library Imports ---
try:
    from lxml import etree
except ImportError:
    print("Error: The 'lxml' library is required. Please install it using 'pip install lxml'")
    sys.exit(1)

# --- Configuration ---
class ConfigError(ValueError):
    """The configuration file is missing, unreadable or contains invalid values."""

class ScriptConfig:
    # Explicit schema definition: property_name -> (default_value, expected_type)
    _DEFAULTS = {
        "container_info_code": ("914", str),
        "use_config_info_code": (False, bool),
        "container_default_dcv": ("Z", str),
        "container_default_sdc": ("A000", str),
        "create_container_for_single_dms": (True, bool),
        "create_referenced_applic_group": (False, bool),
        "excluded_info_codes": ([
            "000", "001", "002", "003", "004", "005", "006", "007", "008", "009",
            "00A", "00B", "00C", "00D", "00E", "00F", "00G", "00H", "00J", "00K",
            "00L", "00M", "00N", "00P", "00Q", "00R", "00S", "00T", "00U", "00V",
            "00W", "00X", "00Y", "00Z"
        ], list),
        "override_rpc_enterprise_code": (None, (str, type(None))),
        "override_originator_enterprise_code": (None, (str, type(None))),
        "container_issue_number": ("001", str),
        "container_inwork_number": ("00", str),
        "container_issue_year": ("2025", str),
        "container_issue_month": ("09", str),
        "container_issue_day": ("19", str),
        "use_fixed_reason_for_update": (True, bool),
        "fixed_reason_for_update_text": ("Container data module automatically generated to group variants.", str),
        "remove_issue_info_from_content_refs": (True, bool),
        "remove_language_from_content_refs": (True, bool),
        "remove_ident_extension_from_content_refs": (True, bool),
        "remove_applic_ref_id_from_content_refs": (True, bool),
        "generate_applic_display_text": (True, bool),
        "on_group_conflict": ("abort", str),
        "universal_applic_texts": (["All"], list),
        "existing_container_issue": ("increment", str),
        "preserve_status_elements": ([], list),
        "retarget_fragment_refs": (False, bool),
        "update_pm_references": (False, bool),
        "flush_output_to_disk": (True, bool),
        "max_workers": (None, (int, type(None))),
    }
    # property_name -> pattern the complete (stripped, uppercase) value must match
    _PATTERNS = {
        "container_info_code": r"[A-Z0-9]{3}", "container_default_dcv": r"[A-Z0-9]{1,3}",
        "container_default_sdc": r"[A-Z0-9]{1,4}", "container_issue_number": r"\d{3}",
        "container_inwork_number": r"\d{2}", "container_issue_year": r"\d{4}",
        "container_issue_month": r"\d{2}", "container_issue_day": r"\d{2}",
        "on_group_conflict": r"ABORT|SKIP_GROUP", "existing_container_issue": r"INCREMENT|CONFIGURED",
    }
    # Optional dmStatus elements that may be carried over, in schema order.
    STATUS_BEFORE_BREX = ("techStandard",)
    STATUS_AFTER_QA = ("systemBreakdownCode", "functionalItemCode", "functionalItemRef")
    STATUS_AT_END = ("productSafety", "remarks")

    def __init__(self, config_dict=None):
        config_dict = config_dict or {}

        problems = [f"Unknown configuration property '{key}'." for key in config_dict
                    if key != "$schema" and key not in self._DEFAULTS]
        validated = {}
        for prop, (default_val, expected_type) in self._DEFAULTS.items():
            val = config_dict.get(prop, default_val)
            validated[prop] = val
            if expected_type == bool:
                is_valid = isinstance(val, bool)
            elif expected_type == str:
                is_valid = isinstance(val, str) and bool(val.strip())
            elif expected_type == list:
                is_valid = isinstance(val, list) and all(isinstance(x, str) for x in val)
            else:
                is_valid = isinstance(val, expected_type) and not isinstance(val, bool)
            pattern = self._PATTERNS.get(prop)
            if is_valid and pattern:
                is_valid = re.fullmatch(pattern, val.strip().upper()) is not None
            if not is_valid:
                problems.append(f"Invalid value for '{prop}': {val!r}.")
        if not problems:
            try:
                date(*(int(validated[f"container_issue_{part}"]) for part in ("year", "month", "day")))
            except ValueError as e:
                problems.append(f"Invalid container issue date: {e}.")
            if validated["max_workers"] is not None and validated["max_workers"] < 1:
                problems.append("'max_workers' must be at least 1 or null.")
            allowed = self.STATUS_BEFORE_BREX + self.STATUS_AFTER_QA + self.STATUS_AT_END
            for tag in validated["preserve_status_elements"]:
                if tag not in allowed:
                    problems.append(f"'preserve_status_elements' does not support '{tag}'. Allowed: {', '.join(allowed)}.")
        if problems:
            raise ConfigError(" ".join(problems))

        self.container_info_code = str(validated["container_info_code"]).strip().upper()
        self.use_config_info_code = bool(validated["use_config_info_code"])
        self.container_default_dcv = str(validated["container_default_dcv"]).strip().upper()
        self.container_default_sdc = str(validated["container_default_sdc"]).strip().upper()
        self.create_container_for_single_dms = bool(validated["create_container_for_single_dms"])
        self.create_referenced_applic_group = bool(validated["create_referenced_applic_group"])

        self.excluded_info_codes = [str(c).strip().upper() for c in validated["excluded_info_codes"]]

        self.override_rpc_enterprise_code = validated["override_rpc_enterprise_code"]
        if self.override_rpc_enterprise_code is not None:
            self.override_rpc_enterprise_code = str(self.override_rpc_enterprise_code).strip()

        self.override_originator_enterprise_code = validated["override_originator_enterprise_code"]
        if self.override_originator_enterprise_code is not None:
            self.override_originator_enterprise_code = str(self.override_originator_enterprise_code).strip()

        self.container_issue_number = str(validated["container_issue_number"]).strip()
        self.container_inwork_number = str(validated["container_inwork_number"]).strip()
        self.container_issue_year = str(validated["container_issue_year"]).strip()
        self.container_issue_month = str(validated["container_issue_month"]).strip()
        self.container_issue_day = str(validated["container_issue_day"]).strip()

        self.use_fixed_reason_for_update = bool(validated["use_fixed_reason_for_update"])
        self.fixed_reason_for_update_text = str(validated["fixed_reason_for_update_text"])

        self.remove_issue_info_from_content_refs = bool(validated["remove_issue_info_from_content_refs"])
        self.remove_language_from_content_refs = bool(validated["remove_language_from_content_refs"])
        self.remove_ident_extension_from_content_refs = bool(validated["remove_ident_extension_from_content_refs"])
        self.remove_applic_ref_id_from_content_refs = bool(validated["remove_applic_ref_id_from_content_refs"])
        self.generate_applic_display_text = bool(validated["generate_applic_display_text"])

        self.on_group_conflict = validated["on_group_conflict"].strip().lower()
        self.universal_applic_texts = {" ".join(t.split()).casefold() for t in validated["universal_applic_texts"]}
        self.existing_container_issue = validated["existing_container_issue"].strip().lower()
        self.preserve_status_elements = tuple(validated["preserve_status_elements"])
        self.retarget_fragment_refs = validated["retarget_fragment_refs"]
        self.update_pm_references = validated["update_pm_references"]
        self.flush_output_to_disk = validated["flush_output_to_disk"]
        self.max_workers = validated["max_workers"]

        # Cross-checks
        if self.remove_applic_ref_id_from_content_refs and self.create_referenced_applic_group:
            logging.warning("remove_applic_ref_id_from_content_refs is enabled. "
                            "Disabling create_referenced_applic_group to comply with BREX rules.")
            self.create_referenced_applic_group = False

    @classmethod
    def load_from_file(cls, config_path: Path) -> 'ScriptConfig':
        """Loads the configuration. Raises ConfigError if the file is unreadable or invalid."""
        if not config_path.is_file():
            raise ConfigError(f"Configuration file not found: {config_path}")
        try:
            data = json.loads(config_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as e:
            raise ConfigError(f"Cannot read configuration file {config_path}: {e}") from e
        if not isinstance(data, dict):
            raise ConfigError(f"Configuration file {config_path} must contain a JSON object.")
        logging.info(f"Loaded configuration from {config_path}")
        return cls(data)

# Global config instance that will be set in main()
config = ScriptConfig()


# --- Data Classes for Structure ---
@dataclass
class Dmc:
    """A data class to hold the components of a Data Module Code."""
    model_ident_code: str
    system_diff_code: str
    system_code: str
    sub_system_code: str
    sub_sub_system_code: str
    assy_code: str
    disassy_code: str
    disassy_code_variant: str
    info_code: str
    info_code_variant: str
    item_location_code: str
    language: str
    issue: str
    inwork: str
    learn_code: Optional[str] = None
    learn_event_code: Optional[str] = None

    def get_grouping_key(self, use_container_info_code=False) -> Tuple:
        """
        Returns the tuple of attributes used for grouping DMs into containers.
        Includes infoCodeVariant to avoid collisions between variants of the same infoCode.
        """
        if use_container_info_code and config.use_config_info_code:
            info_code_to_use = config.container_info_code
            info_variant_to_use = "A"
        else:
            info_code_to_use = self.info_code
            info_variant_to_use = self.info_code_variant

        return (
            self.model_ident_code,
            self.system_code,
            self.sub_system_code,
            self.sub_sub_system_code,
            self.assy_code,
            self.disassy_code,
            info_code_to_use,
            info_variant_to_use,
            self.item_location_code,
            self.language.upper()
        )

    def get_module_key(self) -> Tuple:
        """Returns the full DMC plus language, independent of issue and in-work number."""
        return (
            self.model_ident_code, self.system_diff_code, self.system_code,
            self.sub_system_code, self.sub_sub_system_code, self.assy_code,
            self.disassy_code, self.disassy_code_variant, self.info_code,
            self.info_code_variant, self.item_location_code, self.learn_code,
            self.learn_event_code, self.language.upper()
        )

    def issue_value(self) -> Tuple[int, int]:
        return int(self.issue), int(self.inwork)

    def format_code(self) -> str:
        """Formats the code as used at the start of filenames and in URNs."""
        learn = f"-{self.learn_code}{self.learn_event_code or ''}" if self.learn_code else ""
        return (f"DMC-{self.model_ident_code}-{self.system_diff_code}-{self.system_code}-"
                f"{self.sub_system_code}{self.sub_sub_system_code}-{self.assy_code}-"
                f"{self.disassy_code}{self.disassy_code_variant}-{self.info_code}"
                f"{self.info_code_variant}-{self.item_location_code}{learn}")

    def to_filename(self, is_container=False) -> str:
        """Constructs the S1000D filename from the DMC components."""
        info_code = self.info_code
        info_code_variant = self.info_code_variant
        dcv = config.container_default_dcv if is_container else self.disassy_code_variant
        sdc = config.container_default_sdc if is_container else self.system_diff_code

        # Format language code to xx-XX
        lang_parts = self.language.split('-')
        if len(lang_parts) != 2:
            lang_parts = self.language.split('_')
        formatted_lang = f"{lang_parts[0].lower()}-{lang_parts[1].upper()}" if len(lang_parts) == 2 else self.language

        lc_suffix = ""
        if not is_container:
            if self.learn_code:
                lc_suffix += f"-{self.learn_code}"
                if self.learn_event_code:
                    lc_suffix += self.learn_event_code

        return (f"DMC-{self.model_ident_code}-{sdc}-"
                f"{self.system_code}-{self.sub_system_code}{self.sub_sub_system_code}-"
                f"{self.assy_code}-{self.disassy_code}{dcv}-{info_code}"
                f"{info_code_variant}-{self.item_location_code}{lc_suffix}_"
                f"{self.issue}-{self.inwork}_{formatted_lang}.xml")

@dataclass
class ValidationIssue:
    """A data class to hold information about a single validation issue."""
    source_file: str
    line_number: int
    severity: str  # ERROR, WARNING, OK
    problem_type: str  # e.g. BROKEN_LINK, PREEXISTING_BROKEN_LINK, HREF_MISMATCH, VALIDATION_PASSED
    details: str

# --- Core Functions ---
def setup_logging(log_dir: Path, debug: bool):
    """
    Configures the logging for the script, directing output to both the console and a file.
    Uses force=True to ensure handlers take effect even if logging was touched earlier.
    """
    global DEBUG_MODE
    DEBUG_MODE = debug

    log_level = logging.DEBUG if DEBUG_MODE else logging.INFO
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"container_script_{datetime.now():%Y%m%d_%H%M%S}.log"

    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)-7s] [%(threadName)-10s] %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler(sys.stdout)
        ],
        force=True
    )
    logging.info("Logging initialized.")
    if DEBUG_MODE:
        logging.debug("Debug mode enabled.")

def remove_element_preserve_whitespace(parent: etree._Element, child: etree._Element):
    """
    Removes a child element while preserving any trailing whitespace/newlines
    so that XML formatting and indentation are not corrupted.
    """
    if child.tail:
        prev = child.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + child.tail
        else:
            parent.text = (parent.text or "") + child.tail
    parent.remove(child)

def clean_applic_logic_node(elem: etree._Element) -> Optional[etree._Element]:
    """
    Recursively constructs a clean, namespace-free copy of an <evaluate>, <assert>,
    or <assign> node, stripping whitespace-only text/tail so C14N comparison
    is purely structural and independent of source formatting or editor PIs.
    """
    if not isinstance(elem.tag, str) or callable(elem.tag):
        return None
    tag = elem.tag.split('}')[-1] if '}' in elem.tag else elem.tag
    if tag not in ('assert', 'evaluate', 'assign'):
        return None

    clean_elem = etree.Element(tag, attrib=dict(elem.attrib))
    if elem.text and elem.text.strip():
        clean_elem.text = elem.text.strip()

    for child in elem:
        clean_child = clean_applic_logic_node(child)
        if clean_child is not None:
            clean_elem.append(clean_child)

    return clean_elem

def expand_entities(elem: etree._Element, root: etree._Element):
    """
    Replaces general entity references below elem with their text from the internal DTD subset,
    because a container has no declarations of its own. Raises ValueError if that is impossible.
    """
    nodes = [n for n in elem.iter() if n.tag is etree.Entity]
    if not nodes:
        return
    dtd = root.getroottree().docinfo.internalDTD
    values = {e.name: e.content for e in dtd.iterentities()} if dtd is not None else {}
    for node in nodes:
        value = values.get(node.name)
        if value is None or '<' in value or '&' in value:
            raise ValueError(f"entity '&{node.name};' in the metadata cannot be replaced by plain text")
        node.tail = value + (node.tail or "")
        remove_element_preserve_whitespace(node.getparent(), node)

def format_container_tree(root: etree._Element):
    """Removes comments and PIs and indents the tree. Elements with mixed content keep their text."""
    for node in list(root.iter()):
        if not isinstance(node.tag, str):
            remove_element_preserve_whitespace(node.getparent(), node)
    mixed = []
    for elem in root.iter():
        if len(elem) and ((elem.text or "").strip() or any((c.tail or "").strip() for c in elem)):
            mixed.append([(elem, elem.text)] + [(d, d.text) for d in elem.iterdescendants()])
            mixed[-1] = (mixed[-1], [(d, d.tail) for d in elem.iterdescendants()])
        elif len(elem):
            elem.text = None
            for child in elem:
                child.tail = None
        elif elem.text:
            elem.text = elem.text.strip()
    etree.indent(root, space="  ")
    for texts, tails in mixed:
        for node, value in texts:
            node.text = value
        for node, value in tails:
            node.tail = value

def split_xml_prolog(text: str) -> Tuple[str, str]:
    """
    Splits XML text into (prolog, rest starting at the root element). Quoted literals,
    comments and PIs inside a DOCTYPE may contain '>', '[' or ']'.
    """
    skip = re.compile(r'\s+|<\?.*?\?>|<!--.*?-->', re.DOTALL)
    subset_token = re.compile(r'<\?.*?\?>|<!--.*?-->|"[^"]*"|\'[^\']*\'|.', re.DOTALL)
    pos = 0
    while pos < len(text):
        match = skip.match(text, pos)
        if match:
            pos = match.end()
        elif text.startswith('<!DOCTYPE', pos):
            in_subset = False
            for token in subset_token.finditer(text, pos):
                value = token.group()
                if value == '[':
                    in_subset = True
                elif value == ']':
                    in_subset = False
                elif value == '>' and not in_subset:
                    pos = token.end()
                    break
            else:
                break
        else:
            return text[:pos], text[pos:]
    raise ValueError("No root element found after the XML prolog")

def escape_system_ids(prolog: str) -> str:
    """
    Percent-encodes the system identifiers in a DOCTYPE. Some libxml2 versions reject the whole
    file if one of them is not a valid URI, for example a graphic file name with a space.
    """
    token = re.compile(r'''<\?.*?\?>|<!--.*?-->|'''
                       r'''(\b(?:SYSTEM|PUBLIC\s+(?:"[^"]*"|'[^']*'))\s+)("[^"]*"|'[^']*')|'''
                       r''''[^']*'|"[^"]*"''', re.DOTALL)
    return token.sub(lambda m: f'{m[1]}"{quote(m[2][1:-1])}"' if m[1] else m[0], prolog)

def parse_xml(data: bytes) -> etree._Element:
    parser = etree.XMLParser(remove_blank_text=False, recover=False,
                             resolve_entities=False, no_network=True, huge_tree=False)
    return etree.fromstring(data, parser)

def detect_encoding(raw: bytes) -> str:
    """Returns the encoding given by the byte order mark or the XML declaration."""
    if raw.startswith(b'\xef\xbb\xbf'):
        return 'utf-8-sig'
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return 'utf-16'
    match = re.match(rb'''<\?xml[^>]*?encoding\s*=\s*["']([A-Za-z0-9._-]+)["']''', raw)
    return match[1].decode('ascii') if match else 'utf-8'

def read_xml_file(file_path: Path) -> Tuple[Optional[str], Optional[etree._Element]]:
    """
    Parses an XML file and returns (header, root). The header is everything before the
    root element, including DOCTYPE and comments. The parser detects the encoding; the
    returned header always declares UTF-8 because write_xml_file writes UTF-8.
    """
    try:
        raw = file_path.read_bytes()
        tree = None
        try:
            tree = parse_xml(raw)
        except etree.XMLSyntaxError as e:
            if e.code not in (etree.ErrorTypes.ERR_INVALID_URI, etree.ErrorTypes.ERR_URI_FRAGMENT):
                raise

        if tree is None or raw.startswith((b'\xef\xbb\xbf', b'\xff\xfe', b'\xfe\xff')):
            encoding = detect_encoding(raw)
        else:
            encoding = tree.getroottree().docinfo.encoding or 'utf-8'
        text = raw.decode(encoding).lstrip('\ufeff')

        header, body = split_xml_prolog(text)
        header = re.sub(r'''^(<\?xml[^>]*?encoding\s*=\s*)(["'])(?!utf-8\2)[^"']*\2''',
                        r'\1\2UTF-8\2', header, count=1, flags=re.IGNORECASE)
        if tree is None:
            # Only the parsed copy is escaped; the returned header keeps the original names.
            tree = parse_xml((escape_system_ids(header) + body).encode('utf-8'))
        return header, tree
    except Exception as e:
        logging.error(f"Failed to read or parse file {file_path}: {e}")
    return None, None

def is_container_tree(tree: etree._Element) -> bool:
    """A container data module is identified by its content/container element."""
    return tree.find("./content/container") is not None

def write_xml_file(tree: etree._Element, header: str, output_path: Path, pretty_print: bool = False):
    """
    Writes the header, the root element and any comments or PIs following it as UTF-8.
    CRLF line endings are kept if the header uses them.
    """
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        xml_bytes = etree.tostring(tree, pretty_print=pretty_print, xml_declaration=False, encoding='utf-8',
                                   with_tail=False)
        for node in tree.itersiblings():
            xml_bytes += b"\n" + etree.tostring(node, encoding='utf-8', with_tail=False)
        if '\r\n' in header:
            xml_bytes = xml_bytes.replace(b"\n", b"\r\n")
        with output_path.open('wb') as f:
            f.write(header.encode('utf-8'))
            f.write(xml_bytes)
        logging.debug(f"Successfully wrote XML file to {output_path}")
    except Exception as e:
        logging.error(f"Failed to write XML file to {output_path}: {e}")
        raise

def parse_dmc_from_filename(filename: str) -> Optional[Dmc]:
    """
    Parses an S1000D filename to extract its DMC components.
    """
    if not filename.upper().startswith("DMC-"):
        logging.debug(f"Skipping non-DM filename '{filename}' from pattern matching.")
        return None

    pattern = re.compile(
        r"DMC-(?P<mic>[A-Z0-9]{2,14})-(?P<sdc>[A-Z0-9]{1,4})-"
        r"(?P<sys>[A-Z0-9]{2,3})-(?P<ssys>[A-Z0-9]{1})(?P<sssys>[A-Z0-9]{1})-"
        r"(?P<asy>[A-Z0-9]{2,4})-(?P<dc>[A-Z0-9]{2})(?P<dcv>[A-Z0-9]{1,3})-"
        r"(?P<ic>[A-Z0-9]{3})(?P<icv>[A-Z0-9]{1})-(?P<ilc>[A-Z0-9]{1})"
        r"(?:-(?P<lc>[A-Z0-9]{4}))?_"
        r"(?P<iss>\d{3})-(?P<inw>\d{2})_(?P<lang>[a-zA-Z]{2}[-_][a-zA-Z]{2})\.xml", re.IGNORECASE
    )
    match = pattern.fullmatch(filename)
    if not match:
        logging.warning(f"Filename '{filename}' does not match S1000D DMC pattern.")
        return None

    parts = match.groupdict()
    lc = parts.get('lc')
    learn_code = None
    learn_event_code = None
    if lc:
        lc = lc.upper()
        if len(lc) == 4:
            learn_code = lc[:3]
            learn_event_code = lc[3]
        else:
            learn_code = lc

    return Dmc(
        model_ident_code=parts['mic'].upper(), system_diff_code=parts['sdc'].upper(),
        system_code=parts['sys'].upper(), sub_system_code=parts['ssys'].upper(),
        sub_sub_system_code=parts['sssys'].upper(), assy_code=parts['asy'].upper(),
        disassy_code=parts['dc'].upper(), disassy_code_variant=parts['dcv'].upper(),
        info_code=parts['ic'].upper(), info_code_variant=parts['icv'].upper(),
        item_location_code=parts['ilc'].upper(), issue=parts['iss'],
        inwork=parts['inw'], language=parts['lang'].replace('_', '-'),
        learn_code=learn_code,
        learn_event_code=learn_event_code
    )

@dataclass
class ModuleInfo:
    """Everything later steps need to know about one input file, collected in a single parse."""
    path: Path
    dmc: Optional[Dmc] = None
    error: Optional[str] = None            # the file cannot be processed at all
    conflict: Optional[str] = None         # the file cannot be a container member
    warning: Optional[str] = None
    is_container: bool = False
    applic: Optional[bytes] = None
    applic_ref: Optional[str] = None
    security: Dict[str, str] = field(default_factory=dict)
    restrictions: Tuple[bytes, ...] = ()
    title: Optional[bytes] = None
    status_elements: Dict[str, Tuple[bytes, ...]] = field(default_factory=dict)
    repository: List[Tuple[str, Optional[bytes]]] = field(default_factory=list)
    fingerprint: Tuple[int, int] = (0, 0)

def list_xml_files(directory: Path) -> List[Path]:
    """Finds XML files recursively; the extension is matched case-insensitively on every platform."""
    return sorted(p for p in directory.rglob("*") if p.suffix.lower() == ".xml" and p.is_file())

def file_fingerprint(path: Path) -> Tuple[int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size

def canonical(elem: etree._Element) -> bytes:
    """Canonical form for comparing metadata independent of formatting."""
    clean = deepcopy(elem)
    clean.tail = None
    for node in clean.iter():
        if node.text:
            node.text = " ".join(node.text.split())
        if node.tail:
            node.tail = " ".join(node.tail.split())
    return etree.tostring(clean, method="c14n", exclusive=True, with_comments=False)

def scan_module(path: Path) -> ModuleInfo:
    """Parses one input file and extracts its identity and container-relevant metadata."""
    info = ModuleInfo(path=path, dmc=parse_dmc_from_filename(path.name), fingerprint=file_fingerprint(path))
    _, tree = read_xml_file(path)
    if tree is None:
        info.error = f"Unreadable or malformed XML: {path}"
        return info
    if info.dmc is None:
        return info
    if tree.tag.startswith("{"):
        info.error = f"Namespace-qualified data modules are not supported: {path}"
        return info

    info.is_container = (info.dmc.disassy_code_variant == config.container_default_dcv
                         and is_container_tree(tree))
    own_code = tree.find("./identAndStatusSection/dmAddress/dmIdent/dmCode")
    if own_code is not None and format_dmc(own_code) != info.dmc.format_code():
        info.warning = f"Filename and content disagree: the dmCode is '{format_dmc(own_code)}'."

    status = tree.find("./identAndStatusSection/dmStatus")
    title = tree.find("./identAndStatusSection/dmAddress/dmAddressItems/dmTitle")
    try:
        for elem in (status, title):
            if elem is not None:
                expand_entities(elem, tree)
    except ValueError as e:
        info.conflict = str(e)
        return info
    if title is not None:
        info.title = etree.tostring(title, with_tail=False)
    if status is not None:
        applic, applic_ref = status.find("applic"), status.find("applicRef")
        if applic is not None:
            info.applic = etree.tostring(applic, with_tail=False)
        elif applic_ref is not None:
            info.applic_ref = applic_ref.get("applicIdentValue") or ""
        security = status.find("security")
        info.security = dict(security.attrib) if security is not None else {}
        info.restrictions = tuple(canonical(e) for e in status.findall("dataRestrictions"))
        for tag in config.preserve_status_elements:
            info.status_elements[tag] = tuple(canonical(e) for e in status.findall(tag))

    applics = {a.get("id"): a for a in tree.iterfind("./content/referencedApplicGroup/applic") if a.get("id")}
    for spec in tree.iterfind("./content/commonRepository/applicRepository/applicSpec"):
        ident = spec.find("applicSpecIdent")
        if ident is not None and ident.get("applicIdentValue"):
            applic = applics.get(spec.get("applicMapRefId"))
            info.repository.append((ident.get("applicIdentValue"),
                                    etree.tostring(applic, with_tail=False) if applic is not None else None))
    return info

def group_modules(infos: List[ModuleInfo], create_single_dm_containers: bool) -> Dict[Tuple, List[ModuleInfo]]:
    """
    Groups the newest issue of every regular module by its container key. Existing containers
    and excluded infoCodes are left out.
    """
    newest: Dict[Tuple, ModuleInfo] = {}
    for info in infos:
        dmc = info.dmc
        if dmc is None or info.is_container:
            continue
        if dmc.info_code in config.excluded_info_codes:
            logging.info(f"Skipping {info.path.name}: infoCode '{dmc.info_code}' is in the exclusion list.")
            continue
        key = dmc.get_module_key()
        if key not in newest or dmc.issue_value() > newest[key].dmc.issue_value():
            newest[key] = info

    groups: Dict[Tuple, List[ModuleInfo]] = {}
    for info in newest.values():
        groups.setdefault(info.dmc.get_grouping_key(use_container_info_code=True), []).append(info)
    for members in groups.values():
        members.sort(key=lambda m: m.path.name)
    if not create_single_dm_containers:
        groups = {k: v for k, v in groups.items() if len(v) > 1}
    logging.info(f"Found {len(infos)} XML files with {len(newest)} groupable modules in {len(groups)} groups.")
    return groups

def extract_applic_logic(applic_elem: Optional[etree._Element]) -> Tuple[bool, Optional[etree._Element]]:
    """
    Extracts the core logic element from an <applic> element.
    Returns (has_restrictions, logic_element).
    If has_restrictions is False, the DM applies universally ('All').
    """
    if applic_elem is None:
        return False, None

    logic_children = [clean_applic_logic_node(c) for c in applic_elem if isinstance(c.tag, str) and c.tag in ('assert', 'evaluate', 'assign')]
    logic_children = [c for c in logic_children if c is not None]
    if not logic_children:
        return False, None

    if len(logic_children) == 1:
        return True, logic_children[0]

    # Multiple logic children at root of applic imply an implicit 'and'
    and_eval = etree.Element("evaluate", andOr="and")
    for c in logic_children:
        and_eval.append(c)
    return True, and_eval

class ApplicabilityIndex:
    """Resolves applicIdentValue through the applicability repositories found in the input."""

    def __init__(self):
        self._entries: Dict[str, List[Tuple[Tuple[int, int], str, Optional[bytes]]]] = {}
        self._resolved: Dict[str, bytes] = {}

    def add(self, info: ModuleInfo):
        """Registers every applicSpec found in a repository data module."""
        for value, applic in info.repository:
            self._entries.setdefault(value, []).append((info.dmc.issue_value(), info.path.name, applic))

    def resolve(self, value: str) -> bytes:
        """Returns the referenced applic from the newest repository issue, or raises ValueError."""
        if value in self._resolved:
            return self._resolved[value]
        entries = self._entries.get(value, [])
        if not entries:
            raise ValueError(f"applicRef '{value}' is not defined in any applicability "
                             f"repository of the input.")
        newest = max(issue for issue, _, _ in entries)
        candidates = [(name, applic) for issue, name, applic in entries if issue == newest]
        logics = set()
        for name, applic in candidates:
            has_restrictions, logic = extract_applic_logic(etree.fromstring(applic) if applic else None)
            if not has_restrictions:
                raise ValueError(f"applicRef '{value}' has no evaluable applicability in {name}.")
            logics.add(etree.tostring(logic, method="c14n"))
        if len(logics) > 1:
            raise ValueError(f"applicRef '{value}' is defined differently in "
                             f"{', '.join(name for name, _ in candidates)}.")
        self._resolved[value] = candidates[0][1]
        return candidates[0][1]

def check_applic_logic(logic: etree._Element):
    """Raises ValueError for logic that cannot be merged without guessing its meaning."""
    for node in logic.iter():
        if node.tag == 'evaluate':
            if node.get('andOr') not in ('and', 'or') or not len(node):
                raise ValueError("applicability contains an incomplete or unsupported <evaluate>")
        elif node.tag == 'assert':
            if not (node.get('applicPropertyIdent') and node.get('applicPropertyValues')) and not node.text:
                raise ValueError("applicability contains an incomplete <assert>")

def get_member_logic(info: ModuleInfo, applic_index: ApplicabilityIndex) -> Optional[etree._Element]:
    """
    Returns the applicability logic of a member, or None if it explicitly applies to all.
    Raises ValueError if the applicability is missing or exists only as prose.
    """
    applic_xml = info.applic if info.applic_ref is None else applic_index.resolve(info.applic_ref)
    if applic_xml is None:
        raise ValueError("the module has no applicability")
    applic = etree.fromstring(applic_xml)
    has_restrictions, logic = extract_applic_logic(applic)
    if has_restrictions:
        check_applic_logic(logic)
        return logic
    if any(isinstance(c.tag, str) and c.tag != 'displayText' for c in applic):
        raise ValueError("applicability uses unsupported elements")
    text = " ".join("".join(applic.itertext()).split())
    if text and text.casefold() not in config.universal_applic_texts:
        raise ValueError(f"applicability exists only as text: '{text}'")
    return None

def aggregate_applicability(member_logics: List[Optional[etree._Element]]) -> etree._Element:
    """
    Merges the applicability of all members with OR; None means "applies to all".
    Common AND conditions across variants are factored out cleanly.
    Returns an <applic> element (empty <applic/> if universal).
    """
    if not member_logics or any(logic is None for logic in member_logics):
        return etree.Element("applic")
    dm_logics = member_logics

    # Case 1: Single DM or all DMs have identical applicability
    first_c14n = etree.tostring(dm_logics[0], method="c14n")
    if all(etree.tostring(l, method="c14n") == first_c14n for l in dm_logics):
        agg_applic = etree.Element("applic")
        agg_applic.append(deepcopy(dm_logics[0]))
        return agg_applic

    # Case 2: Check if all DMs have evaluate andOr="and" with factorable common assertions
    all_are_and = all(l.tag == 'evaluate' and l.get('andOr') == 'and' for l in dm_logics)
    if all_are_and:
        common_candidates = []
        for child in dm_logics[0]:
            child_c14n = etree.tostring(child, method="c14n")
            if all(any(etree.tostring(other_child, method="c14n") == child_c14n for other_child in other_logic) for other_logic in dm_logics[1:]):
                common_candidates.append(deepcopy(child))

        if common_candidates:
            common_c14n_set = {etree.tostring(c, method="c14n") for c in common_candidates}
            has_unrestricted_common = False
            unique_per_dm = []
            for logic in dm_logics:
                remaining = [c for c in logic if etree.tostring(c, method="c14n") not in common_c14n_set]
                if len(remaining) == 0:
                    has_unrestricted_common = True
                elif len(remaining) == 1:
                    unique_per_dm.append(deepcopy(remaining[0]))
                elif len(remaining) > 1:
                    sub_and = etree.Element("evaluate", andOr="and")
                    for r in remaining:
                        sub_and.append(deepcopy(r))
                    unique_per_dm.append(sub_and)

            agg_applic = etree.Element("applic")
            # If any DM had no remaining restrictions beyond common_candidates,
            # Common OR (Common AND X) simplifies to Common.
            if has_unrestricted_common or not unique_per_dm:
                if len(common_candidates) == 1:
                    agg_applic.append(common_candidates[0])
                else:
                    and_eval = etree.SubElement(agg_applic, "evaluate", andOr="and")
                    for c in common_candidates:
                        and_eval.append(c)
                return agg_applic

            # Otherwise, factor out common and append the OR of unique per DM
            seen_unique = set()
            dedup_unique = []
            for u in unique_per_dm:
                u_c14n = etree.tostring(u, method="c14n")
                if u_c14n not in seen_unique:
                    seen_unique.add(u_c14n)
                    dedup_unique.append(u)

            if len(dedup_unique) == 1:
                combined_children = common_candidates + [dedup_unique[0]]
            else:
                or_eval = etree.Element("evaluate", andOr="or")
                for u in dedup_unique:
                    or_eval.append(u)
                combined_children = common_candidates + [or_eval]

            if len(combined_children) == 1:
                agg_applic.append(combined_children[0])
            else:
                and_eval = etree.SubElement(agg_applic, "evaluate", andOr="and")
                for c in combined_children:
                    and_eval.append(c)
            return agg_applic

    # Case 3: Combine all DMs' logics under an OR evaluation, flattening nested ORs
    or_children = []
    seen_c14n = set()
    for logic in dm_logics:
        if logic.tag == 'evaluate' and logic.get('andOr') == 'or':
            for child in logic:
                c_c14n = etree.tostring(child, method="c14n")
                if c_c14n not in seen_c14n:
                    seen_c14n.add(c_c14n)
                    or_children.append(deepcopy(child))
        else:
            l_c14n = etree.tostring(logic, method="c14n")
            if l_c14n not in seen_c14n:
                seen_c14n.add(l_c14n)
                or_children.append(deepcopy(logic))

    agg_applic = etree.Element("applic")
    if len(or_children) == 1:
        agg_applic.append(or_children[0])
    else:
        or_eval = etree.SubElement(agg_applic, "evaluate", andOr="or")
        for child in or_children:
            or_eval.append(child)

    return agg_applic

@dataclass
class ContainerPlan:
    """A checked group: what the container is called, contains and inherits."""
    dmc: Dmc
    members: List[ModuleInfo]
    applics: List[Optional[bytes]]   # logic per member, None = applies to all
    security: Dict[str, str]

def merge_security(members: List[ModuleInfo]) -> Dict[str, str]:
    """Returns the strictest security attributes; the higher S1000D classification code is stricter."""
    merged = dict(members[0].security)
    for name in sorted({key for m in members for key in m.security}):
        values = {m.security.get(name) for m in members}
        if len(values) == 1:
            continue
        if name == "securityClassification" and all(v and re.fullmatch(r"\d{2}", v) for v in values):
            merged[name] = max(values)
        else:
            raise ValueError(f"members differ in security attribute '{name}': "
                             f"{', '.join(sorted(v or '(none)' for v in values))}")
    return merged

def plan_container(members: List[ModuleInfo], container_dmc: Dmc, applic_index: ApplicabilityIndex) -> ContainerPlan:
    """Checks that a group can be merged without guessing. Raises ValueError listing every conflict."""
    conflicts, applics, security = [], [], {}
    for member in members:
        if member.conflict:
            conflicts.append(f"{member.path.name}: {member.conflict}")
            continue
        if member.dmc.get_module_key() == container_dmc.get_module_key():
            conflicts.append(f"{member.path.name}: regular data module that has the code of the container to be "
                             f"generated. Change container_default_dcv or container_default_sdc, or exclude its infoCode")
        try:
            logic = get_member_logic(member, applic_index)
            applics.append(etree.tostring(logic) if logic is not None else None)
        except ValueError as e:
            conflicts.append(f"{member.path.name}: {e}")
    try:
        security = merge_security(members)
    except ValueError as e:
        conflicts.append(str(e))
    if len({m.restrictions for m in members}) > 1:
        conflicts.append("members have different dataRestrictions")
    if conflicts:
        raise ValueError("; ".join(conflicts))
    return ContainerPlan(container_dmc, members, applics, security)

def generate_applicability_text(element) -> str:
    """
    Recursively generates a human-readable string from a nested
    <evaluate>, <assert>, and <assign> structure.
    """
    if not isinstance(element.tag, str) or callable(element.tag):
        return ''

    tag = element.tag
    attrib = element.attrib

    if tag == 'assert':
        prop_ident = attrib.get('applicPropertyIdent', '')
        prop_value = attrib.get('applicPropertyValues', '')
        if not prop_value and element.text:
            prop_value = element.text.strip()

        if prop_ident and prop_value:
            return f"{prop_ident}: {prop_value}"
        return prop_ident or prop_value or ''

    elif tag == 'assign':
        prop_ident = attrib.get('applicPropertyIdent', '')
        prop_value = attrib.get('applicPropertyValue', '')
        if prop_ident and prop_value:
            return f"{prop_ident}: {prop_value}"
        return prop_ident or prop_value or ''

    elif tag == 'evaluate':
        operator = attrib.get('andOr', 'and')
        parts = []
        for child in element:
            child_text = generate_applicability_text(child)
            if child_text:
                parts.append(child_text)

        joined_text = f" {operator} ".join(parts)
        if len(parts) > 1:
            return f"({joined_text})"
        return joined_text

    return ''

def generate_container_display_text(applic_element) -> str:
    """
    Finds the logic child within an <applic> element and generates its human-readable text.
    """
    logic_element = None
    for child in applic_element:
        if isinstance(child.tag, str) and child.tag in ('evaluate', 'assert', 'assign'):
            logic_element = child
            break
    if logic_element is not None:
        new_text = generate_applicability_text(logic_element)
        if new_text.startswith('(') and new_text.endswith(')'):
            # Only strip outer parentheses if they enclose the entire expression
            depth = 0
            enclosed = True
            for i, ch in enumerate(new_text[:-1]):
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0 and i < len(new_text) - 1:
                        enclosed = False
                        break
            if enclosed and depth == 1:
                new_text = new_text[1:-1]
        return new_text or "All"
    return "All"

def ensure_applic_display_text(applic_elem: etree._Element):
    """
    Ensures that an <applic> element has a non-empty <displayText><simplePara>
    as its first child, satisfying BRDP-S1-00547.
    """
    dp_elem = applic_elem.find("displayText")
    if dp_elem is not None:
        sp_elem = dp_elem.find("simplePara")
        if sp_elem is not None and sp_elem.text and sp_elem.text.strip():
            return

    display_text = generate_container_display_text(applic_elem)
    if display_text:
        if dp_elem is None:
            dp_elem = etree.Element("displayText")
            applic_elem.insert(0, dp_elem)
        sp_elem = dp_elem.find("simplePara")
        if sp_elem is None:
            sp_elem = etree.SubElement(dp_elem, "simplePara")
        sp_elem.text = display_text

def create_container_dm(plan: ContainerPlan, output_dir: Path):
    """
    Creates a new container data module XML structure.
    """
    container_dmc = plan.dmc
    logging.info(f"Generating new container: {container_dmc.to_filename(is_container=True)}")

    primary_target_path = plan.members[0].path

    _, primary_tree = read_xml_file(primary_target_path)
    if primary_tree is None:
        raise ValueError(f"Cannot parse primary target {primary_target_path}")
    is_new = container_dmc.issue == "001"

    XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
    nsmap = {k: v for k, v in primary_tree.nsmap.items() if k}
    nsmap['xsi'] = XSI_NS

    dmodule = etree.Element("dmodule", nsmap=nsmap)
    # Dynamically detect schema location from primary source DM
    orig_schema = primary_tree.get(f"{{{XSI_NS}}}noNamespaceSchemaLocation") or primary_tree.get("noNamespaceSchemaLocation")
    if orig_schema and "/" in orig_schema:
        container_schema = re.sub(r'/[^/]+\.xsd$', '/container.xsd', orig_schema)
    else:
        container_schema = "http://www.s1000d.org/S1000D_4-1/xml_schema_flat/container.xsd"
    dmodule.set(f"{{{XSI_NS}}}noNamespaceSchemaLocation", container_schema)

    ident_section = etree.SubElement(dmodule, "identAndStatusSection")
    content_section = etree.SubElement(dmodule, "content")

    original_ident = primary_tree.find(".//identAndStatusSection")
    if original_ident is not None:
        expand_entities(original_ident, primary_tree)
        ident_section[:] = deepcopy(original_ident[:])

        # Remove identExtension from container dmIdent if present
        dm_ident_elem = ident_section.find(".//dmIdent")
        if dm_ident_elem is not None:
            ident_ext = dm_ident_elem.find("identExtension")
            if ident_ext is not None:
                dm_ident_elem.remove(ident_ext)

        old_dm_status = ident_section.find(".//dmStatus")
        if old_dm_status is not None:
            new_dm_status = etree.Element("dmStatus")
            issue_type = "new" if is_new else "revised"
            new_dm_status.set("issueType", issue_type)

            # --- Handle RPC and Originator overrides before copying ---
            rpc_elem = old_dm_status.find(".//responsiblePartnerCompany")
            if rpc_elem is not None and config.override_rpc_enterprise_code:
                rpc_elem.set("enterpriseCode", config.override_rpc_enterprise_code)

            orig_elem = old_dm_status.find(".//originator")
            if orig_elem is not None and config.override_originator_enterprise_code:
                orig_elem.set("enterpriseCode", config.override_originator_enterprise_code)

            elements_to_keep = {
                "security": old_dm_status.find(".//security"), "logo": old_dm_status.find(".//logo"),
                "responsiblePartnerCompany": rpc_elem,
                "originator": orig_elem, "applicCrossRefTableRef": old_dm_status.find(".//applicCrossRefTableRef"),
                "brexDmRef": old_dm_status.find(".//brexDmRef"), "qualityAssurance": old_dm_status.findall(".//qualityAssurance"),
                "skillLevel": old_dm_status.find(".//skillLevel")
            }
            aggregated_applic = aggregate_applicability(
                [etree.fromstring(a) if a is not None else None for a in plan.applics])
            if elements_to_keep["security"] is not None:
                for attr_name, attr_value in plan.security.items():
                    elements_to_keep["security"].set(attr_name, attr_value)

            def append_common(tags):
                """Copies configured status elements that are identical in all members."""
                for tag in tags:
                    if tag not in config.preserve_status_elements:
                        continue
                    if len({m.status_elements.get(tag) for m in plan.members}) == 1:
                        for elem in old_dm_status.findall(tag):
                            new_dm_status.append(deepcopy(elem))
                    else:
                        logging.warning(f"{container_dmc.to_filename(True)}: <{tag}> differs between members "
                                        f"and is omitted.")

            # Do not invent distribution or export-control declarations.
            rfu_elems = []
            if config.use_fixed_reason_for_update:
                rfu_elem = etree.Element("reasonForUpdate")
                rfu_elem.set("updateHighlight", "0")
                rfu_elem.set("updateReasonType", "urt52" if is_new else "urt62")
                sp_elem = etree.SubElement(rfu_elem, "simplePara")
                sp_elem.text = config.fixed_reason_for_update_text
                rfu_elems.append(rfu_elem)
            else:
                for old_rfu in old_dm_status.findall(".//reasonForUpdate"):
                    rfu_elems.append(deepcopy(old_rfu))

            if elements_to_keep["security"] is not None: new_dm_status.append(elements_to_keep["security"])
            for dr_elem in old_dm_status.findall("dataRestrictions"):
                new_dm_status.append(deepcopy(dr_elem))
            if elements_to_keep["logo"] is not None: new_dm_status.append(elements_to_keep["logo"])
            if elements_to_keep["responsiblePartnerCompany"] is not None: new_dm_status.append(elements_to_keep["responsiblePartnerCompany"])
            if elements_to_keep["originator"] is not None: new_dm_status.append(elements_to_keep["originator"])
            if elements_to_keep["applicCrossRefTableRef"] is not None: new_dm_status.append(elements_to_keep["applicCrossRefTableRef"])

            # Handle aggregated applicability and human-readable text generation
            if config.generate_applic_display_text:
                ensure_applic_display_text(aggregated_applic)
            new_dm_status.append(aggregated_applic)

            append_common(config.STATUS_BEFORE_BREX)
            if elements_to_keep["brexDmRef"] is not None: new_dm_status.append(elements_to_keep["brexDmRef"])
            for qa in elements_to_keep["qualityAssurance"]:
                new_dm_status.append(qa)
            append_common(config.STATUS_AFTER_QA)
            if elements_to_keep["skillLevel"] is not None: new_dm_status.append(elements_to_keep["skillLevel"])
            for rfu_elem in rfu_elems:
                new_dm_status.append(rfu_elem)
            append_common(config.STATUS_AT_END)

            old_dm_status.getparent().replace(old_dm_status, new_dm_status)

        issue_info_elem = ident_section.find(".//issueInfo")
        if issue_info_elem is not None:
            issue_info_elem.set("issueNumber", container_dmc.issue)
            issue_info_elem.set("inWork", container_dmc.inwork)
        issue_date_elem = ident_section.find(".//issueDate")
        if issue_date_elem is not None:
            issue_date_elem.set("year", config.container_issue_year)
            issue_date_elem.set("month", config.container_issue_month)
            issue_date_elem.set("day", config.container_issue_day)
        dm_code_elem = ident_section.find(".//dmCode")
        if dm_code_elem is not None:
            for dmc_field in fields(container_dmc):
                attr_name = "".join(word.capitalize() for word in dmc_field.name.split('_'))
                attr_name = attr_name[0].lower() + attr_name[1:]
                if dm_code_elem.get(attr_name) is not None:
                    val = getattr(container_dmc, dmc_field.name)
                    if val is not None:
                        dm_code_elem.set(attr_name, val)
                    else:
                        dm_code_elem.attrib.pop(attr_name, None)

    # --- Build Content Section ---
    refs_block = etree.Element("refs")
    DMC_FIELD_TO_ATTR_MAP = {f.name:(''.join(word.capitalize() for word in f.name.split('_'))) for f in fields(Dmc)}
    for f, n in DMC_FIELD_TO_ATTR_MAP.items(): DMC_FIELD_TO_ATTR_MAP[f] = n[0].lower() + n[1:]

    applic_id_counter = 1
    referenced_applic_group = etree.Element("referencedApplicGroup")

    for member, logic_xml in zip(plan.members, plan.applics):
        dmc_target = member.dmc
        if dmc_target:
            dm_ref = etree.SubElement(refs_block, "dmRef")

            target_applic_elem = None
            if config.create_referenced_applic_group and not config.remove_applic_ref_id_from_content_refs:
                target_applic_elem = etree.fromstring(member.applic) if member.applic else etree.Element("applic")
                if member.applic_ref is not None and logic_xml is not None:
                    target_applic_elem.append(etree.fromstring(logic_xml))

            # Only add applicRefId if an applic element is actually available to reference
            if target_applic_elem is not None:
                applic_id = f"applic-{applic_id_counter:03}"
                dm_ref.set("applicRefId", applic_id)
                applic_copy = deepcopy(target_applic_elem)
                applic_copy.set("id", applic_id)
                if config.generate_applic_display_text:
                    ensure_applic_display_text(applic_copy)
                referenced_applic_group.append(applic_copy)
                applic_id_counter += 1

            dm_ref_ident = etree.SubElement(dm_ref, "dmRefIdent")
            dm_code = etree.SubElement(dm_ref_ident, "dmCode")
            for field_name, attr_name in DMC_FIELD_TO_ATTR_MAP.items():
                value = getattr(dmc_target, field_name, None)
                if value is not None and attr_name not in ["language", "issue", "inwork"]:
                    dm_code.set(attr_name, value)

            if not config.remove_issue_info_from_content_refs:
                issue_info = etree.SubElement(dm_ref_ident, "issueInfo")
                issue_info.set("issueNumber", dmc_target.issue)
                issue_info.set("inWork", dmc_target.inwork)

            if not config.remove_language_from_content_refs:
                lang_parts = dmc_target.language.split('-')
                if len(lang_parts) != 2:
                    lang_parts = dmc_target.language.split('_')
                if len(lang_parts) == 2:
                    language_element = etree.SubElement(dm_ref_ident, "language")
                    language_element.set("languageIsoCode", lang_parts[0].lower())
                    language_element.set("countryIsoCode", lang_parts[1].upper())

    content_section.append(refs_block)
    if config.create_referenced_applic_group and not config.remove_applic_ref_id_from_content_refs and len(referenced_applic_group) > 0:
        content_section.append(referenced_applic_group)

    container_element = etree.SubElement(content_section, "container")
    container_element.append(deepcopy(refs_block))

    format_container_tree(dmodule)
    header = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE dmodule []>\n'
    output_path = output_dir / container_dmc.to_filename(is_container=True)
    write_xml_file(dmodule, header, output_path, pretty_print=False)

def format_dmc(dm_code: etree._Element) -> str:
    """Formats a dmCode element as the DMC string used in filenames and URNs."""
    code = {k: (v or "").upper() for k, v in dm_code.attrib.items()}
    text = (f"DMC-{code.get('modelIdentCode', '')}-{code.get('systemDiffCode', '')}-{code.get('systemCode', '')}-"
            f"{code.get('subSystemCode', '')}{code.get('subSubSystemCode', '')}-{code.get('assyCode', '')}-"
            f"{code.get('disassyCode', '')}{code.get('disassyCodeVariant', '')}-"
            f"{code.get('infoCode', '')}{code.get('infoCodeVariant', '')}-{code.get('itemLocationCode', '')}")
    if code.get('learnCode'):
        text += f"-{code['learnCode']}{code.get('learnEventCode', '')}"
    return text

XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
# A DMC inside an xlink:href, optionally followed by issue/in-work.
HREF_DMC_PATTERN = re.compile(
    r"(?P<dmc>DMC(?:-[A-Z0-9]+){8,9})(?P<issue>_\d{3}-\d{2})?(?![A-Z0-9-])", re.IGNORECASE)

FRAGMENT_PATTERN = re.compile(r"#.*$", re.DOTALL)
PM_LANGUAGE_PATTERN = re.compile(r"PMC-.+_([A-Za-z]{2}[-_][A-Za-z]{2})\.xml", re.IGNORECASE)

def retarget_href(dm_ref: etree._Element, dm_code: etree._Element, container_dmc: Dmc) -> bool:
    """Points the xlink:href of a retargeted dmRef to the container. Returns True if it changed."""
    href = dm_ref.get(XLINK_HREF)
    match = HREF_DMC_PATTERN.search(href) if href else None
    if not match:
        return False
    issue = f"_{container_dmc.issue}-{container_dmc.inwork}" if match.group('issue') else ""
    new_href = href[:match.start()] + format_dmc(dm_code) + issue + FRAGMENT_PATTERN.sub("", href[match.end():])
    if new_href == href:
        return False
    dm_ref.set(XLINK_HREF, new_href)
    return True

def refers_to_fragment(dm_ref: etree._Element) -> bool:
    """True if the reference targets an element inside the module, which a container does not have."""
    href = dm_ref.get(XLINK_HREF) or ""
    match = HREF_DMC_PATTERN.search(href)
    return bool(dm_ref.get("referredFragment")) or bool(match and "#" in href[match.end():])

def dmc_from_reference(dm_ref_ident: etree._Element, source_language: str) -> Dmc:
    """Builds the referenced Dmc; a missing language is inherited from the source module."""
    dm_code = dm_ref_ident.find("dmCode")
    code = {k: v.upper() for k, v in dm_code.attrib.items()}
    lang_elem = dm_ref_ident.find("language")
    language = source_language
    if lang_elem is not None and lang_elem.get("languageIsoCode") and lang_elem.get("countryIsoCode"):
        language = f"{lang_elem.get('languageIsoCode')}-{lang_elem.get('countryIsoCode')}"
    issue_info = dm_ref_ident.find("issueInfo")
    return Dmc(
        model_ident_code=code.get("modelIdentCode"), system_diff_code=code.get("systemDiffCode"),
        system_code=code.get("systemCode"), sub_system_code=code.get("subSystemCode"),
        sub_sub_system_code=code.get("subSubSystemCode"), assy_code=code.get("assyCode"),
        disassy_code=code.get("disassyCode"), disassy_code_variant=code.get("disassyCodeVariant"),
        info_code=code.get("infoCode"), info_code_variant=code.get("infoCodeVariant"),
        item_location_code=code.get("itemLocationCode"), language=language,
        issue=(issue_info.get("issueNumber") if issue_info is not None else None) or "000",
        inwork=(issue_info.get("inWork") if issue_info is not None else None) or "00",
        learn_code=code.get("learnCode"), learn_event_code=code.get("learnEventCode")
    )

def update_address_items(dm_ref: etree._Element, title_xml: Optional[bytes]):
    """Makes the title and date shown with a retargeted reference describe the container."""
    items = dm_ref.find("dmRefAddressItems")
    if items is None:
        return
    title = items.find("dmTitle")
    if title is not None and title_xml is not None:
        new_title = etree.fromstring(title_xml)
        new_title.tail = title.tail
        items.replace(title, new_title)
    elif title is not None:
        remove_element_preserve_whitespace(items, title)
    issue_date = items.find("issueDate")
    if issue_date is not None:
        issue_date.set("year", config.container_issue_year)
        issue_date.set("month", config.container_issue_month)
        issue_date.set("day", config.container_issue_day)

def retarget_reference(dm_ref: etree._Element, source_language: str, container_map: Dict[Tuple, Dmc],
                       container_titles: Dict[Tuple, Optional[bytes]]) -> Tuple[Optional[Dmc], bool]:
    """
    Points a dmRef to the container if its target is a member of one.
    Returns (container the reference points to or None, whether anything changed).
    """
    dm_ref_ident = dm_ref.find("dmRefIdent")
    ref_dmc = dmc_from_reference(dm_ref_ident, source_language)
    container_dmc = container_map.get(ref_dmc.get_module_key())
    if container_dmc is None:
        return None, False
    if ref_dmc.get_module_key() == container_dmc.get_module_key():
        return container_dmc, retarget_href(dm_ref, dm_ref_ident.find("dmCode"), container_dmc)
    if refers_to_fragment(dm_ref):
        if not config.retarget_fragment_refs:
            return None, False
        dm_ref.attrib.pop("referredFragment", None)

    dm_code = dm_ref_ident.find("dmCode")
    dm_code.set("systemDiffCode", container_dmc.system_diff_code)
    dm_code.set("disassyCodeVariant", container_dmc.disassy_code_variant)
    dm_code.set("infoCode", container_dmc.info_code)
    dm_code.set("infoCodeVariant", container_dmc.info_code_variant)
    dm_code.attrib.pop("learnCode", None)
    dm_code.attrib.pop("learnEventCode", None)
    retarget_href(dm_ref, dm_code, container_dmc)
    update_address_items(dm_ref, container_titles.get(container_dmc.get_module_key()))
    return container_dmc, True

def set_container_issue(dm_ref_ident: etree._Element, container_dmc: Dmc) -> bool:
    """Aligns an existing issueInfo with the container the reference points to."""
    issue_info = dm_ref_ident.find("issueInfo")
    if issue_info is None or (issue_info.get("issueNumber"), issue_info.get("inWork")) == (
            container_dmc.issue, container_dmc.inwork):
        return False
    issue_info.set("issueNumber", container_dmc.issue)
    issue_info.set("inWork", container_dmc.inwork)
    return True

def update_pm_tree(tree: etree._Element, language: str, container_map: Dict[Tuple, Dmc],
                   container_titles: Dict[Tuple, Optional[bytes]]) -> bool:
    """Retargets the entries of a publication module; entries that become identical are merged."""
    changed = False
    seen: Dict[int, Set[Tuple]] = {}
    parents = []
    for dm_ref in tree.findall("./content//dmRef"):
        if dm_ref.find("dmRefIdent/dmCode") is None:
            continue
        container_dmc, ref_changed = retarget_reference(dm_ref, language, container_map, container_titles)
        if container_dmc is None:
            continue
        changed |= ref_changed | set_container_issue(dm_ref.find("dmRefIdent"), container_dmc)
        parent = dm_ref.getparent()
        parents.append(parent)  # keeps the proxy alive so that id() stays unique
        keys = seen.setdefault(id(parent), set())
        if container_dmc.get_module_key() in keys:
            remove_element_preserve_whitespace(parent, dm_ref)
            changed = True
        keys.add(container_dmc.get_module_key())
    return changed

def update_dm_references(source_path: Path, container_map: Dict[Tuple, Dmc], output_dirs: Dict[str, Path],
                         container_titles: Optional[Dict[Tuple, Optional[bytes]]] = None):
    """
    Processes a single source file, updates its references, cleans up elements based on compliance
    settings, and saves it to the correct output folder. container_map maps the module key of every
    container member to its container. Files needing no change are copied byte for byte.
    """
    container_titles = container_titles or {}
    source_dmc = parse_dmc_from_filename(source_path.name)
    pm_match = PM_LANGUAGE_PATTERN.fullmatch(source_path.name) if config.update_pm_references else None
    if source_dmc is None and pm_match is None:
        shutil.copyfile(source_path, output_dirs["unchanged"] / source_path.name)
        return

    header, tree = read_xml_file(source_path)
    if tree is None:
        raise ValueError(f"Cannot parse source {source_path}")

    is_file_changed = False
    content_elem = tree.find(".//content")
    if source_dmc is None:
        is_file_changed = update_pm_tree(tree, pm_match.group(1).replace('_', '-'), container_map, container_titles)
    elif content_elem is not None:
        # 1. Process all dmRefs under content
        for dm_ref in content_elem.findall(".//dmRef"):
            if config.remove_applic_ref_id_from_content_refs and dm_ref.attrib.pop("applicRefId", None) is not None:
                is_file_changed = True

            dm_ref_ident = dm_ref.find("dmRefIdent")
            if dm_ref_ident is None or dm_ref_ident.find("dmCode") is None:
                continue
            container_dmc, ref_changed = retarget_reference(dm_ref, source_dmc.language, container_map, container_titles)
            is_file_changed |= ref_changed

            removals = [tag for tag, enabled in (
                ("issueInfo", config.remove_issue_info_from_content_refs),
                ("language", config.remove_language_from_content_refs),
                ("identExtension", config.remove_ident_extension_from_content_refs)) if enabled]
            for tag in removals:
                elem = dm_ref_ident.find(tag)
                if elem is not None:
                    remove_element_preserve_whitespace(dm_ref_ident, elem)
                    is_file_changed = True
            if container_dmc is not None:
                is_file_changed |= set_container_issue(dm_ref_ident, container_dmc)

        # 2. Process all pmRefs under content for issueInfo removal
        if config.remove_issue_info_from_content_refs:
            pm_ref_idents = content_elem.findall(".//pmRefIdent")
            for pm_ref_ident in pm_ref_idents:
                issue_info = pm_ref_ident.find("issueInfo")
                if issue_info is not None:
                    remove_element_preserve_whitespace(pm_ref_ident, issue_info)
                    is_file_changed = True

    if is_file_changed:
        logging.info(f"Processed {source_path.name}: references/attributes updated/cleaned.")
        write_xml_file(tree, header, output_dirs["changed"] / source_path.name, pretty_print=False)
    else:
        logging.info(f"Processed {source_path.name}: no changes needed.")
        shutil.copyfile(source_path, output_dirs["unchanged"] / source_path.name)

# --- Validation Functions ---

@dataclass
class LinkTargets:
    """Available link targets: exact lowercase filenames and issue-independent module keys."""
    filenames: Set[str]
    module_keys: Set[Tuple]

    def contains(self, ref_dmc: Dmc, has_issue_info: bool) -> bool:
        if has_issue_info:
            return ref_dmc.to_filename().lower() in self.filenames
        return ref_dmc.get_module_key() in self.module_keys

def index_link_targets(files: List[Path]) -> LinkTargets:
    dmcs = (parse_dmc_from_filename(f.name) for f in files)
    return LinkTargets({f.name.lower() for f in files}, {d.get_module_key() for d in dmcs if d})

def run_validation(all_files: List[Path], container_map: Dict[Tuple, Dmc],
                   input_files: Optional[List[Path]] = None) -> List[ValidationIssue]:
    """
    Runs all validation checks in parallel and returns a list of issues.
    When input_files is given, a link whose target was already missing there is
    reported as a warning; a target lost or not generated by the run stays an error.
    """
    issues = []
    targets = index_link_targets(all_files)
    input_targets = index_link_targets(input_files) if input_files is not None else None
    generated = {dmc.get_module_key() for dmc in container_map.values()}

    state = {"targets": targets, "container_map": container_map, "input_targets": input_targets, "generated": generated}
    for path, file_issues, error in run_tasks("task_validate", all_files, state):
        if error:
            logging.error(f"Error during validation of {path.name}: {error}")
            file_issues = [ValidationIssue(source_file=path.name, line_number=0, severity="ERROR",
                                           problem_type="VALIDATION_ERROR", details=error)]
        issues.extend(file_issues)

    return sorted(issues, key=lambda i: (i.source_file, i.line_number, i.problem_type, i.details))

def validate_single_dm(file_path: Path, targets: LinkTargets, container_map: Dict[Tuple, Dmc],
                       input_targets: Optional[LinkTargets] = None,
                       generated: Optional[Set[Tuple]] = None) -> List[ValidationIssue]:
    """Performs all validation checks for a single data module."""
    issues = []
    _, tree = read_xml_file(file_path)
    if tree is None:
        return [ValidationIssue(
            source_file=file_path.name, line_number=0, severity="ERROR",
            problem_type="XML_PARSE_ERROR", details="Failed to read or parse XML file."
        )]

    file_dmc = parse_dmc_from_filename(file_path.name)
    is_container = is_container_tree(tree)
    source_language = file_dmc.language if file_dmc else "en-US"

    dm_refs = tree.findall(".//dmRef")
    for dm_ref in dm_refs:
        dm_code = dm_ref.find(".//dmRefIdent/dmCode")
        if dm_code is None:
            continue

        try:
            # Check whether reference is in content vs identAndStatusSection
            is_in_content = False
            curr = dm_ref.getparent()
            while curr is not None:
                if curr.tag == 'content':
                    is_in_content = True
                    break
                curr = curr.getparent()

            issue_info_elem = dm_ref.find(".//issueInfo")
            has_issue_info = (issue_info_elem is not None and issue_info_elem.get("issueNumber") is not None)

            ref_dmc = dmc_from_reference(dm_ref.find("dmRefIdent"), source_language)

            href_match = HREF_DMC_PATTERN.search(dm_ref.get(XLINK_HREF) or "")
            if href_match and href_match.group('dmc').upper() != format_dmc(dm_code):
                issues.append(ValidationIssue(
                    source_file=file_path.name, line_number=dm_ref.sourceline or 0,
                    severity="WARNING", problem_type="HREF_MISMATCH",
                    details=f"xlink:href names '{href_match.group('dmc')}' but dmCode is '{format_dmc(dm_code)}'."
                ))

            # 1. Check for Broken Links
            if not targets.contains(ref_dmc, has_issue_info):
                ref_label = ref_dmc.to_filename() if has_issue_info else (
                    f"DMC-{ref_dmc.model_ident_code}-{ref_dmc.system_diff_code}-"
                    f"{ref_dmc.system_code}-{ref_dmc.sub_system_code}{ref_dmc.sub_sub_system_code}-"
                    f"{ref_dmc.assy_code}-{ref_dmc.disassy_code}{ref_dmc.disassy_code_variant}-"
                    f"{ref_dmc.info_code}{ref_dmc.info_code_variant}-{ref_dmc.item_location_code}"
                )
                preexisting = (input_targets is not None
                               and not input_targets.contains(ref_dmc, has_issue_info)
                               and ref_dmc.get_module_key() not in (generated or ()))
                issues.append(ValidationIssue(
                    source_file=file_path.name, line_number=dm_ref.sourceline or 0,
                    severity="WARNING" if preexisting else "ERROR",
                    problem_type="PREEXISTING_BROKEN_LINK" if preexisting else "BROKEN_LINK",
                    details=(f"Reference to '{ref_label}' was already missing from the input." if preexisting
                             else f"Reference to '{ref_label}' not found in file set.")
                ))
                continue

            # 2. Check for Incorrect References (points to child instead of container)
            # Only checked for regular (non-container) Data Modules within the content section
            if file_dmc is not None and not is_container and is_in_content:
                container_dmc = container_map.get(ref_dmc.get_module_key())
                if (container_dmc is not None and container_dmc.get_module_key() != ref_dmc.get_module_key()
                        and (config.retarget_fragment_refs or not refers_to_fragment(dm_ref))):
                    issues.append(ValidationIssue(
                        source_file=file_path.name, line_number=dm_ref.sourceline or 0,
                        severity="WARNING", problem_type="INCORRECT_REFERENCE",
                        details=f"Reference should point to container '{container_dmc.to_filename(True)}'."
                    ))

        except (TypeError, AttributeError) as e:
            logging.debug(f"Could not validate a dmRef in {file_path.name} due to missing attributes: {e}")

    if not issues:
        issues.append(ValidationIssue(
            source_file=file_path.name, line_number=0, severity="OK",
            problem_type="VALIDATION_PASSED", details="No issues found."
        ))

    return issues

def generate_html_report(issues: List[ValidationIssue], log_dir: Path, scanned_files_count: int):
    """Generates a self-contained, filterable HTML report from the list of issues."""
    report_path = log_dir / "validation_report.html"
    logging.info(f"Generating HTML validation report at: {report_path}")

    # HTML parses script end tags before JavaScript parses string literals.
    issues_json = json.dumps([asdict(issue) for issue in issues]).replace("<", "\\u003c")

    html_template = f"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>S1000D Validation Report</title>
    <style>
        body {{ margin: 2rem; color: #1f2937; background: #f3f4f6; }}
        table {{ width: 100%; border-collapse: collapse; background: white; }}
        th, td {{ padding: .65rem; border: 1px solid #d1d5db; text-align: left; }}
        select, input {{ padding: .4rem; margin: .4rem 0; }}
        #summary {{ display: flex; gap: 2rem; }}
        body {{ font-family: sans-serif; }}
        .severity-error {{ background-color: #fecaca; }}
        .severity-warning {{ background-color: #fef08a; }}
        .severity-ok {{ background-color: #dcfce7; }}
        th {{ position: sticky; top: 0; background-color: #f3f4f6; }}
    </style>
</head>
<body class="bg-gray-100 text-gray-800 p-4 md:p-8">

    <div class="max-w-7xl mx-auto bg-white p-6 rounded-lg shadow-lg">
        <h1 class="text-3xl font-bold mb-2 text-gray-700">S1000D Validation Report</h1>
        <p class="text-gray-500 mb-6">Generated on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>

        <!-- Summary -->
        <div id="summary" class="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
            <div class="bg-green-100 p-4 rounded-lg text-center">
                <p class="text-2xl font-bold" id="total-passed">0</p>
                <p class="text-green-800">Passed</p>
            </div>
            <div class="bg-red-200 p-4 rounded-lg text-center">
                <p class="text-2xl font-bold" id="total-errors">0</p>
                <p class="text-red-800">Errors</p>
            </div>
            <div class="bg-yellow-100 p-4 rounded-lg text-center">
                <p class="text-2xl font-bold" id="total-warnings">0</p>
                <p class="text-yellow-800">Warnings</p>
            </div>
             <div class="bg-blue-100 p-4 rounded-lg text-center">
                <p class="text-2xl font-bold" id="total-files">{scanned_files_count}</p>
                <p class="text-blue-800">Total Files Scanned</p>
            </div>
        </div>

        <!-- Filters -->
        <div class="flex flex-wrap gap-4 mb-4 items-center bg-gray-50 p-4 rounded-lg">
            <h3 class="text-lg font-semibold mr-4">Filters:</h3>
            <div>
                <label for="severity-filter" class="block text-sm font-medium text-gray-700">Severity</label>
                <select id="severity-filter" class="mt-1 block w-full pl-3 pr-10 py-2 text-base border-gray-300 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm rounded-md">
                    <option value="all">All</option>
                    <option value="OK">OK</option>
                    <option value="ERROR">Error</option>
                    <option value="WARNING">Warning</option>
                </select>
            </div>
            <div>
                <label for="type-filter" class="block text-sm font-medium text-gray-700">Problem Type</label>
                <select id="type-filter" class="mt-1 block w-full pl-3 pr-10 py-2 text-base border-gray-300 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm rounded-md">
                    <option value="all">All</option>
                </select>
            </div>
             <div class="flex-grow">
                <label for="search-filter" class="block text-sm font-medium text-gray-700">Search Details / File</label>
                <input type="text" id="search-filter" placeholder="Search..." class="mt-1 block w-full pl-3 pr-4 py-2 text-base border-gray-300 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm rounded-md">
            </div>
        </div>

        <!-- Results Table -->
        <div class="overflow-y-auto" style="max-height: 60vh;">
            <table class="min-w-full divide-y divide-gray-200">
                <thead class="bg-gray-50">
                    <tr>
                        <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Source File</th>
                        <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Line</th>
                        <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Severity</th>
                        <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Problem Type</th>
                        <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Details</th>
                    </tr>
                </thead>
                <tbody id="results-table" class="bg-white divide-y divide-gray-200">
                    <!-- Rows will be injected by JavaScript -->
                </tbody>
            </table>
        </div>
    </div>

    <script>
        const issues = {issues_json};

        const tableBody = document.getElementById('results-table');
        const severityFilter = document.getElementById('severity-filter');
        const typeFilter = document.getElementById('type-filter');
        const searchFilter = document.getElementById('search-filter');

        function escapeHtml(text) {{
            if (!text && text !== 0) return '';
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }}

        function populateTypeFilter() {{
            const types = [...new Set(issues.map(issue => issue.problem_type))];
            types.sort().forEach(type => {{
                const option = document.createElement('option');
                option.value = type;
                option.textContent = type.replace(/_/g, ' ').replace(/\\b\\w/g, l => l.toUpperCase());
                typeFilter.appendChild(option);
            }});
        }}

        function updateSummary(filteredIssues) {{
            document.getElementById('total-passed').textContent = issues.filter(i => i.severity === 'OK').length;
            document.getElementById('total-errors').textContent = issues.filter(i => i.severity === 'ERROR').length;
            document.getElementById('total-warnings').textContent = issues.filter(i => i.severity === 'WARNING').length;
        }}

        function renderTable(data) {{
            tableBody.innerHTML = '';
            if (data.length === 0) {{
                tableBody.innerHTML = '<tr><td colspan="5" class="text-center py-4 text-gray-500">No issues found matching the criteria.</td></tr>';
                return;
            }}
            data.forEach(issue => {{
                const row = document.createElement('tr');
                row.className = `severity-${{issue.severity.toLowerCase()}}`;
                row.innerHTML = `
                    <td class="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">${{escapeHtml(issue.source_file)}}</td>
                    <td class="px-6 py-4 whitespace-nowrap text-sm text-gray-500">${{issue.line_number || '-'}}</td>
                    <td class="px-6 py-4 whitespace-nowrap text-sm font-bold text-gray-700">${{escapeHtml(issue.severity)}}</td>
                    <td class="px-6 py-4 whitespace-nowrap text-sm text-gray-500">${{escapeHtml(issue.problem_type)}}</td>
                    <td class="px-6 py-4 text-sm text-gray-600">${{escapeHtml(issue.details)}}</td>
                `;
                tableBody.appendChild(row);
            }});
        }}

        function applyFilters() {{
            const severity = severityFilter.value;
            const type = typeFilter.value;
            const search = searchFilter.value.toLowerCase();

            const filtered = issues.filter(issue => {{
                const severityMatch = severity === 'all' || issue.severity === severity;
                const typeMatch = type === 'all' || issue.problem_type === type;
                const searchMatch = search === '' ||
                                    issue.details.toLowerCase().includes(search) ||
                                    issue.source_file.toLowerCase().includes(search);
                return severityMatch && typeMatch && searchMatch;
            }});

            renderTable(filtered);
            updateSummary(issues);
        }}

        severityFilter.addEventListener('change', applyFilters);
        typeFilter.addEventListener('change', applyFilters);
        searchFilter.addEventListener('input', applyFilters);

        populateTypeFilter();
        applyFilters();
    </script>

</body>
</html>
    """
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(html_template)
    logging.info("HTML report generation complete.")


# --- Parallel Execution ---
# Below this number of files, starting worker processes costs more than it saves.
MIN_FILES_FOR_PROCESSES = 300
_task_state: Dict[str, Any] = {}

def task_scan(path: Path) -> ModuleInfo:
    return scan_module(path)

def task_create_container(plan: ContainerPlan):
    create_container_dm(plan, _task_state["output_dirs"]["new_container"])

def task_update(path: Path):
    update_dm_references(path, _task_state["container_map"], _task_state["output_dirs"], _task_state["titles"])

def task_validate(path: Path) -> List[ValidationIssue]:
    return validate_single_dm(path, _task_state["targets"], _task_state["container_map"],
                              _task_state["input_targets"], _task_state["generated"])

class _RecordCollector(logging.Handler):
    """Collects log records in a worker so that the main process can write them."""
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        record.msg, record.args = record.getMessage(), None
        record.exc_info = None
        self.records.append(record)

def _init_worker(script_config: ScriptConfig, state: Dict[str, Any], log_level: int):
    global config, _task_state
    config, _task_state = script_config, state
    logging.getLogger().setLevel(log_level)

def _run_one(task_name: str, item) -> Tuple[Any, Any, Optional[str]]:
    try:
        return item, globals()[task_name](item), None
    except Exception as e:
        return item, None, str(e) or type(e).__name__

def _run_chunk(task_name: str, items: List) -> Tuple[List[Tuple[Any, Any, Optional[str]]], List[logging.LogRecord]]:
    collector = _RecordCollector()
    logging.getLogger().handlers = [collector]
    return [_run_one(task_name, item) for item in items], collector.records

def run_tasks(task_name: str, items: List, state: Dict[str, Any]) -> List[Tuple[Any, Any, Optional[str]]]:
    """
    Runs a task for every item and returns (item, result, error message) in input order.
    Parsing holds the GIL, so threads do not help; large inputs use worker processes.
    """
    global _task_state
    workers = min(config.max_workers or os.cpu_count() or 1, 61)  # 61 is the limit on Windows
    if workers == 1 or len(items) < MIN_FILES_FOR_PROCESSES:
        _task_state = state
        return [_run_one(task_name, item) for item in items]

    size = max(1, min(100, len(items) // (workers * 4)))
    chunks = [items[i:i + size] for i in range(0, len(items), size)]
    results = []
    with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn"), _init_worker,
                             (config, state, logging.getLogger().level)) as executor:
        for chunk_results, records in executor.map(_run_chunk, [task_name] * len(chunks), chunks):
            results.extend(chunk_results)
            for record in records:
                logging.getLogger().handle(record)
    return results


# --- Transactional Publication ---
JOURNAL_NAME = ".publish_journal.json"
LOCK_NAME = ".publish.lock"

class PublicationError(RuntimeError):
    """The output directory is in use or could not be updated."""

@contextmanager
def output_lock(root: Path):
    """
    Holds an exclusive lock on the output directory. The operating system releases it when
    the process ends, so a crash never leaves a stale lock.
    """
    path = root / LOCK_NAME
    while True:
        handle = open(path, 'a+b')
        try:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            handle.close()
            raise PublicationError(f"Another run is using the output directory {root}.") from e
        # The previous owner may have removed the file between open and lock.
        if path.exists() and os.path.samestat(os.fstat(handle.fileno()), path.stat()):
            break
        handle.close()
    try:
        yield
    finally:
        if os.name != 'nt':
            path.unlink()
        handle.close()
        if os.name == 'nt':
            try:
                path.unlink()
            except OSError:
                pass  # another run has already opened it

def retry_on_windows(action, *args):
    """Virus scanners and indexers briefly block files on Windows; other errors are final."""
    for delay in (0.1, 0.3, 1, 3, None):
        try:
            return action(*args)
        except PermissionError:
            if delay is None or os.name != 'nt':
                raise
            time.sleep(delay)

def write_journal(root: Path, journal: Dict[str, Any]):
    """Replaces the journal atomically and durably."""
    temporary = root / (JOURNAL_NAME + ".tmp")
    with temporary.open('w', encoding='utf-8') as f:
        json.dump(journal, f)
        f.flush()
        os.fsync(f.fileno())
    retry_on_windows(os.replace, temporary, root / JOURNAL_NAME)

def remove_tree(path: Path):
    """Deletes a directory created by this script, including read-only files."""
    if not path.exists():
        return
    for entry in [path, *path.rglob("*")]:
        if not entry.is_symlink() and not os.access(entry, os.W_OK):
            entry.chmod(0o700 if entry.is_dir() else 0o600)
    retry_on_windows(shutil.rmtree, path)

def finish_transaction(root: Path, journal: Dict[str, Any]):
    """
    Brings the output into a consistent state from any point of a publication: an unfinished
    one is rolled back, a committed one only needs its temporary directories removed.
    """
    stage, backup = root / journal["stage"], root / journal["backup"]
    for path, prefix in ((stage, '.staging_'), (backup, '.backup_')):
        if path.resolve().parent != root or not path.name.startswith(prefix):
            raise PublicationError(f"Unsafe path in {root / JOURNAL_NAME}: {path}")
    if journal["state"] == "publishing":
        for name in reversed(journal["categories"]):
            destination, old, new = root / name, backup / name, stage / name
            replaced = old.exists() or name not in journal["existing"]
            if destination.exists() and replaced and not new.exists():
                retry_on_windows(destination.rename, new)
            if old.exists():
                retry_on_windows(old.rename, destination)
        journal = {**journal, "state": "rolled_back"}
        write_journal(root, journal)
    remove_tree(stage)
    remove_tree(backup)
    (root / JOURNAL_NAME).unlink()

def recover_interrupted_run(root: Path):
    """Completes or rolls back what a crashed run left behind."""
    path = root / JOURNAL_NAME
    if not path.exists():
        return
    try:
        journal = json.loads(path.read_text(encoding='utf-8'))
        logging.warning(f"A previous run was interrupted (state: {journal['state']}). Restoring a consistent output.")
        finish_transaction(root, journal)
    except (OSError, ValueError, KeyError) as e:
        raise PublicationError(f"Cannot recover the interrupted run in {root}: {e}. "
                               f"Do not delete its .backup_ directory.") from e

def flush_files(directory: Path):
    """Forces file contents to disk so that a power failure after publication cannot lose them."""
    def flush(path):
        with path.open('r+b') as f:
            os.fsync(f.fileno())
    with ThreadPoolExecutor(max_workers=16) as executor:
        list(executor.map(flush, [p for p in directory.rglob("*") if p.is_file()]))

@contextmanager
def staged_output(destinations):
    """
    Yields staging directories and publishes them when the block succeeds. Until the journal
    says "committed", every failure or crash leads back to the previous output.
    """
    root = next(iter(destinations.values())).parent.resolve()
    root.mkdir(parents=True, exist_ok=True)
    for destination in destinations.values():
        if destination.resolve().parent != root:
            raise PublicationError(f"Unsafe output category: {destination}")
    with output_lock(root):
        recover_interrupted_run(root)
        run_id = uuid.uuid4().hex
        journal = {"state": "staging", "stage": f".staging_{run_id}", "backup": f".backup_{run_id}",
                   "categories": [d.name for d in destinations.values()], "existing": []}
        stage, backup = root / journal["stage"], root / journal["backup"]
        staged = {key: stage / path.name for key, path in destinations.items()}
        write_journal(root, journal)
        try:
            for path in (stage, backup, *staged.values()):
                path.mkdir()
            yield staged

            if config.flush_output_to_disk:
                flush_files(stage)
            journal = {**journal, "state": "publishing",
                       "existing": [d.name for d in destinations.values() if d.exists()]}
            write_journal(root, journal)
            for key, destination in destinations.items():
                if destination.exists():
                    retry_on_windows(destination.rename, backup / destination.name)
                retry_on_windows(staged[key].rename, destination)
            committed = {**journal, "state": "committed"}
            write_journal(root, committed)
            journal = committed
        except BaseException:
            try:
                finish_transaction(root, journal)
            except Exception:
                logging.exception(f"Rollback failed. The next run retries it; previous output is kept in {backup}")
            raise
        try:
            finish_transaction(root, journal)
        except OSError as e:
            logging.warning(f"Output is published, but temporary files remain and are removed by the next run: {e}")


# --- Main Workflow ---
def make_container_dmc(members: List[ModuleInfo], existing_issue: Optional[Tuple[int, int]]) -> Dmc:
    """Derives the container identity from the first member and an already existing container."""
    base = members[0].dmc
    issue, inwork = config.container_issue_number, config.container_inwork_number
    if existing_issue is not None and config.existing_container_issue == "increment":
        issue, inwork = f"{max(existing_issue[0] + 1, int(issue)):03}", "00"
        if len(issue) > 3:
            raise ValueError("the existing container has reached issue 999")
    return replace(
        base, system_diff_code=config.container_default_sdc, disassy_code_variant=config.container_default_dcv,
        info_code=config.container_info_code if config.use_config_info_code else base.info_code,
        info_code_variant="A" if config.use_config_info_code else base.info_code_variant,
        issue=issue, inwork=inwork, learn_code=None, learn_event_code=None)

def plan_containers(infos: List[ModuleInfo], create_single: bool) -> Tuple[List[ContainerPlan], List[ValidationIssue]]:
    """Plans every container and returns the plans plus one issue for each group that cannot be merged."""
    applic_index = ApplicabilityIndex()
    existing: Dict[Tuple, Tuple[int, int]] = {}
    for info in infos:
        applic_index.add(info)
        if info.is_container:
            key = info.dmc.get_grouping_key(use_container_info_code=True)
            existing[key] = max(existing.get(key, (0, 0)), info.dmc.issue_value())

    plans, conflicts = [], []
    for key, members in group_modules(infos, create_single).items():
        try:
            plans.append(plan_container(members, make_container_dmc(members, existing.get(key)), applic_index))
        except ValueError as e:
            conflicts.append(ValidationIssue(
                source_file=members[0].path.name, line_number=0,
                severity="ERROR" if config.on_group_conflict == "abort" else "WARNING",
                problem_type="GROUP_CONFLICT", details=f"No container possible for this group: {e}."))
    return plans, conflicts

def scan_input(input_dir: Path) -> Tuple[List[ModuleInfo], List[str]]:
    """Parses all input files and returns their metadata plus everything that rules out a run."""
    infos, errors, seen_names = [], [], {}
    for path, info, error in run_tasks("task_scan", list_xml_files(input_dir), {}):
        previous = seen_names.setdefault(path.name.casefold(), path)
        if previous is not path:
            errors.append(f"Duplicate output filename: {previous} and {path}")
        if error or info.error:
            errors.append(info.error if info else f"{path}: {error}")
        if info:
            infos.append(info)
    return infos, errors

def verify_staged_output(infos: List[ModuleInfo], replaced: Set[str], plans: List[ContainerPlan],
                         staged: Dict[str, Path]) -> List[str]:
    """Checks that nothing was lost or duplicated and that the input did not change during the run."""
    problems = []
    unchanged, changed, containers = ({p.name for p in staged[key].iterdir()}
                                      for key in ("unchanged", "changed", "new_container"))
    expected = {i.path.name for i in infos} - replaced
    for label, names in (("missing from the output", expected - unchanged - changed),
                         ("unexpected in the output", (unchanged | changed) - expected),
                         ("in two output categories", unchanged & changed),
                         ("container not generated", {p.dmc.to_filename(True) for p in plans} - containers)):
        problems.extend(f"{name}: {label}" for name in sorted(names))
    for info in infos:
        try:
            is_same = file_fingerprint(info.path) == info.fingerprint
        except OSError:
            is_same = False
        if not is_same:
            problems.append(f"{info.path.name}: input file was changed or removed during the run")
    return problems

def generate_and_publish(infos: List[ModuleInfo], plans: List[ContainerPlan], container_map: Dict[Tuple, Dmc],
                         conflicts: List[ValidationIssue], output_dirs: Dict[str, Path], logs_dir: Path):
    """Generates everything in staging, validates it and publishes it as one transaction."""
    replaced_keys = {p.members[0].dmc.get_grouping_key(use_container_info_code=True) for p in plans}
    replaced = {i.path.name for i in infos
                if i.is_container and i.dmc.get_grouping_key(use_container_info_code=True) in replaced_keys}
    for name in sorted(replaced):
        logging.info(f"Existing container {name} is replaced by a newly generated one.")

    with staged_output(output_dirs) as staged:
        state = {"output_dirs": staged, "container_map": container_map,
                 "titles": {p.dmc.get_module_key(): p.members[0].title for p in plans}}

        def require_success(task_name, items, label):
            errors = [error for _, _, error in run_tasks(task_name, items, state) if error]
            for error in errors:
                logging.error(f"An error occurred during {label}: {error}")
            if errors:
                raise PublicationError(f"{len(errors)} error(s) during {label}.")

        require_success("task_create_container", plans, "container generation")
        for info in infos:
            if info.is_container and info.path.name not in replaced:
                shutil.copyfile(info.path, staged["unchanged"] / info.path.name)
        require_success("task_update", [i.path for i in infos if not i.is_container], "reference update")

        problems = verify_staged_output(infos, replaced, plans, staged)
        for problem in problems:
            logging.error(problem)
        if problems:
            raise PublicationError(f"{len(problems)} completeness error(s).")

        logging.info("Validating the staged output...")
        output_files = [f for d in staged.values() for f in list_xml_files(d)]
        issues = conflicts + scan_warnings(infos) + run_validation(output_files, container_map, [i.path for i in infos])
        generate_html_report(issues, logs_dir, len(output_files))
        error_count = sum(i.severity == "ERROR" for i in issues)
        if error_count:
            raise PublicationError(f"{error_count} validation error(s). See {logs_dir / 'validation_report.html'}")

    warning_count = sum(i.severity == "WARNING" for i in issues)
    logging.info(f"Published {len(output_files)} files to {output_dirs['unchanged'].parent} "
                 f"with {warning_count} warning(s).")

def scan_warnings(infos: List[ModuleInfo]) -> List[ValidationIssue]:
    return [ValidationIssue(source_file=i.path.name, line_number=0, severity="WARNING",
                            problem_type="IDENTITY_MISMATCH", details=i.warning) for i in infos if i.warning]

def fail(message: str):
    logging.error(message)
    sys.exit(1)

def main():
    """Main function to drive the script execution."""
    parser = argparse.ArgumentParser(description="S1000D Container Generation and Reference Update Script.")
    parser.add_argument("input_dir", type=Path, help="Path to the input directory containing source data modules.")
    parser.add_argument("output_dir", type=Path, help="Path to the output directory where new and modified files will be saved.")
    parser.add_argument("-c", "--config", type=Path, default=None, help="Path to the JSON configuration file. Default: ./container_config.json, or built-in defaults if it does not exist.")
    parser.add_argument("--logs_dir", type=Path, default=Path("./logs"), help="Path to the directory for log files.")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging.")
    parser.add_argument("--validate-input", action="store_true", help="Validate input without changing XML files. Writes logs and a validation report.")
    parser.add_argument("--create-single-dm-containers", action="store_true", help="Create a container even for single, non-grouped data modules. Overrides the config variable.")
    parser.add_argument("--update-pm-references", action=argparse.BooleanOptionalAction, default=None, help="Make publication modules (PMC-*) reference the containers, or leave them unchanged. Overrides the config variable.")

    args = parser.parse_args()

    # Logging comes first so that configuration problems are logged as well.
    setup_logging(args.logs_dir, args.debug)

    global config
    config_path = args.config or Path("./container_config.json")
    try:
        if args.config is None and not config_path.is_file():
            logging.warning(f"No configuration file at {config_path}. Using built-in defaults.")
            config = ScriptConfig()
        else:
            config = ScriptConfig.load_from_file(config_path)
    except ConfigError as e:
        fail(f"Configuration error: {e} Nothing was published.")
    if args.update_pm_references is not None:
        config.update_pm_references = args.update_pm_references
    logging.info(f"Publication modules: {'reference the containers' if config.update_pm_references else 'unchanged'}")

    if not args.input_dir.is_dir():
        fail(f"Input directory not found: {args.input_dir}")
    resolved_input, resolved_output = args.input_dir.resolve(), args.output_dir.resolve()
    if (resolved_input == resolved_output or resolved_input in resolved_output.parents
            or resolved_output in resolved_input.parents):
        fail(f"Input and output directory must not contain each other: {args.input_dir}, {args.output_dir}")

    logging.info(f"Input directory: {args.input_dir}")
    infos, input_errors = scan_input(args.input_dir)
    if input_errors and not args.validate_input:
        for error in input_errors:
            logging.error(error)
        fail(f"Nothing was published: {len(input_errors)} input error(s).")
    if not infos:
        fail(f"Nothing was published: no XML files found in {args.input_dir}.")

    create_single = config.create_container_for_single_dms or args.create_single_dm_containers
    plans, conflicts = plan_containers([i for i in infos if not i.error], create_single)
    for conflict in conflicts:
        logging.log(logging.ERROR if conflict.severity == "ERROR" else logging.WARNING,
                    f"{conflict.source_file}: {conflict.details}")

    # Every module key that belongs to a container, including the container itself and its predecessors.
    container_map: Dict[Tuple, Dmc] = {}
    by_group = {p.members[0].dmc.get_grouping_key(use_container_info_code=True): p.dmc for p in plans}
    for plan in plans:
        container_map[plan.dmc.get_module_key()] = plan.dmc
        for member in plan.members:
            container_map[member.dmc.get_module_key()] = plan.dmc
    for info in infos:
        if info.is_container:
            successor = by_group.get(info.dmc.get_grouping_key(use_container_info_code=True))
            if successor:
                container_map.setdefault(info.dmc.get_module_key(), successor)

    if args.validate_input:
        input_issues = [ValidationIssue(source_file="", line_number=0, severity="ERROR",
                                        problem_type="INPUT_ERROR", details=e) for e in input_errors]
        # Containers do not exist yet, so only links between input files are checked.
        issues = input_issues + conflicts + scan_warnings(infos) + run_validation([i.path for i in infos], container_map)
        generate_html_report(issues, args.logs_dir, len(infos))
        logging.info("Input validation complete. No XML files were written.")
        sys.exit(1 if any(i.severity == "ERROR" for i in issues) else 0)

    if any(c.severity == "ERROR" for c in conflicts):
        generate_html_report(conflicts, args.logs_dir, len(infos))
        fail(f"Nothing was published: {len(conflicts)} group(s) cannot be merged. Correct the modules, "
             f"or set on_group_conflict to 'skip_group' to publish them without a container.")

    output_dirs = {
        "unchanged": args.output_dir / "01_unchanged",
        "changed": args.output_dir / "02_changed_reference",
        "new_container": args.output_dir / "04_new_container"
    }
    logging.info(f"Output directory: {args.output_dir}")
    try:
        generate_and_publish(infos, plans, container_map, conflicts, output_dirs, args.logs_dir)
    except KeyboardInterrupt:
        fail("Interrupted by user. Nothing was published; previous output is unchanged.")
    except Exception as e:
        logging.debug("Details", exc_info=True)
        fail(f"Nothing was published; previous output is unchanged. Reason: {e}")


if __name__ == "__main__":
    main()
