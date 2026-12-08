"""Parser for 'Personalization Test-and-Learn Analysis' request briefs (.docx).

Input : bronze doc elements (dicts: element_seq, element_ref, element_type, table_index, row_index,
        col_index, style, text) + file name.
Output: dict[table -> records] for silver:
  campaign_brief            one row per brief (test details, audience, derived codes)
  campaign_brief_field      every label/value pair (catch-all, incl. labels not yet known)
  campaign_brief_group      Group A/B/C definitions + audience names
  campaign_brief_question   each analysis question the brief requested, typed like the workbook
  campaign_brief_definition formula rows (e.g. 'Results Validation for Scaling')
  campaign_brief_note       free paragraphs (e.g. '*Post campaign analysis can begin ...')
  campaign_brief_issue      inconsistencies worth raising with the business
  brief_lineage             one row per source element -> silver table/field
  brief_parse_log

Sections are found by header rows (single short cell), fields by label text - never by position.
The brief is linked to its workbook in gold by reward_id (brief file names carry no ticket id).
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict

from .analysis_template import classify_question, snake

BRIEF_TEMPLATE_VERSION = "brief_v1"

SECTION_CANON = {
    "pre-work": "pre_work", "prework": "pre_work", "test details": "test_details",
    "customer behavior": "customer_behavior", "customer behaviour": "customer_behavior",
    "overall kpis": "overall_kpis", "reward behavior": "reward_behavior", "reward behaviour": "reward_behavior",
    "basket analysis": "basket_analysis", "results validation for scaling": "results_validation",
}
DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
TZ_RE = re.compile(r"\b(UTC|GMT|EST|EDT|CST|CDT|PST|PDT|CET|CEST)\b")
CODES_RE = re.compile(r"\((\s*\d{3,5}(?:\s*\+\s*\d{3,5})+\s*)\)")
BU_RE = re.compile(r"BU[’']?s?\s*:\s*([A-Z]{2}(?:\s*,\s*[A-Z]{2})*)")
GROUP_RE = re.compile(r"^group\s+([a-z])\s*:\s*(.*)$", re.I)


def _date(s):
    m = DATE_RE.search(s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def classify_brief_question(q: str) -> str:
    t = classify_question(q)
    if t != "unclassified":
        return t
    l = q.lower()
    if "statistical significance" in l:
        return "statistical_significance"
    if "roi" in l.split() or "roi*" in l or "return on investment" in l:
        return "roi"
    if "clv" in l or "rfm" in l:
        return "clv_rfm_migration"
    if "conversion" in l or "lift" in l:
        return "conversion_lift"
    if "only purchased 1" in l or "only 1" in l:
        return "single_item_purchasers"
    if "first time" in l or "changed behavior" in l or "changed behaviour" in l:
        return "behavior_change_first_time"
    if "pre vs" in l or "pre vs." in l or "change in customer behavior" in l:
        return "pre_during_post_change"
    return "unclassified"


def parse_brief(elements: list[dict], file_name: str, source_file_id: str) -> dict:
    stem = re.sub(r"\.docx?$", "", file_name, flags=re.I)
    brief_id = snake(stem)
    base = {"brief_id": brief_id, "source_file_id": source_file_id}
    out = defaultdict(list)
    warnings: list[str] = []
    lin = out["brief_lineage"]

    def L(e, table, field, role="value"):
        lin.append({**base, "element_ref": e["element_ref"], "source_text": e["text"],
                    "silver_table": table, "silver_field": field, "role": role})

    els = sorted(elements, key=lambda e: e["element_seq"])
    # group table cells into rows; keep paragraphs as their own 'rows'
    rows, idx = [], {}
    for e in els:
        key = (e["table_index"], e["row_index"]) if e["element_type"] == "table_cell" else ("P", e["element_ref"])
        if key not in idx:
            idx[key] = len(rows)
            rows.append([])
        rows[idx[key]].append(e)

    brief = {**base, "source_file_name": file_name, "template_version": BRIEF_TEMPLATE_VERSION}
    section, title_done = None, False
    q_seq = defaultdict(int)
    tz = {}

    for row in rows:
        e0 = row[0]
        texts = [e["text"] for e in sorted(row, key=lambda e: e["col_index"] or 0)]
        if e0["element_type"] == "paragraph":
            if not title_done:
                brief["brief_title"] = e0["text"]
                title_done = True
                L(e0, "silver_campaign_brief", "brief_title")
            else:
                out["campaign_brief_note"].append({**base, "section": section, "note_text": e0["text"],
                                                   "element_ref": e0["element_ref"]})
                L(e0, "silver_campaign_brief_note", "note_text")
            continue

        # section header: a single short cell without a question mark
        if len(row) == 1 and len(texts[0]) <= 40 and "?" not in texts[0] and "\n" not in texts[0]:
            section = SECTION_CANON.get(texts[0].strip().lower(), snake(texts[0]))
            L(e0, "silver_campaign_brief_question", "section", "header")
            continue

        if section == "results_validation" or any(t.strip().startswith("=") for t in texts):
            formula = next((t for t in texts if t.strip().startswith("=")), None)
            label = texts[0] if not texts[0].strip().startswith("=") else None
            if formula is None:               # header row of the validation table
                for e in row:
                    L(e, "silver_campaign_brief_definition", "(column header)", "header")
                continue
            out["campaign_brief_definition"].append({
                **base, "section": section, "definition_label": label, "formula_text": formula.strip(),
                "context_text": " | ".join(t for t in texts[1:] if t != formula) or None,
                "element_ref": e0["element_ref"]})
            for e in row:
                L(e, "silver_campaign_brief_definition", "definition_label,formula_text,context_text")
            continue

        if len(row) >= 2:                     # label / value pair
            label, value = texts[0].strip(), "\n".join(texts[1:]).strip()
            out["campaign_brief_field"].append({**base, "section": section, "field_label": label,
                                                "field_value": value, "element_ref": e0["element_ref"]})
            l = label.lower()
            tzm = TZ_RE.search(label) or TZ_RE.search(value)
            target = None
            if l.startswith("campaign name"):
                brief["campaign_name"] = value; target = "campaign_name"
            elif l.startswith("start date"):
                brief["start_date"] = _date(value); target = "start_date"
                if tzm: tz["start"] = tzm.group(1)
            elif l.startswith("start time"):
                brief["start_time"] = value; target = "start_time"
                if tzm: tz["start"] = tzm.group(1)
            elif l.startswith("end date"):
                brief["end_date"] = _date(value); target = "end_date"
                if tzm: tz["end"] = tzm.group(1)
            elif l.startswith("end time"):
                brief["end_time"] = value; target = "end_time"
                if tzm: tz["end"] = tzm.group(1)
            elif l.startswith("business question"):
                brief["business_question"] = value; target = "business_question"
            elif l.startswith("campaign details"):
                brief["campaign_details"] = value; target = "campaign_details"
            elif l.startswith("reward id"):
                m = re.search(r"\d+", value)
                brief["reward_id"] = m.group(0) if m else value; target = "reward_id"
            elif l.startswith("reward validity"):
                m = re.search(r"(\d+)\s*-?\s*day", value, re.I)
                brief["reward_validity_days"] = int(m.group(1)) if m else None
                brief["reward_validity_raw"] = value; target = "reward_validity_days"
            for e in row:
                L(e, "silver_campaign_brief" if target else "silver_campaign_brief_field",
                  target or "field_value", "label" if e is e0 else "value")
            continue

        text = texts[0]
        if section == "pre_work":
            lines = [x.strip() for x in text.split("\n") if x.strip()]
            if any(GROUP_RE.match(x) for x in lines):
                cur = None
                for x in lines:
                    m = GROUP_RE.match(x)
                    if m:
                        cur = {**base, "group_code": m.group(1).upper(), "group_description": m.group(2).strip(),
                               "audience_name": None, "element_ref": e0["element_ref"]}
                        d = cur["group_description"].lower()
                        cur["group_role"] = "control" if ("holdout" in d or "no communication" in d) else "test"
                        out["campaign_brief_group"].append(cur)
                    elif cur is not None and cur["audience_name"] is None:
                        cur["audience_name"] = re.sub(r"^audience\s*-\s*", "", x, flags=re.I).strip()
                    else:
                        brief["group_design_note"] = x      # e.g. 'Determine test & control groups (...)'
                L(e0, "silver_campaign_brief_group", "group_code,group_description,audience_name")
            else:
                brief["target_audience"] = (brief.get("target_audience", "") + "\n" + text).strip()
                L(e0, "silver_campaign_brief", "target_audience")
            continue

        # anything else in an analysis section is a requested question
        q_seq[section] += 1
        out["campaign_brief_question"].append({
            **base, "section": section, "question_seq": q_seq[section], "question_text": text,
            "question_type": classify_brief_question(text), "element_ref": e0["element_ref"]})
        L(e0, "silver_campaign_brief_question", "question_text,question_type")

    # ------------------------------------------------------------------ derived fields
    blob = " ".join(filter(None, [brief.get("business_question"), brief.get("campaign_details")]))
    cm = CODES_RE.search(blob)
    brief["qualifying_product_codes"] = [c.strip() for c in cm.group(1).split("+")] if cm else []
    bm = BU_RE.search(brief.get("target_audience") or "")
    brief["business_units"] = [b.strip() for b in bm.group(1).split(",")] if bm else []
    brief["start_timezone"], brief["end_timezone"] = tz.get("start"), tz.get("end")
    out["campaign_brief"].append(brief)

    # ------------------------------------------------------------------ issues to raise
    def issue(kind, detail, ref=None):
        out["campaign_brief_issue"].append({**base, "issue_type": kind, "issue_detail": detail, "element_ref": ref})

    if tz.get("start") and tz.get("end") and tz["start"] != tz["end"]:
        issue("timezone_mismatch", f"Start is {tz['start']} but end is {tz['end']}")
    for g in out["campaign_brief_group"]:
        a = (g["audience_name"] or "").lower()
        if g["group_role"] == "control" and ("target" in a and "cg" not in a):
            issue("audience_label_swapped", f"Control group {g['group_code']} audience is '{g['audience_name']}' (looks like the target audience)", g["element_ref"])
        if g["group_role"] == "test" and re.search(r"(^|[^a-z])cg|cgaudience|control", a):
            issue("audience_label_swapped", f"Test group {g['group_code']} audience is '{g['audience_name']}' (looks like the control audience)", g["element_ref"])
    if brief.get("start_date"):
        for n in out["campaign_brief_note"]:
            d = _date(n["note_text"])
            if d and d < brief["start_date"]:
                issue("note_date_before_campaign", f"Note date {d} is before campaign start {brief['start_date']}: {n['note_text'][:90]}", n["element_ref"])
    for d in out["campaign_brief_definition"]:
        f = d["formula_text"].lower()
        if "% point" in (d["definition_label"] or "").lower() and re.search(r"pre\b.*[-–].*during", f):
            issue("formula_sign", f"'{d['definition_label']}' is defined as {d['formula_text']} (pre minus during: an increase shows as negative)", d["element_ref"])
    for q in out["campaign_brief_question"]:
        if q["question_type"] == "unclassified":
            warnings.append(f"unclassified requested question: {q['question_text'][:80]}")
    for k in ("campaign_name", "reward_id", "start_date"):
        if not brief.get(k):
            warnings.append(f"brief field missing: {k}")

    covered = {l["element_ref"] for l in lin}
    unmapped = [e for e in els if e["element_ref"] not in covered]
    for e in unmapped:
        warnings.append(f"unmapped element {e['element_ref']}: {e['text'][:60]!r}")
    out["brief_parse_log"].append({**base, "source_file_name": file_name, "template_version": BRIEF_TEMPLATE_VERSION,
                                   "element_count": len(els), "unmapped_element_count": len(unmapped),
                                   "warning_count": len(warnings), "warnings": warnings,
                                   "row_counts": json.dumps({k: len(v) for k, v in out.items() if k != "brief_parse_log"})})
    return dict(out)
