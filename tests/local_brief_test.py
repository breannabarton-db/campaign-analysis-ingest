import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from campaign_parser.docx_reader import read_docx, to_dicts
from campaign_parser.brief_template import parse_brief
for p in sys.argv[1:]:
    out = parse_brief(to_dicts(read_docx(p)), os.path.basename(p), "x")
    log = out["brief_parse_log"][0]
    print("=" * 90); print(os.path.basename(p), "| elements", log["element_count"], "| unmapped", log["unmapped_element_count"])
    print("rows", log["row_counts"]); [print("  WARN", w) for w in log["warnings"]]
    b = {k: v for k, v in out["campaign_brief"][0].items() if k not in ("source_file_id",)}
    print(json.dumps(b, indent=1)[:1600])
    for t in ("campaign_brief_group", "campaign_brief_definition", "campaign_brief_note", "campaign_brief_issue"):
        print("--", t); [print("   ", {k: v for k, v in r.items() if k not in ("brief_id", "source_file_id")}) for r in out.get(t, [])]
    print("-- questions"); [print(f"    {q['section']:<18} {q['question_type']:<34} {q['question_text'][:70]}") for q in out["campaign_brief_question"]]
