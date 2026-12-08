"""Layout-robustness test: mutate each real workbook's layout and prove the parsed output is unchanged.

Each mutation rewrites the cell grid the way a different analyst / future template might
(shifted, padded, re-ordered) and then compares the parsed silver output to the baseline,
ignoring only position fields (cell_ref, row/col, block order).
"""
import copy, json, os, re, sys
from collections import Counter
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.analysis_template import parse_workbook

CB = "Customer Behavior"
POSITION_KEYS = {"cell_ref", "block_seq", "anchor_row", "row_num", "col_num", "source_file_id"}


def col_letter(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def relocate(cells, fn):
    """fn(cell) -> (new_row, new_col) or None to keep."""
    out = []
    for c in cells:
        c = dict(c)
        res = fn(c)
        if res:
            c["row_num"], c["col_num"] = res
            c["cell_ref"] = f"{col_letter(c['col_num'])}{c['row_num']}"
        out.append(c)
    return out


def titles(cells):
    import re
    return sorted(c["row_num"] for c in cells if c["sheet_name"] == CB and isinstance(c["value"], str)
                  and re.match(r"^(during|post)\s+vs\s+pre$", c["value"].strip(), re.I))


def lift_row(cells):
    return min(c["row_num"] for c in cells if c["sheet_name"] == CB and isinstance(c["value"], str)
               and "first time buyers" in c["value"].lower())


# ---------------------------------------------------------------- mutations
def m_shift(cells, boxes):
    """Insert 5 rows at the top and 3 columns at the left of every sheet."""
    return relocate(cells, lambda c: (c["row_num"] + 5, c["col_num"] + 3)), boxes


def m_pad_blocks(cells, boxes):
    """Insert 3 blank rows before every block / question (uneven spacing between sections)."""
    anchors = {}
    for c in cells:
        v = c["value"]
        if isinstance(v, str) and ("?" in v and len(v) > 25 or v.strip().lower() in ("during vs pre", "post vs pre")
                                   or "first time buyers" in v.lower() or v.strip().lower() == "analysis groups"):
            anchors.setdefault(c["sheet_name"], set()).add(c["row_num"])
    return relocate(cells, lambda c: (c["row_num"] + 3 * sum(1 for a in anchors.get(c["sheet_name"], ()) if a <= c["row_num"]),
                                      c["col_num"])), boxes


def m_reverse_metric_columns(cells, boxes):
    """Reverse the order of the 12 metric columns (D..O) in every Customer Behavior metric block."""
    t0, lr = titles(cells)[0], lift_row(cells)
    return relocate(cells, lambda c: (c["row_num"], 19 - c["col_num"])
                    if c["sheet_name"] == CB and t0 <= c["row_num"] < lr and 4 <= c["col_num"] <= 15 else None), boxes


def m_swap_table_columns(cells, boxes):
    """Swap columns E and F on Reward/Basket sheets (sales <-> units, fuel <-> merch, rate <-> %)."""
    return relocate(cells, lambda c: (c["row_num"], {5: 6, 6: 5}[c["col_num"]])
                    if c["sheet_name"] != CB and c["col_num"] in (5, 6) else None), boxes


def m_reverse_block_order(cells, boxes):
    """Stack the DURING/POST vs PRE blocks in reverse order."""
    ts, lr = titles(cells), lift_row(cells)
    bounds = list(zip(ts, ts[1:] + [lr]))
    heights = [b - a for a, b in bounds]
    new_start, pos = {}, ts[0]
    for i in reversed(range(len(bounds))):
        new_start[i] = pos
        pos += heights[i]

    def fn(c):
        if c["sheet_name"] != CB:
            return None
        for i, (a, b) in enumerate(bounds):
            if a <= c["row_num"] < b:
                return (new_start[i] + c["row_num"] - a, c["col_num"])
        return None
    return relocate(cells, fn), boxes


def m_reorder_sheets(cells, boxes):
    """Reverse the sheet tab order."""
    out = [dict(c, sheet_index=10 - c["sheet_index"]) for c in cells]
    return out, [dict(b, sheet_index=10 - b["sheet_index"]) for b in boxes]


def m_relabel(cells, boxes):
    """Change campaign-specific wording (a new category, 'Behavior' spelling, extra spaces)."""
    def lab(v):
        if not isinstance(v, str):
            return v
        v = re.sub(r"(?i)^eligible .+? txns per member$", "Eligible other category txns per member", v.strip()) if v.strip().lower().startswith("eligible ") else v
        v = v.replace("Behaviour", "Behavior")
        return v
    return [dict(c, value=lab(c["value"])) for c in cells], boxes


def m_all(cells, boxes):
    """All of the above at once (reorder + pad + shift + sheet order)."""
    for m in (m_reverse_block_order, m_reverse_metric_columns, m_swap_table_columns, m_pad_blocks, m_shift, m_reorder_sheets):
        cells, boxes = m(cells, boxes)
    return cells, boxes


MUTATIONS = [m_shift, m_pad_blocks, m_reverse_metric_columns, m_swap_table_columns,
             m_reverse_block_order, m_reorder_sheets, m_relabel, m_all]


# ---------------------------------------------------------------- comparison
def canon(out, ignore=()):
    skip = POSITION_KEYS | set(ignore)
    res = {}
    for table, rows in out.items():
        if table in ("cell_lineage", "parse_log"):
            continue
        norm = []
        for r in rows:
            d = {}
            for k, v in r.items():
                if k in skip:
                    continue
                if k == "row_json":
                    v = json.dumps(json.loads(v), sort_keys=True)
                if isinstance(v, float):
                    v = round(v, 9)
                d[k] = v
            norm.append(json.dumps(d, sort_keys=True, default=str))
        res[table] = Counter(norm)
    return res


def run(path):
    cells, boxes = read_workbook(path)
    cells, boxes = to_dicts(cells), to_dicts(boxes)
    name = os.path.basename(path)
    base = parse_workbook(cells, boxes, name, "x")
    base_lin = Counter((l["silver_table"], l["silver_field"], l["role"]) for l in base["cell_lineage"])
    print(f"\n{name}")
    ok = True
    for m in MUTATIONS:
        mc, mb = m(copy.deepcopy(cells), copy.deepcopy(boxes))
        out = parse_workbook(mc, mb, name, "x")
        ignore = {"metric_label", "row_label"} if m in (m_relabel,) else set()
        if m in (m_reverse_block_order, m_all):
            ignore |= {"block_title"}  # block titles travel with their block; order changes
        a, b = canon(base, ignore), canon(out, ignore)
        diffs = {t: (sum((a.get(t, Counter()) - b.get(t, Counter())).values()),
                     sum((b.get(t, Counter()) - a.get(t, Counter())).values()))
                 for t in set(a) | set(b) if a.get(t) != b.get(t)}
        lin = Counter((l["silver_table"], l["silver_field"], l["role"]) for l in out["cell_lineage"])
        unmapped = out["parse_log"][0]["unmapped_cell_count"]
        warns = [w for w in out["parse_log"][0]["warnings"] if "titled" not in w]
        passed = not diffs and unmapped == 0 and lin == base_lin and not warns
        ok &= passed
        print(f"  {'PASS' if passed else 'FAIL'}  {m.__name__:<26} {m.__doc__.strip().splitlines()[0][:70]}")
        if not passed:
            print(f"        diffs(missing, extra)={diffs} unmapped={unmapped} lineage_equal={lin == base_lin} warns={warns[:3]}")
    return ok


if __name__ == "__main__":
    results = [run(p) for p in sys.argv[1:]]
    print("\nALL PASS" if all(results) else "\nFAILURES")
    sys.exit(0 if all(results) else 1)
