import sys, os, json, hashlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.analysis_template import parse_workbook
for p in sys.argv[1:]:
    cells, boxes = read_workbook(p)
    fid = hashlib.sha256(open(p,'rb').read()).hexdigest()
    out = parse_workbook(to_dicts(cells), to_dicts(boxes), os.path.basename(p), fid)
    print("="*90); print(os.path.basename(p), "cells", len(cells), "textboxes", len(boxes))
    log = out["parse_log"][0]; print("row_counts", log["row_counts"]); print("warnings:"); [print("  -",w) for w in log["warnings"]]
    print("campaign:", json.dumps(out["campaign"][0], indent=1))
    for t in ("campaign_group","campaign_analysis_group","campaign_lift_ftb","campaign_kpi","campaign_basket_summary"):
        print(f"--{t}"); [print("  ", {k:v for k,v in r.items() if k not in ('campaign_id','source_file_id')}) for r in out.get(t,[])]
    print("--metric sample"); [print("  ", r["comparison"], r["cohort"], r["group_label"], r["period"], r["metric_name"], r["metric_value"]) for r in out["campaign_group_metric"][:3]]
    print("--top product sample"); [print("  ", r) for r in out["campaign_top_product"][::30]]
    print("--insight sample", out["campaign_insight"][0]["insight_text"][:120])
