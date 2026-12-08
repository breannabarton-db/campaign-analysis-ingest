"""Anchor-based parser for loyalty campaign analysis workbooks (test vs control, pre/during/post).

Input : bronze cell rows (dicts with sheet_name,row_num,col_num,cell_ref,value,value_type,formula)
        + text box rows, + file metadata.
Output: dict[table_name -> list[record dict]] for the silver layer, including
        `cell_lineage`: one row per source cell saying which silver table/field it landed in.

Design rules (because block positions shift between files):
  * Never use fixed cell addresses - locate blocks by their label text.
  * Derive comparison windows from the *Period* column, not the block title
    (a table titled 'DURING Vs PRE' can contain Pre/Post data).
  * Excel-computed delta / true-impact rows are kept for reconciliation;
    gold recomputes them from the base values.
  * Every cell that is consumed is recorded in cell_lineage, so coverage is provable.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict

TEMPLATE_VERSION = "campaign_v4"   # v4: generic campaign-name label; all locators header/label-relative

FILE_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2});\s*(?P<ticket>[A-Z]+-\d+);\s*(?P<title>.+?)\.xlsx$", re.I)
PERIOD_RE = re.compile(r'From\s*"(?P<start>[^"]+)"\s*to\s*"(?P<end>[^"]+)"(?:,\s*(?P<days>\d+)\s*days)?', re.I)
MEMCOUNT_RE = re.compile(r"mem\s*count\s*:?\s*([\d,]+)", re.I)
REWARD_RE = re.compile(r"^\s*(\d+)\s*-\s*(.+)$")
DAYS_RE = re.compile(r"(\d+)\s*-?\s*days?", re.I)

METRIC_MAP = {
    "# member count": "member_count",
    "# total transactions": "total_transactions",
    "# avg transactions per member": "avg_transactions_per_member",
    "total sales in $": "total_sales",
    "sales per member": "sales_per_member",
    "total fuel trxns": "total_fuel_transactions",
    "fuel trxn per mem": "fuel_transactions_per_member",
    "total gallons": "total_gallons",
    "gallons per mem": "gallons_per_member",
    "non fuel trxn per mem": "non_fuel_transactions_per_member",
    "non fuel sales per mem": "non_fuel_sales_per_member",
}
BASKET_MAP = {
    "member_count": "member_count", "total_sales": "total_sales", "total_units": "total_units",
    "fuel_units": "fuel_units", "merch_sales": "merch_sales", "merch_units": "merch_units",
    "total num_of_transactions": "total_transactions", "total num_of_visits": "total_visits",
}
PRODUCT_MAP = {
    "product dept desc": "product_department", "product name": "product_name",
    "product category": "product_category", "product reporting group": "product_reporting_group",
    "sales": "sales", "units sold": "units_sold", "trxn count": "transaction_count",
    "member count": "member_count",
}
PRODUCT_NUMERIC = {"sales", "units_sold", "transaction_count", "member_count"}
# single-value answers: label text varies by analyst ('Avg days to Redeem' is reused on the
# Basket sheet for days-to-complete), so name the KPI from the question type instead.
KPI_CANON = {"reward_days_to_redeem": "avg_days_to_redeem",
             "days_to_complete_qualifying": "avg_days_to_complete_qualifying"}
REDEMPTION_KPI = {"total_rewards_issued": "total_rewards_issued", "total_rewards_redeemed": "total_rewards_redeemed",
                  "redemption rate": "redemption_rate", "%": "redemption_rate_pct_display"}


# ----------------------------------------------------------------------------- helpers
def snake(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.strip().lower()).strip("_")


def num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(",", "").replace("$", "").replace("%", ""))
    except ValueError:
        return None


def excel_date(v):
    n = num(v)
    if n is not None and 20000 < n < 80000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(n))).isoformat()
    for fmt in ("%Y-%b-%d", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(str(v).strip(), fmt).date().isoformat()
        except (ValueError, TypeError):
            pass
    return None


def metric_name(label: str) -> str:
    l = label.strip().lower()
    if l in METRIC_MAP:
        return METRIC_MAP[l]
    if re.match(r"^eligible .* (txns|trxns|transactions) per member$", l):
        return "eligible_transactions_per_member"   # any qualifying category -> one metric
    return snake(label)


def group_role(label: str) -> str:
    l = label.lower()
    if "control" in l or "holdout" in l:
        return "control"
    if re.search(r"\btest\b", l):
        return "test"
    return "segment"


class Sheet:
    def __init__(self, name, cells):
        self.name = name
        self.grid = defaultdict(dict)       # row -> col -> cell
        for c in cells:
            self.grid[c["row_num"]][c["col_num"]] = c
        self.rows = sorted(self.grid)

    def cell(self, r, c):
        return self.grid.get(r, {}).get(c)

    def val(self, r, c):
        cell = self.cell(r, c)
        return cell["value"] if cell else None

    def text(self, r, c):
        v = self.val(r, c)
        return v.strip() if isinstance(v, str) else v

    def row_vals(self, r):
        return {c: self.grid[r][c]["value"] for c in sorted(self.grid.get(r, {}))}

    def find_all(self, pred):
        """All (row, col) whose text matches, in reading order."""
        return [(r, c) for r in self.rows for c in sorted(self.grid[r])
                if isinstance(self.grid[r][c]["value"], str) and pred(self.grid[r][c]["value"].strip())]

    def find_in_row(self, r, pred, after=0):
        return next((c for c in sorted(self.grid.get(r, {})) if c > after and isinstance(self.grid[r][c]["value"], str)
                     and pred(self.grid[r][c]["value"].strip())), None)

    def right_of(self, r, c):
        """Next non-empty cell to the right (merged label/value pairs keep the value at the merge anchor)."""
        nc = next((x for x in sorted(self.grid.get(r, {})) if x > c), None)
        return (nc, self.text(r, nc)) if nc else (None, None)

    def next_row(self, r):
        return next((x for x in self.rows if x > r), None)

    def find(self, pred, col=None):
        for r in self.rows:
            for c, cell in self.grid[r].items():
                if (col is None or c == col) and isinstance(cell["value"], str) and pred(cell["value"].strip()):
                    return r, c
        return None


class Lineage:
    """Collects one row per consumed source cell."""
    def __init__(self, base):
        self.base, self.rows = base, []

    def add(self, sh: Sheet, r, c, table, field, role="value", key=None):
        cell = sh.cell(r, c)
        if cell is None:
            return
        self.rows.append({**self.base, "sheet_name": sh.name, "cell_ref": cell["cell_ref"], "row_num": r,
                          "col_num": c, "source_value": None if cell["value"] is None else str(cell["value"]),
                          "silver_table": table, "silver_field": field, "role": role, "record_key": key})

    def add_row(self, sh: Sheet, r, table, field, role, key=None):
        for c in sh.grid.get(r, {}):
            self.add(sh, r, c, table, field, role, key)


# ----------------------------------------------------------------------------- sections
def parse_file_meta(file_name: str) -> dict:
    m = FILE_RE.match(file_name)
    if not m:
        return {"analysis_date": None, "campaign_id": None, "file_title": file_name}
    return {"analysis_date": m["date"], "campaign_id": m["ticket"].upper(), "file_title": m["title"].strip()}


HEADER_FIELDS = [  # label prefix -> silver fields fed by the value cell (value = next cell to the right)
    ("campaign start date", ["campaign_start_date"]),
    ("campaign end date", ["campaign_end_date"]),
    ("campaign details", ["campaign_details"]),
    ("reward id", ["reward_id", "reward_name"]),
    ("reward validity", ["reward_validity_days", "reward_validity_raw"]),
    ("pre period", ["pre_period_start", "pre_period_end", "pre_period_days"]),
    ("during period", ["during_period_start", "during_period_end", "during_period_days"]),
    ("post period", ["post_period_start", "post_period_end", "post_period_days"]),
]
NAME_LABEL = re.compile(r"^[\w&/\- ]{0,30}\bname$", re.I)
METRIC_TITLE_RE = re.compile(r"^(during|post)\s+vs\.?\s+pre$", re.I)
LIFT_TITLE = lambda s: "first time buyers" in s.lower() and "lift" in s.lower()


def parse_header(sh: Sheet, base: dict, warnings: list, lin: Lineage) -> dict:
    rec = dict(base)
    T = "silver_campaign"
    found = {}
    for prefix, fields in HEADER_FIELDS:
        hit = sh.find(lambda s, p=prefix: s.lower().startswith(p))
        if not hit:
            continue
        r, c = hit
        vc, v = sh.right_of(r, c)
        found[prefix] = v
        lin.add(sh, r, c, T, ",".join(fields), "label")
        if vc:
            lin.add(sh, r, vc, T, ",".join(fields), "value")
    get = lambda p: found.get(p)

    # campaign name: first short label ending in "Name" (e.g. "Campaign Name", "Program Name")
    hit = sh.find(lambda s: bool(NAME_LABEL.match(s)))
    if hit:
        vc, v = sh.right_of(*hit)
        found["name"] = v
        lin.add(sh, *hit, T, "campaign_name", "label")
        if vc:
            lin.add(sh, hit[0], vc, T, "campaign_name", "value")

    # report title = top-most text cell with nothing to its right
    r0 = sh.rows[0]
    c0 = min(sh.grid[r0])
    if isinstance(sh.text(r0, c0), str) and sh.right_of(r0, c0)[0] is None:
        rec["report_title"] = sh.text(r0, c0)
        lin.add(sh, r0, c0, T, "report_title")

    rec["campaign_name"] = found.get("name")
    rec["campaign_start_date"] = excel_date(get("campaign start date"))
    rec["campaign_end_date"] = excel_date(get("campaign end date"))
    rec["campaign_details"] = get("campaign details")
    reward = get("reward id")
    m = REWARD_RE.match(str(reward or ""))
    rec["reward_id"] = m.group(1) if m else None
    rec["reward_name"] = m.group(2).strip() if m else reward
    validity = get("reward validity")
    dm = DAYS_RE.search(str(validity or ""))
    rec["reward_validity_days"] = int(dm.group(1)) if dm else None
    rec["reward_validity_raw"] = validity

    for p in ("pre", "during", "post"):
        raw = get(f"{p} period")
        pm = PERIOD_RE.search(str(raw or ""))
        rec[f"{p}_period_start"] = excel_date(pm["start"]) if pm else None
        rec[f"{p}_period_end"] = excel_date(pm["end"]) if pm else None
        rec[f"{p}_period_days"] = int(pm["days"]) if pm and pm["days"] else None
        if raw and not pm:
            warnings.append(f"could not parse {p} period: {raw!r}")

    note = sh.find(lambda s: "only test and control" in s.lower() or "groups exist" in s.lower())
    rec["design_note"] = sh.text(*note) if note else None
    if note:
        lin.add(sh, *note, T, "design_note")
    for k in ("campaign_name", "campaign_start_date", "reward_id"):
        if rec.get(k) is None:
            warnings.append(f"header field missing: {k}")
    return rec


def parse_group_defs(sh: Sheet, base: dict, lin: Lineage) -> list:
    out = []
    for r, c in sh.find_all(lambda s: re.match(r"^group\s*-\s*[a-z]\b", s, re.I)):
        lab = sh.text(r, c)
        vc, desc = sh.right_of(r, c)
        desc = desc or ""
        mc = MEMCOUNT_RE.search(desc)
        code = re.match(r"^group\s*-\s*([a-z])", lab, re.I).group(1).upper()
        out.append({**base, "group_code": code, "group_label": lab, "group_role": group_role(lab),
                    "description": desc, "member_count": int(mc.group(1).replace(",", "")) if mc else None})
        lin.add(sh, r, c, "silver_campaign_group", "group_code,group_label,group_role", key=code)
        if vc:
            lin.add(sh, r, vc, "silver_campaign_group", "description,member_count", key=code)
    return out


def parse_analysis_groups(sh: Sheet, base: dict, lin: Lineage) -> list:
    T = "silver_campaign_analysis_group"
    hit = sh.find(lambda s: s.lower() == "analysis groups")
    if not hit:
        return []
    hr, lc = hit
    cnt_hdr = sh.find_in_row(hr, lambda s: "count" in s.lower(), after=lc)   # 'Mem counts' header
    cc = cnt_hdr if cnt_hdr else sh.right_of(hr, lc)[0]
    lin.add_row(sh, hr, T, "(column headers)", "header")
    out, scope = [], None
    r = sh.next_row(hr)
    while r and isinstance(sh.text(r, lc), str):
        lab = sh.text(r, lc)
        sc = next((c for c in sorted(sh.grid[r]) if c > cc and isinstance(sh.text(r, c), str)), None)
        if sc:
            scope = sh.text(r, sc)
            lin.add(sh, r, sc, T, "population_scope", key=lab)
        m = re.match(r"^(\d+)\.\s*(.+)$", lab)
        out.append({**base, "group_ordinal": int(m.group(1)) if m else None,
                    "group_label": m.group(2).strip() if m else lab,
                    "member_count": num(sh.val(r, cc)),
                    "population_scope": "overall" if scope and scope.lower().startswith("overall") else "selective"})
        lin.add(sh, r, lc, T, "group_ordinal,group_label", key=lab)
        lin.add(sh, r, cc, T, "member_count", key=lab)
        nr = sh.next_row(r)
        r = nr if nr == r + 1 else None      # list ends at the first blank row
    return out


def parse_metric_blocks(sh: Sheet, base: dict, warnings: list, lin: Lineage):
    TM, TD = "silver_campaign_group_metric", "silver_campaign_excel_delta"
    metrics, excel_deltas, legend = [], [], []
    titles = sh.find_all(lambda s: METRIC_TITLE_RE.match(s))
    lift = sh.find(LIFT_TITLE)
    stop_rows = sorted({r for r, _ in titles} | ({lift[0]} if lift else set()))
    for bi, (tr, tc) in enumerate(titles):
        title = sh.text(tr, tc)
        coh_c, coh = sh.right_of(tr, tc)
        cohort = "overall" if "over" in str(coh or "").lower() else "selective"
        lin.add(sh, tr, tc, TM, "block_title", "label", key=f"block{bi+1}")
        if coh_c:
            lin.add(sh, tr, coh_c, TM, "cohort", "label", key=f"block{bi+1}")
        hdr = sh.next_row(tr)
        gc = sh.find_in_row(hdr, lambda s: s.lower() == "group") or tc
        pc = sh.find_in_row(hdr, lambda s: s.lower() == "period") or sh.right_of(hdr, gc)[0]
        lin.add(sh, hdr, gc, TM, "group_label", "header", key=f"block{bi+1}")
        lin.add(sh, hdr, pc, TM, "period", "header", key=f"block{bi+1}")
        cols = {c: v for c, v in sh.row_vals(hdr).items() if c > pc and isinstance(v, str) and v.strip()}
        for c in cols:
            lin.add(sh, hdr, c, TM, "metric_name,metric_label", "header", key=f"block{bi+1}")
        max_metric_c = max(cols) if cols else pc
        end = next((x for x in stop_rows if x > tr), max(sh.rows) + 1)
        periods_seen, last_group = set(), None
        for r in [x for x in sh.rows if tr <= x < end]:
            lab, per = sh.text(r, gc), sh.text(r, pc)
            if r > hdr and isinstance(lab, str) and isinstance(per, str) and per.lower() in ("pre", "during", "post"):
                last_group = lab
                periods_seen.add(per.lower())
                lin.add(sh, r, gc, TM, "group_label,group_role", "label", key=lab)
                lin.add(sh, r, pc, TM, "period", "label", key=lab)
                for c, h in cols.items():
                    v = num(sh.val(r, c))
                    if v is not None:
                        metrics.append({**base, "block_seq": bi + 1, "block_title": title, "cohort": cohort,
                                        "group_label": lab, "group_role": group_role(lab), "period": per.lower(),
                                        "metric_name": metric_name(h), "metric_label": h, "metric_value": v,
                                        "cell_ref": sh.grid[r][c]["cell_ref"]})
                        lin.add(sh, r, c, TM, "metric_value", key=f"{lab}|{per}|{metric_name(h)}")
            elif r > hdr and isinstance(lab, str) and ("change in behaviour" in lab.lower() or "change in behavior" in lab.lower()
                                                       or "true impact" in lab.lower()):
                kind = "true_impact" if "true impact" in lab.lower() else "group_delta"
                lin.add(sh, r, gc, TD, "row_label,delta_kind", "label")
                for c, h in cols.items():
                    cell = sh.cell(r, c)
                    if cell and num(cell["value"]) is not None:
                        excel_deltas.append({**base, "block_seq": bi + 1, "cohort": cohort, "row_label": lab,
                                             "delta_kind": kind, "group_label": last_group if kind == "group_delta" else None,
                                             "metric_name": metric_name(h), "excel_value": num(cell["value"]),
                                             "is_formula": cell["formula"] is not None, "cell_ref": cell["cell_ref"]})
                        lin.add(sh, r, c, TD, "excel_value", "derived", key=f"{kind}|{last_group}|{metric_name(h)}")
            # colour-code legend: text to the right of the metric columns
            for c in sorted(sh.grid.get(r, {})):
                v = sh.text(r, c)
                if c > max_metric_c and isinstance(v, str) and v:
                    legend.append(v)
                    lin.add(sh, r, c, "template_constant", "change_band thresholds", "legend")
        cmp_actual = "post_vs_pre" if "post" in periods_seen else "during_vs_pre"
        if snake(title) != cmp_actual:
            warnings.append(f"block {bi+1} titled {title!r} but contains periods {sorted(periods_seen)} "
                            f"-> treated as {cmp_actual}")
        for m in metrics:
            if m["block_seq"] == bi + 1:
                m["comparison"] = cmp_actual
        for d in excel_deltas:
            if d["block_seq"] == bi + 1:
                d["comparison"] = cmp_actual
    expected = {">=2%", "<=-2%", "between -2% & 2%"}
    if legend and not expected.issubset({l.strip() for l in legend}):
        warnings.append(f"colour legend differs from template ±2% bands: {legend}")
    return metrics, excel_deltas


def parse_lift_ftb(sh: Sheet, base: dict, lin: Lineage) -> list:
    T = "silver_campaign_lift_ftb"
    hit = sh.find(LIFT_TITLE)
    if not hit:
        return []
    tr, lc = hit
    lin.add(sh, tr, lc, T, "(section title)", "label")
    hdr = next((r for r in sh.rows if r > tr and
                any(isinstance(v, str) and re.match(r"^group\s+[a-z]$", v.strip(), re.I) for v in sh.row_vals(r).values())), None)
    if hdr is None:
        return []
    groups = {c: v.strip() for c, v in sh.row_vals(hdr).items() if isinstance(v, str) and re.match(r"^group\s+[a-z]$", v.strip(), re.I)}
    for c in groups:
        lin.add(sh, hdr, c, T, "group_label,group_role", "label")
    out = {c: {**base, "group_label": g, "group_role": "control" if g.upper().endswith("A") else "test"}
           for c, g in groups.items()}
    letter_to_col = {g[-1].upper(): c for c, g in groups.items()}
    for rr in [r for r in sh.rows if r > hdr]:
        lab = str(sh.text(rr, lc) or "").lower()
        if lab:
            key = ("total_members" if lab.startswith("total member") else
                   "first_time_buyers" if "first time" in lab and "percentage" not in lab else
                   "pct_first_time" if lab.startswith("percentage") else
                   "eligible_buyers_pre" if "pre campaign" in lab else
                   "eligible_buyers_during" if "campaign period" in lab else snake(lab))
            lin.add(sh, rr, lc, T, key, "label")
            for c in groups:
                out[c][key] = num(sh.val(rr, c))
                lin.add(sh, rr, c, T, key, key=groups[c])
        # optional 'Grp A LIFT %' / 'Grp C LIFT %' headers; value = next non-empty cell below
        for c, v in sh.row_vals(rr).items():
            m = re.match(r"^grp\s*([a-z])\s*lift\s*%", str(v).strip(), re.I)
            if m and m.group(1).upper() in letter_to_col:
                gcol = letter_to_col[m.group(1).upper()]
                vr = next((r for r in sh.rows if r > rr and sh.cell(r, c)), None)
                out[gcol]["excel_conversion_rate"] = num(sh.val(vr, c)) if vr else None
                lin.add(sh, rr, c, T, "excel_conversion_rate", "header", key=groups[gcol])
                if vr:
                    lin.add(sh, vr, c, T, "excel_conversion_rate", "derived", key=groups[gcol])
    return list(out.values())


# ---------- generic question/answer blocks (Reward Behavior, Basket Analysis)
def _is_question(s):
    return isinstance(s, str) and "?" in s and len(s) > 25


def _row_question(sh: Sheet, r):
    return next(((c, sh.text(r, c)) for c in sorted(sh.grid.get(r, {})) if _is_question(sh.text(r, c))), None)


def parse_question_sheet(sh: Sheet):
    """Split the sheet into question sections, then into tables (header row + data rows). Column-agnostic."""
    q_rows = [r for r in sh.rows if _row_question(sh, r)]
    first_q = q_rows[0] if q_rows else max(sh.rows) + 1
    title = next(((r, c) for r in sh.rows if r < first_q for c in sorted(sh.grid[r])
                  if isinstance(sh.text(r, c), str)), None)
    sections = []
    for qi, qr in enumerate(q_rows):
        qc, qtext = _row_question(sh, qr)
        end = q_rows[qi + 1] if qi + 1 < len(q_rows) else max(sh.rows) + 1
        sub_label, sub_cell, tables = None, None, []
        body = [r for r in sh.rows if qr < r < end]
        i = 0
        while i < len(body):
            r = body[i]
            rv = sh.row_vals(r)
            nxt = body[i + 1] if i + 1 < len(body) else None
            if len(rv) == 1 and nxt and len(sh.row_vals(nxt)) > 1 and \
                    all(isinstance(v, str) for v in sh.row_vals(nxt).values()):
                c = next(iter(rv))
                sub_label, sub_cell = str(rv[c]).strip(), (r, c)     # e.g. 'With Fuel'
                i += 1
                continue
            header = {c: str(v).strip() for c, v in rv.items()}
            rows = []
            j = i + 1
            while j < len(body) and body[j] == body[j - 1] + 1:       # contiguous rows = table body
                rows.append((body[j], sh.row_vals(body[j])))
                j += 1
            tables.append({"sub_label": sub_label, "sub_cell": sub_cell, "header_row": r, "header": header, "rows": rows})
            i = j
        sections.append({"question_seq": qi + 1, "question_cell": (qr, qc), "question": qtext, "tables": tables})
    return title, sections


def classify_question(q: str) -> str:
    q = q.lower()
    if "redemption rate" in q:
        return "reward_redemption_rate"
    if "days to redeem" in q:
        return "reward_days_to_redeem"
    if "purchased with the redemption" in q:
        return "products_in_redemption_basket"
    if "basket spend with the redemption" in q:
        return "basket_spend_redemption"
    if "days to complete" in q:
        return "days_to_complete_qualifying"
    if "buy with the purchase" in q:
        return "products_companion_to_qualifying"
    if "items were purchased" in q:
        return "products_qualifying_items"
    if "basket spend with the completion" in q:
        return "basket_spend_qualifying"
    return "unclassified"


def parse_question_sheets(by_sheet, cb_name, base, out, warnings, lin: Lineage):
    TQ = "silver_campaign_question_result"
    for sname, scells in by_sheet.items():
        if sname == cb_name:
            continue
        sh = Sheet(sname, scells)
        title_rc, sections = parse_question_sheet(sh)
        title = sh.text(*title_rc) if title_rc else None
        if title_rc:
            lin.add(sh, *title_rc, TQ, "sheet_title", "label")
        for s in sections:
            qtype = classify_question(s["question"])
            lin.add(sh, *s["question_cell"], TQ, "question_text,question_type", "label", key=qtype)
            if qtype == "unclassified":
                warnings.append(f"unclassified question on {sname!r}: {s['question'][:80]}")
            typed = ("silver_campaign_top_product" if qtype.startswith("products_") else
                     "silver_campaign_basket_summary" if qtype.startswith("basket_spend_") else
                     "silver_campaign_kpi")
            for ti, t in enumerate(s["tables"]):
                if t["sub_cell"]:
                    lin.add(sh, *t["sub_cell"], typed if typed != "silver_campaign_kpi" else TQ,
                            "includes_fuel" if typed == "silver_campaign_basket_summary" else "sub_label", "label", key=qtype)
                for c, h in t["header"].items():
                    lin.add(sh, t["header_row"], c, typed, _typed_field(qtype, h), "header", key=qtype)
                for ri, (rownum, rv) in enumerate(t["rows"], start=1):
                    row = {t["header"].get(c, f"col{c}"): v for c, v in rv.items()}
                    out["campaign_question_result"].append({
                        **base, "sheet_name": sname, "sheet_title": title, "question_seq": s["question_seq"],
                        "question_text": s["question"], "question_type": qtype, "sub_label": t["sub_label"],
                        "table_seq": ti + 1, "row_seq": ri, "row_json": json.dumps(row)})
                    for c, h in t["header"].items():
                        lin.add(sh, rownum, c, typed, _typed_field(qtype, h), key=f"{qtype}|{t['sub_label']}|{ri}")
                    lrow = {k.strip().lower(): v for k, v in row.items()}
                    if qtype.startswith("products_"):
                        rec = {**base, "list_type": qtype.replace("products_", ""), "rank": ri}
                        for k, col in PRODUCT_MAP.items():
                            if k in lrow:
                                rec[col] = num(lrow[k]) if col in PRODUCT_NUMERIC else lrow[k]
                        out["campaign_top_product"].append(rec)
                    elif qtype.startswith("basket_spend_"):
                        rec = {**base, "basket_context": qtype.replace("basket_spend_", ""),
                               "includes_fuel": (t["sub_label"] or "").lower().startswith("with ")}
                        for k, col in BASKET_MAP.items():
                            if k in lrow:
                                rec[col] = num(lrow[k])
                        out["campaign_basket_summary"].append(rec)
                    else:
                        for k, v in row.items():
                            out["campaign_kpi"].append({**base, "question_type": qtype,
                                                        "kpi_name": _typed_field(qtype, k), "kpi_label": k,
                                                        "kpi_value": num(v), "sheet_name": sname})


def _typed_field(qtype, header):
    h = header.strip().lower()
    if qtype.startswith("products_"):
        return PRODUCT_MAP.get(h, snake(header))
    if qtype.startswith("basket_spend_"):
        return BASKET_MAP.get(h, snake(header))
    if qtype == "reward_redemption_rate":
        return REDEMPTION_KPI.get(h, snake(header))
    return KPI_CANON.get(qtype, snake(header))


# ----------------------------------------------------------------------------- entry
def parse_workbook(cells: list[dict], textboxes: list[dict], file_name: str, source_file_id: str) -> dict:
    warnings: list[str] = []
    fmeta = parse_file_meta(file_name)
    campaign_id = fmeta["campaign_id"] or source_file_id[:12]
    base = {"campaign_id": campaign_id, "source_file_id": source_file_id}
    lin = Lineage(base)
    by_sheet = defaultdict(list)
    for c in cells:
        by_sheet[c["sheet_name"]].append(c)

    out = defaultdict(list)
    cb_name = next((s for s in by_sheet if s.lower().startswith("customer behav")), None)
    if cb_name:
        cb = Sheet(cb_name, by_sheet[cb_name])
        out["campaign"].append(parse_header(cb, {**base, **fmeta, "source_file_name": file_name,
                                                 "template_version": TEMPLATE_VERSION}, warnings, lin))
        out["campaign_group"] = parse_group_defs(cb, base, lin)
        out["campaign_analysis_group"] = parse_analysis_groups(cb, base, lin)
        out["campaign_group_metric"], out["campaign_excel_delta"] = parse_metric_blocks(cb, base, warnings, lin)
        out["campaign_lift_ftb"] = parse_lift_ftb(cb, base, lin)
    else:
        warnings.append("Customer Behavior sheet not found")

    parse_question_sheets(by_sheet, cb_name, base, out, warnings, lin)

    for tb in textboxes:
        bullets = [b.strip() for b in re.split(r"(?:^|\n)\s*--\s*", tb["text"]) if b.strip()]
        for bi, b in enumerate(bullets, start=1):
            out["campaign_insight"].append({**base, "sheet_name": tb["sheet_name"], "anchor_row": tb["anchor_row"],
                                            "insight_seq": bi, "insight_text": b})
            lin.rows.append({**base, "sheet_name": tb["sheet_name"],
                             "cell_ref": f"textbox@R{tb['anchor_row']}C{tb['anchor_col']}#{bi}",
                             "row_num": tb["anchor_row"], "col_num": tb["anchor_col"], "source_value": b,
                             "silver_table": "silver_campaign_insight", "silver_field": "insight_text",
                             "role": "value", "record_key": None})

    # coverage: every non-empty source cell must have at least one lineage row
    covered = {(l["sheet_name"], l["cell_ref"]) for l in lin.rows}
    unmapped = [c for c in cells if c["value"] is not None and (c["sheet_name"], c["cell_ref"]) not in covered]
    for c in unmapped:
        warnings.append(f"unmapped cell {c['sheet_name']}!{c['cell_ref']} = {str(c['value'])[:60]!r}")

    out["cell_lineage"] = lin.rows
    out["parse_log"].append({**base, "source_file_name": file_name, "template_version": TEMPLATE_VERSION,
                             "warning_count": len(warnings), "warnings": warnings,
                             "source_cell_count": sum(1 for c in cells if c["value"] is not None),
                             "unmapped_cell_count": len(unmapped),
                             "row_counts": json.dumps({k: len(v) for k, v in out.items() if k != "parse_log"})})
    return dict(out)
