# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Bronze — land campaign analysis workbooks (.xlsx) and analysis briefs (.docx) losslessly
# MAGIC Scans the UC Volume landing folder, skips files already ingested (by SHA-256 of the bytes),
# MAGIC and explodes every new workbook into **one row per non-empty cell** (value + formula + merge info)
# MAGIC plus **one row per text box** (analyst insights). Briefs become **one row per paragraph / table cell**. Nothing is interpreted here, so a layout change
# MAGIC never loses data — the silver parser can be fixed and replayed from bronze.

# COMMAND ----------
dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "campaign_analysis")
dbutils.widgets.text("volume", "raw_files")
dbutils.widgets.text("landing_subdir", "campaign_analysis")

catalog, schema = dbutils.widgets.get("catalog"), dbutils.widgets.get("schema")
volume, subdir = dbutils.widgets.get("volume"), dbutils.widgets.get("landing_subdir")
FQ = f"`{catalog}`.`{schema}`"
LANDING = f"/Volumes/{catalog}/{schema}/{volume}/{subdir}"

# COMMAND ----------
import datetime as dt, hashlib, io, os, traceback
from campaign_parser.xlsx_reader import read_workbook, to_dicts
from campaign_parser.docx_reader import read_docx, to_dicts as docx_dicts
from campaign_parser.ddl import BRONZE, create_tables, rows_to_df

spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`")
spark.sql(f"CREATE VOLUME IF NOT EXISTS `{catalog}`.`{schema}`.`{volume}`")
os.makedirs(LANDING, exist_ok=True)
create_tables(spark, FQ, BRONZE)

# COMMAND ----------
candidates = []
for root, _, files in os.walk(LANDING):
    for f in files:
        if f.lower().endswith((".xlsx", ".xlsm", ".docx")) and not f.startswith("~$"):
            candidates.append(os.path.join(root, f))

seen = {r.source_file_id for r in spark.table(f"{FQ}.bronze_campaign_file")
        .where("status = 'ingested'").select("source_file_id").collect()}
print(f"{len(candidates)} workbook(s) in {LANDING}; {len(seen)} already ingested")

now = dt.datetime.utcnow()
file_rows, cell_rows, box_rows, elem_rows, failures = [], [], [], [], []
for path in sorted(candidates):
    data = open(path, "rb").read()
    fid = hashlib.sha256(data).hexdigest()
    if fid in seen:
        continue
    name = os.path.basename(path)
    rec = {"source_file_id": fid, "file_path": path, "file_name": name, "file_size": len(data),
           "file_modified_at": dt.datetime.utcfromtimestamp(os.path.getmtime(path)), "ingested_at": now}
    try:
        meta = {"source_file_id": fid, "file_name": name, "ingested_at": now}
        if name.lower().endswith(".docx"):
            elems = read_docx(io.BytesIO(data))
            elem_rows += [{**e, **meta} for e in docx_dicts(elems)]
            file_rows.append({**rec, "status": "ingested", "file_type": "brief", "element_count": len(elems)})
            print(f"  + {name}: {len(elems)} paragraphs/table cells")
        else:
            cells, boxes = read_workbook(io.BytesIO(data))
            cell_rows += [{**c, **meta} for c in to_dicts(cells)]
            box_rows += [{**b, **meta} for b in to_dicts(boxes)]
            file_rows.append({**rec, "status": "ingested", "file_type": "workbook",
                              "cell_count": len(cells), "textbox_count": len(boxes)})
            print(f"  + {name}: {len(cells)} cells, {len(boxes)} text boxes")
    except Exception as e:  # keep going; record the failure for alerting
        failures.append(name)
        file_rows.append({**rec, "status": "failed", "error": traceback.format_exc()[-4000:]})
        print(f"  ! {name}: {e}")

# COMMAND ----------
if cell_rows:
    rows_to_df(spark, f"{FQ}.bronze_campaign_cell", cell_rows).write.mode("append").saveAsTable(f"{FQ}.bronze_campaign_cell")
if box_rows:
    rows_to_df(spark, f"{FQ}.bronze_campaign_textbox", box_rows).write.mode("append").saveAsTable(f"{FQ}.bronze_campaign_textbox")
if elem_rows:
    rows_to_df(spark, f"{FQ}.bronze_campaign_brief_element", elem_rows).write.mode("append").saveAsTable(f"{FQ}.bronze_campaign_brief_element")
if file_rows:   # manifest last, so a crash above leaves the file eligible for retry
    rows_to_df(spark, f"{FQ}.bronze_campaign_file", file_rows).write.mode("append").saveAsTable(f"{FQ}.bronze_campaign_file")

print(f"ingested {len(file_rows) - len(failures)} new file(s), {len(failures)} failure(s)")
if failures:
    raise RuntimeError(f"Failed to read workbooks: {failures}")
