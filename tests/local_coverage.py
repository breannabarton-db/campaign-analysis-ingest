"""Which non-empty source cells don't appear (by value) in any silver output?"""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.analysis_template import parse_workbook, num
for p in sys.argv[1:]:
    cells, boxes = read_workbook(p)
    out = parse_workbook(to_dicts(cells), to_dicts(boxes), os.path.basename(p), "x")
    strs, nums = set(), set()
    def walk(v):
        if isinstance(v, dict): [walk(x) for x in v.values()]
        elif isinstance(v, list): [walk(x) for x in v]
        elif isinstance(v, str):
            strs.add(v.strip())
            if v.strip().startswith("{"):
                try: walk(json.loads(v))
                except Exception: pass
        if isinstance(v, (int, float)) and not isinstance(v, bool): nums.add(round(float(v), 6))
    walk(out)
    miss = []
    for c in to_dicts(cells):
        v = c["value"]
        if v is None: continue
        n = num(v)
        if n is not None and round(n, 6) in nums: continue
        if isinstance(v, str) and (v.strip() in strs or any(v.strip() in s for s in strs)): continue
        miss.append(c)
    print(f"{os.path.basename(p)[:45]}: {len(cells)} cells, {len(miss)} not found in silver")
    for c in miss: print(f"   {c['sheet_name'][:17]:<17} {c['cell_ref']:<5} {str(c['value'])[:90]!r}")
