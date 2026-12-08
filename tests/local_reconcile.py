import sys, os, hashlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.analysis_template import parse_workbook
for p in sys.argv[1:]:
    c,b=read_workbook(p); out=parse_workbook(to_dicts(c),to_dicts(b),os.path.basename(p),"x")
    m={}
    for r in out["campaign_group_metric"]:
        m[(r["block_seq"],r["group_label"],r["period"],r["metric_name"])]=r["metric_value"]
    ok=bad=0; deltas={}
    for d in out["campaign_excel_delta"]:
        if d["delta_kind"]!="group_delta": continue
        cur="post" if d["comparison"]=="post_vs_pre" else "during"
        pre=m[(d["block_seq"],d["group_label"],"pre",d["metric_name"])]; cv=m[(d["block_seq"],d["group_label"],cur,d["metric_name"])]
        calc=(cv-pre)/pre if pre else None; deltas[(d["block_seq"],d["group_label"],d["metric_name"])]=calc
        if calc is not None and abs(calc-d["excel_value"])<1e-6: ok+=1
        else: bad+=1; print("  MISMATCH",d["cell_ref"],d["group_label"],d["metric_name"],calc,d["excel_value"])
    for d in out["campaign_excel_delta"]:
        if d["delta_kind"]!="true_impact": continue
        t=[v for (bs,g,mn),v in deltas.items() if bs==d["block_seq"] and mn==d["metric_name"] and "test" in g.lower()][0]
        k=[v for (bs,g,mn),v in deltas.items() if bs==d["block_seq"] and mn==d["metric_name"] and "control" in g.lower()][0]
        if abs((t-k)-d["excel_value"])<1e-6: ok+=1
        else: bad+=1; print("  TI MISMATCH",d["cell_ref"],d["metric_name"],t-k,d["excel_value"])
    nf=sum(1 for d in out["campaign_excel_delta"] if not d["is_formula"])
    print(os.path.basename(p),"reconciled ok",ok,"mismatch",bad,"| hard-coded (non-formula) delta cells:",nf,"of",len(out["campaign_excel_delta"]))
