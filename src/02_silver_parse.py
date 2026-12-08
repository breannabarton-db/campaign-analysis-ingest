# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Silver — parse campaign analysis workbooks and analysis briefs into typed tables
# MAGIC Parses every bronze file that hasn't been parsed with the current `TEMPLATE_VERSION`
# MAGIC (bump the version to replay all history after a parser change). One campaign = one ticket id
# MAGIC (e.g. `ABC-1234`); if a campaign's workbook is re-sent, the newest file replaces the old rows.

# COMMAND ----------
dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "campaign_analysis")
dbutils.widgets.dropdown("reparse_all", "false", ["true", "false"])
catalog, schema = dbutils.widgets.get("catalog"), dbutils.widgets.get("schema")
reparse_all = dbutils.widgets.get("reparse_all") == "true"
FQ = f"`{catalog}`.`{schema}`"

# COMMAND ----------
import datetime as dt
from collections import defaultdict
from campaign_parser.analysis_template import parse_workbook, TEMPLATE_VERSION
from campaign_parser.brief_template import parse_brief, BRIEF_TEMPLATE_VERSION
from campaign_parser.ddl import SILVER, OUTPUT_TO_TABLE, BRIEF_SILVER, BRIEF_OUTPUT_TO_TABLE, create_tables, rows_to_df

create_tables(spark, FQ, SILVER)
create_tables(spark, FQ, BRIEF_SILVER)

files = spark.sql(f"""
  SELECT f.source_file_id, f.file_name, f.ingested_at
  FROM {FQ}.bronze_campaign_file f
  WHERE f.status = 'ingested' AND coalesce(f.file_type, 'workbook') = 'workbook'
    {'' if reparse_all else f'''AND NOT EXISTS (SELECT 1 FROM {FQ}.silver_parse_log l
          WHERE l.source_file_id = f.source_file_id AND l.template_version = '{TEMPLATE_VERSION}')'''}
  ORDER BY f.ingested_at, f.file_name""").collect()
print(f"{len(files)} workbook(s) to parse with template {TEMPLATE_VERSION}")

# COMMAND ----------
now = dt.datetime.utcnow()
for f in files:
    cells = [r.asDict() for r in spark.table(f"{FQ}.bronze_campaign_cell").where(f"source_file_id = '{f.source_file_id}'").collect()]
    boxes = [r.asDict() for r in spark.table(f"{FQ}.bronze_campaign_textbox").where(f"source_file_id = '{f.source_file_id}'").collect()]
    out = parse_workbook(cells, boxes, f.file_name, f.source_file_id)
    out["parse_log"][0]["parsed_at"] = now
    campaign_id = out["parse_log"][0]["campaign_id"]

    # latest file for a campaign wins: replace that campaign's rows in every silver table
    for key, table in OUTPUT_TO_TABLE.items():
        fq_table = f"{FQ}.{table}"
        if key != "parse_log":
            spark.sql(f"DELETE FROM {fq_table} WHERE campaign_id = '{campaign_id}'")
        rows = out.get(key, [])
        if rows:
            rows_to_df(spark, fq_table, rows).write.mode("append").saveAsTable(fq_table)

    log = out["parse_log"][0]
    print(f"  {campaign_id:<12} {f.file_name}\n     rows={log['row_counts']}")
    for w in log["warnings"]:
        print(f"     WARN {w}")

# COMMAND ----------
# MAGIC %md ### Analysis briefs (.docx)
# MAGIC One brief = one `brief_id` (from the file name). A re-sent brief with the same name replaces the old rows.
# MAGIC Briefs are linked to their workbook in gold via `reward_id`.

# COMMAND ----------
briefs = spark.sql(f"""
  SELECT f.source_file_id, f.file_name, f.ingested_at
  FROM {FQ}.bronze_campaign_file f
  WHERE f.status = 'ingested' AND f.file_type = 'brief'
    {'' if reparse_all else f'''AND NOT EXISTS (SELECT 1 FROM {FQ}.silver_brief_parse_log l
          WHERE l.source_file_id = f.source_file_id AND l.template_version = '{BRIEF_TEMPLATE_VERSION}')'''}
  ORDER BY f.ingested_at, f.file_name""").collect()
print(f"{len(briefs)} brief(s) to parse with template {BRIEF_TEMPLATE_VERSION}")

for f in briefs:
    elems = [r.asDict() for r in spark.table(f"{FQ}.bronze_campaign_brief_element")
             .where(f"source_file_id = '{f.source_file_id}'").collect()]
    out = parse_brief(elems, f.file_name, f.source_file_id)
    out["brief_parse_log"][0]["parsed_at"] = now
    brief_id = out["brief_parse_log"][0]["brief_id"]
    for key, table in BRIEF_OUTPUT_TO_TABLE.items():
        fq_table = f"{FQ}.{table}"
        if key != "brief_parse_log":
            spark.sql(f"DELETE FROM {fq_table} WHERE brief_id = '{brief_id}'")
        rows = out.get(key, [])
        if rows:
            rows_to_df(spark, fq_table, rows).write.mode("append").saveAsTable(fq_table)
    log = out["brief_parse_log"][0]
    print(f"  {brief_id}\n     rows={log['row_counts']}")
    for w in log["warnings"]:
        print(f"     WARN {w}")
    for i in out.get("campaign_brief_issue", []):
        print(f"     ISSUE {i['issue_type']}: {i['issue_detail']}")
