"""Delta table DDL + a small row->DataFrame helper that coerces python values to the table schema."""
import datetime as dt

BRONZE = {
    "bronze_campaign_file": """
        source_file_id STRING COMMENT 'sha256 of file bytes', file_path STRING, file_name STRING,
        file_size BIGINT, file_modified_at TIMESTAMP, ingested_at TIMESTAMP,
        status STRING COMMENT 'ingested | failed', error STRING, cell_count BIGINT, textbox_count BIGINT,
        file_type STRING COMMENT 'workbook (.xlsx) | brief (.docx); NULL = workbook (pre-brief rows)',
        element_count BIGINT""",
    "bronze_campaign_brief_element": """
        source_file_id STRING, file_name STRING, element_seq INT, element_ref STRING COMMENT 'P<n> paragraph | T<t>R<r>C<c> table cell',
        element_type STRING, table_index INT, row_index INT, col_index INT, style STRING, text STRING,
        ingested_at TIMESTAMP""",
    "bronze_campaign_cell": """
        source_file_id STRING, file_name STRING, sheet_name STRING, sheet_index INT, cell_ref STRING,
        row_num INT, col_num INT, value STRING, value_type STRING, formula STRING, merged_range STRING,
        ingested_at TIMESTAMP""",
    "bronze_campaign_textbox": """
        source_file_id STRING, file_name STRING, sheet_name STRING, sheet_index INT, anchor_row INT,
        anchor_col INT, shape_name STRING, text STRING, ingested_at TIMESTAMP""",
}

_BASE = "campaign_id STRING, source_file_id STRING"
SILVER = {
    "silver_campaign": f"""{_BASE}, source_file_name STRING, template_version STRING, analysis_date DATE,
        report_title STRING,
        file_title STRING, campaign_name STRING, campaign_start_date DATE, campaign_end_date DATE,
        campaign_details STRING, reward_id STRING, reward_name STRING, reward_validity_days INT,
        reward_validity_raw STRING, pre_period_start DATE, pre_period_end DATE, pre_period_days INT,
        during_period_start DATE, during_period_end DATE, during_period_days INT,
        post_period_start DATE, post_period_end DATE, post_period_days INT, design_note STRING""",
    "silver_campaign_group": f"""{_BASE}, group_code STRING, group_label STRING, group_role STRING,
        description STRING, member_count BIGINT""",
    "silver_campaign_analysis_group": f"""{_BASE}, group_ordinal INT, group_label STRING,
        member_count BIGINT, population_scope STRING""",
    "silver_campaign_group_metric": f"""{_BASE}, block_seq INT, block_title STRING, comparison STRING,
        cohort STRING, group_label STRING, group_role STRING, period STRING, metric_name STRING,
        metric_label STRING, metric_value DOUBLE, cell_ref STRING""",
    "silver_campaign_excel_delta": f"""{_BASE}, block_seq INT, comparison STRING, cohort STRING,
        row_label STRING, delta_kind STRING, group_label STRING, metric_name STRING, excel_value DOUBLE,
        is_formula BOOLEAN, cell_ref STRING""",
    "silver_campaign_lift_ftb": f"""{_BASE}, group_label STRING, group_role STRING, total_members BIGINT,
        eligible_buyers_pre BIGINT, eligible_buyers_during BIGINT, first_time_buyers BIGINT,
        pct_first_time DOUBLE, excel_conversion_rate DOUBLE COMMENT 'Grp X LIFT % cell, when present'""",
    "silver_campaign_kpi": f"""{_BASE}, sheet_name STRING, question_type STRING, kpi_name STRING,
        kpi_label STRING, kpi_value DOUBLE""",
    "silver_campaign_top_product": f"""{_BASE}, list_type STRING, rank INT, product_name STRING,
        product_department STRING, product_category STRING, product_reporting_group STRING,
        sales DOUBLE, units_sold DOUBLE, transaction_count BIGINT, member_count BIGINT""",
    "silver_campaign_basket_summary": f"""{_BASE}, basket_context STRING, includes_fuel BOOLEAN,
        member_count BIGINT, total_sales DOUBLE, total_units DOUBLE, fuel_units DOUBLE, merch_sales DOUBLE,
        merch_units DOUBLE, total_transactions BIGINT, total_visits BIGINT""",
    "silver_campaign_question_result": f"""{_BASE}, sheet_name STRING, sheet_title STRING, question_seq INT,
        question_text STRING, question_type STRING, sub_label STRING, table_seq INT, row_seq INT,
        row_json STRING COMMENT 'raw answer row as JSON - template-agnostic catch-all'""",
    "silver_campaign_insight": f"""{_BASE}, sheet_name STRING, anchor_row INT, insight_seq INT,
        insight_text STRING COMMENT 'analyst-written finding from the workbook text box'""",
    "silver_parse_log": f"""{_BASE}, source_file_name STRING, template_version STRING, parsed_at TIMESTAMP,
        warning_count INT, warnings ARRAY<STRING>, row_counts STRING,
        source_cell_count INT, unmapped_cell_count INT COMMENT 'non-empty source cells with no lineage row - must be 0'""",
    "silver_cell_lineage": f"""{_BASE}, sheet_name STRING, cell_ref STRING, row_num INT, col_num INT,
        source_value STRING, silver_table STRING, silver_field STRING,
        role STRING COMMENT 'value | label | header | derived (Excel formula, recomputed in gold) | legend',
        record_key STRING""",
}

_BB = "brief_id STRING COMMENT 'from brief file name', source_file_id STRING"
BRIEF_SILVER = {
    "silver_campaign_brief": f"""{_BB}, source_file_name STRING, template_version STRING, brief_title STRING,
        campaign_name STRING, business_question STRING, campaign_details STRING, target_audience STRING,
        business_units ARRAY<STRING>, qualifying_product_codes ARRAY<STRING>, group_design_note STRING,
        start_date DATE, start_time STRING, start_timezone STRING, end_date DATE, end_time STRING, end_timezone STRING,
        reward_id STRING COMMENT 'join key to the workbook (silver_campaign.reward_id)', reward_validity_days INT,
        reward_validity_raw STRING""",
    "silver_campaign_brief_field": f"""{_BB}, section STRING, field_label STRING, field_value STRING, element_ref STRING""",
    "silver_campaign_brief_group": f"""{_BB}, group_code STRING, group_role STRING, group_description STRING,
        audience_name STRING, element_ref STRING""",
    "silver_campaign_brief_question": f"""{_BB}, section STRING, question_seq INT, question_text STRING,
        question_type STRING COMMENT 'same vocabulary as silver_campaign_question_result.question_type where applicable',
        element_ref STRING""",
    "silver_campaign_brief_definition": f"""{_BB}, section STRING, definition_label STRING, formula_text STRING,
        context_text STRING, element_ref STRING""",
    "silver_campaign_brief_note": f"""{_BB}, section STRING, note_text STRING, element_ref STRING""",
    "silver_campaign_brief_issue": f"""{_BB}, issue_type STRING, issue_detail STRING, element_ref STRING""",
    "silver_brief_lineage": f"""{_BB}, element_ref STRING, source_text STRING, silver_table STRING,
        silver_field STRING, role STRING""",
    "silver_brief_parse_log": f"""{_BB}, source_file_name STRING, template_version STRING, parsed_at TIMESTAMP,
        element_count INT, unmapped_element_count INT, warning_count INT, warnings ARRAY<STRING>, row_counts STRING""",
}
BRIEF_OUTPUT_TO_TABLE = {k.replace("silver_", "", 1) if k.startswith("silver_campaign") else k.replace("silver_", ""): k
                         for k in BRIEF_SILVER}

# parser output key -> silver table
OUTPUT_TO_TABLE = {k.replace("silver_", ""): k for k in SILVER}


def _split_cols(cols: str) -> list[str]:
    """Split a column DDL list on top-level commas (ignores commas inside <> and quotes)."""
    parts, depth, quote, cur = [], 0, False, ""
    for ch in cols:
        if ch == "'":
            quote = not quote
        elif not quote and ch == "<":
            depth += 1
        elif not quote and ch == ">":
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            parts.append(cur.strip()); cur = ""
        else:
            cur += ch
    return [p for p in parts + [cur.strip()] if p]


def create_tables(spark, fq_schema: str, ddl: dict):
    """Create tables; add any columns that are new in the DDL (additive schema evolution)."""
    for name, cols in ddl.items():
        fq = f"{fq_schema}.{name}"
        spark.sql(f"CREATE TABLE IF NOT EXISTS {fq} ({cols}) "
                  f"TBLPROPERTIES ('delta.enableChangeDataFeed' = 'true')")
        existing = {f.name.lower() for f in spark.table(fq).schema.fields}
        new = [c for c in _split_cols(cols) if c.split()[0].lower() not in existing]
        if new:
            spark.sql(f"ALTER TABLE {fq} ADD COLUMNS ({', '.join(new)})")


def _coerce(v, typ):
    from pyspark.sql import types as T
    if v is None:
        return None
    if isinstance(typ, (T.LongType, T.IntegerType)):
        return int(round(float(v)))
    if isinstance(typ, T.DoubleType):
        return float(v)
    if isinstance(typ, T.BooleanType):
        return bool(v)
    if isinstance(typ, T.DateType):
        return v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v))
    if isinstance(typ, T.TimestampType):
        return v if isinstance(v, dt.datetime) else dt.datetime.fromisoformat(str(v))
    if isinstance(typ, T.ArrayType):
        return [str(x) for x in v]
    return str(v)


def rows_to_df(spark, table: str, rows: list[dict]):
    schema = spark.table(table).schema
    data = [tuple(_coerce(r.get(f.name), f.dataType) for f in schema.fields) for r in rows]
    return spark.createDataFrame(data, schema)
