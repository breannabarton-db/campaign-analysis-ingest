import sys, os, json
from collections import Counter
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.analysis_template import parse_workbook
for p in sys.argv[1:]:
    c, b = read_workbook(p); out = parse_workbook(to_dicts(c), to_dicts(b), os.path.basename(p), "x")
    log = out["parse_log"][0]
    print(os.path.basename(p)[:40], "| source cells", log["source_cell_count"], "| unmapped", log["unmapped_cell_count"], "| lineage rows", len(out["cell_lineage"]))
    for w in log["warnings"]: print("   WARN", w)
    print("  ", Counter((l["sheet_name"], l["silver_table"], l["role"]) for l in out["cell_lineage"]).most_common())
