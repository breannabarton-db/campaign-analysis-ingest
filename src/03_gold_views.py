# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Gold — every workbook section exposed, recomputed impact metrics, lineage + coverage gate
# MAGIC | Workbook section | Gold view |
# MAGIC |---|---|
# MAGIC | Customer Behavior · header, groups A/C, pre/during/post windows | `gold_campaign` |
# MAGIC | Customer Behavior · Analysis Groups | `gold_analysis_group` |
# MAGIC | Customer Behavior · DURING/POST vs PRE blocks (overall + selective) | `gold_group_period_metric` → `gold_group_change` → `gold_true_impact` |
# MAGIC | Customer Behavior · LIFT % & first-time buyers | `gold_first_time_buyers` |
# MAGIC | Reward Behavior / Basket Analysis · single-value answers | `gold_campaign_kpi` |
# MAGIC | Reward Behavior / Basket Analysis · top-30 lists | `gold_top_product` |
# MAGIC | Reward Behavior / Basket Analysis · basket spend with/without fuel | `gold_basket_summary` |
# MAGIC | All Q&A tables, raw (catch-all) | `gold_question_answer` |
# MAGIC | Text boxes (analyst findings) | `gold_campaign_insight` |
# MAGIC | One row per campaign | `gold_campaign_scorecard` |
# MAGIC | Cell → silver → gold map | `gold_cell_lineage` |
# MAGIC | Analysis brief (.docx): test details, audience, groups | `gold_campaign_brief`, `gold_campaign_brief_group` |
# MAGIC | Analysis brief: requested questions (answered or not) | `gold_campaign_requested_question` |
# MAGIC | Analysis brief: formulas, notes, issues | `gold_campaign_brief_definition`, `gold_campaign_brief_note`, `gold_campaign_brief_issue` |
# MAGIC | Brief element → silver → gold map | `gold_brief_lineage` |

# COMMAND ----------
dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "campaign_analysis")
FQ = f"`{dbutils.widgets.get('catalog')}`.`{dbutils.widgets.get('schema')}`"

# COMMAND ----------
VIEWS = {}

VIEWS["gold_campaign"] = f"""
SELECT c.* EXCEPT (source_file_id, template_version),
       g.control_group_label, g.control_group_description, g.control_members,
       g.test_group_label, g.test_group_description, g.test_members,
       c.source_file_id
FROM {FQ}.silver_campaign c
LEFT JOIN (
  SELECT campaign_id,
    MAX(CASE WHEN group_role = 'control' THEN group_label END)  AS control_group_label,
    MAX(CASE WHEN group_role = 'control' THEN description END)  AS control_group_description,
    MAX(CASE WHEN group_role = 'control' THEN member_count END) AS control_members,
    MAX(CASE WHEN group_role = 'test'    THEN group_label END)  AS test_group_label,
    MAX(CASE WHEN group_role = 'test'    THEN description END)  AS test_group_description,
    MAX(CASE WHEN group_role = 'test'    THEN member_count END) AS test_members
  FROM {FQ}.silver_campaign_group GROUP BY campaign_id) g USING (campaign_id)"""

VIEWS["gold_analysis_group"] = f"""
SELECT campaign_id, group_ordinal, group_label, population_scope, member_count
FROM {FQ}.silver_campaign_analysis_group"""

# The Pre rows are repeated in every block of a workbook, so collapse them to one value per window.
VIEWS["gold_group_period_metric"] = f"""
SELECT campaign_id, cohort, comparison, group_label, group_role, period, metric_name,
       MAX(metric_label) AS metric_label, MAX(metric_value) AS metric_value,
       MIN(metric_value) <> MAX(metric_value) AS has_conflicting_values,
       array_sort(collect_set(cell_ref)) AS source_cells
FROM {FQ}.silver_campaign_group_metric
GROUP BY ALL"""

# Workbook colour code: >= +2% positive, <= -2% negative, otherwise flat.
BAND = lambda col: f"""CASE WHEN {col} IS NULL THEN NULL WHEN {col} >= 0.02 THEN 'positive'
                            WHEN {col} <= -0.02 THEN 'negative' ELSE 'flat' END"""

VIEWS["gold_group_change"] = f"""
WITH m AS (SELECT * FROM {FQ}.gold_group_period_metric)
SELECT b.campaign_id, b.cohort, b.comparison, b.group_label, b.group_role, b.metric_name, b.metric_label,
       b.metric_value AS pre_value, c.metric_value AS compare_value,
       try_divide(c.metric_value - b.metric_value, b.metric_value) AS pct_change,
       {BAND('try_divide(c.metric_value - b.metric_value, b.metric_value)')} AS change_band
FROM m b JOIN m c
  ON  b.campaign_id = c.campaign_id AND b.cohort = c.cohort AND b.comparison = c.comparison
  AND b.group_label = c.group_label AND b.metric_name = c.metric_name
  AND b.period = 'pre' AND c.period = CASE b.comparison WHEN 'post_vs_pre' THEN 'post' ELSE 'during' END"""

# Difference-in-differences: the test group's % change minus the control group's % change (the workbook's 'True Impact').
VIEWS["gold_true_impact"] = f"""
SELECT t.campaign_id, t.comparison, t.metric_name, t.metric_label,
       t.group_label AS test_group, k.group_label AS control_group,
       t.pct_change AS test_pct_change, k.pct_change AS control_pct_change,
       t.pct_change - k.pct_change AS true_impact,
       {BAND('t.pct_change - k.pct_change')} AS impact_band
FROM {FQ}.gold_group_change t
JOIN {FQ}.gold_group_change k
  ON t.campaign_id = k.campaign_id AND t.comparison = k.comparison AND t.metric_name = k.metric_name
 AND t.cohort = 'overall' AND k.cohort = 'overall' AND t.group_role = 'test' AND k.group_role = 'control'"""

VIEWS["gold_first_time_buyers"] = f"""
SELECT campaign_id, group_label, group_role, total_members, eligible_buyers_pre, eligible_buyers_during,
       first_time_buyers, pct_first_time,
       try_divide(eligible_buyers_during, total_members) AS conversion_rate,
       excel_conversion_rate,
       try_divide(try_divide(eligible_buyers_during, total_members),
                  MAX(CASE WHEN group_role = 'control' THEN try_divide(eligible_buyers_during, total_members) END)
                    OVER (PARTITION BY campaign_id)) - 1 AS conversion_lift_vs_control
FROM {FQ}.silver_campaign_lift_ftb"""

VIEWS["gold_campaign_kpi"] = f"""
SELECT campaign_id, sheet_name, question_type, kpi_name, kpi_label, kpi_value
FROM {FQ}.silver_campaign_kpi"""

VIEWS["gold_top_product"] = f"""
SELECT campaign_id, list_type, rank, product_name, product_department, product_category,
       product_reporting_group, sales, units_sold, transaction_count, member_count,
       try_divide(sales, units_sold) AS avg_unit_price,
       try_divide(sales, SUM(sales) OVER (PARTITION BY campaign_id, list_type)) AS share_of_list_sales
FROM {FQ}.silver_campaign_top_product"""

VIEWS["gold_basket_summary"] = f"""
SELECT campaign_id, basket_context, includes_fuel, member_count, total_visits, total_transactions,
       total_sales, total_units, fuel_units, merch_sales, merch_units,
       try_divide(total_sales, total_visits)  AS sales_per_visit,
       try_divide(merch_sales, total_visits)  AS merch_sales_per_visit,
       try_divide(fuel_units, total_visits)   AS fuel_gallons_per_visit,
       try_divide(merch_units, total_visits)  AS merch_units_per_visit
FROM {FQ}.silver_campaign_basket_summary"""

VIEWS["gold_question_answer"] = f"""
SELECT campaign_id, sheet_name, sheet_title, question_seq, question_text, question_type, sub_label,
       table_seq, row_seq, from_json(row_json, 'MAP<STRING,STRING>') AS answer
FROM {FQ}.silver_campaign_question_result"""

VIEWS["gold_campaign_insight"] = f"""
SELECT i.campaign_id, c.campaign_name, i.sheet_name AS section, i.insight_seq, i.insight_text
FROM {FQ}.silver_campaign_insight i LEFT JOIN {FQ}.silver_campaign c USING (campaign_id)"""

VIEWS["gold_campaign_scorecard"] = f"""
WITH kpi AS (
  SELECT campaign_id,
    MAX(CASE WHEN kpi_name = 'total_rewards_issued'   THEN kpi_value END) AS rewards_issued,
    MAX(CASE WHEN kpi_name = 'total_rewards_redeemed' THEN kpi_value END) AS rewards_redeemed,
    MAX(CASE WHEN kpi_name = 'redemption_rate'        THEN kpi_value END) AS redemption_rate,
    MAX(CASE WHEN kpi_name = 'avg_days_to_redeem'     THEN kpi_value END) AS avg_days_to_redeem,
    MAX(CASE WHEN kpi_name = 'avg_days_to_complete_qualifying' THEN kpi_value END) AS avg_days_to_complete
  FROM {FQ}.silver_campaign_kpi GROUP BY campaign_id),
ti AS (
  SELECT campaign_id,
    MAX(CASE WHEN metric_name = 'eligible_transactions_per_member' THEN true_impact END) AS ti_eligible_txns_per_member,
    MAX(CASE WHEN metric_name = 'sales_per_member'                 THEN true_impact END) AS ti_sales_per_member,
    MAX(CASE WHEN metric_name = 'non_fuel_sales_per_member'        THEN true_impact END) AS ti_non_fuel_sales_per_member,
    MAX(CASE WHEN metric_name = 'member_count'                     THEN true_impact END) AS ti_active_members
  FROM {FQ}.gold_true_impact WHERE comparison = 'during_vs_pre' GROUP BY campaign_id),
ftb AS (
  SELECT campaign_id,
    MAX(CASE WHEN group_role = 'test'    THEN conversion_rate END) AS test_conversion_rate,
    MAX(CASE WHEN group_role = 'control' THEN conversion_rate END) AS control_conversion_rate,
    MAX(CASE WHEN group_role = 'test'    THEN conversion_lift_vs_control END) AS conversion_lift,
    MAX(CASE WHEN group_role = 'test'    THEN pct_first_time END) AS test_first_time_buyer_rate,
    MAX(CASE WHEN group_role = 'control' THEN pct_first_time END) AS control_first_time_buyer_rate
  FROM {FQ}.gold_first_time_buyers GROUP BY campaign_id)
SELECT c.campaign_id, c.campaign_name, c.analysis_date, c.campaign_start_date, c.campaign_end_date,
       c.during_period_days, c.reward_id, c.reward_name, c.reward_validity_days,
       c.control_members, c.test_members,
       kpi.* EXCEPT (campaign_id), ti.* EXCEPT (campaign_id), ftb.* EXCEPT (campaign_id)
FROM {FQ}.gold_campaign c
LEFT JOIN kpi USING (campaign_id) LEFT JOIN ti USING (campaign_id) LEFT JOIN ftb USING (campaign_id)"""

VIEWS["dq_excel_delta_reconciliation"] = f"""
WITH calc AS (
  SELECT campaign_id, cohort, comparison, group_label, metric_name, pct_change AS calc_value, 'group_delta' AS delta_kind
  FROM {FQ}.gold_group_change
  UNION ALL
  SELECT campaign_id, 'overall', comparison, NULL, metric_name, true_impact, 'true_impact' FROM {FQ}.gold_true_impact)
SELECT e.campaign_id, e.cell_ref, e.delta_kind, e.cohort, e.comparison, e.group_label, e.metric_name,
       e.excel_value, c.calc_value, e.is_formula,
       CASE WHEN c.calc_value IS NULL THEN 'NOT_RECOMPUTABLE'
            WHEN abs(e.excel_value - c.calc_value) <= 1e-6 THEN 'MATCH' ELSE 'MISMATCH' END AS status
FROM {FQ}.silver_campaign_excel_delta e
LEFT JOIN calc c
  ON e.campaign_id = c.campaign_id AND e.cohort = c.cohort AND e.comparison = c.comparison
 AND e.metric_name = c.metric_name AND e.delta_kind = c.delta_kind
 AND (e.delta_kind = 'true_impact' OR e.group_label = c.group_label)
UNION ALL
SELECT campaign_id, NULL, 'conversion_rate', NULL, NULL, group_label, 'conversion_rate',
       excel_conversion_rate, conversion_rate, true,
       CASE WHEN abs(excel_conversion_rate - conversion_rate) <= 1e-6 THEN 'MATCH' ELSE 'MISMATCH' END
FROM {FQ}.gold_first_time_buyers WHERE excel_conversion_rate IS NOT NULL"""

# silver table -> where it surfaces in gold
VIEWS["gold_lineage_map"] = """
SELECT * FROM VALUES
  ('silver_campaign',                 'gold_campaign',                 'same column name; also gold_campaign_scorecard'),
  ('silver_campaign_group',           'gold_campaign',                 'control_* / test_* columns'),
  ('silver_campaign_analysis_group',  'gold_analysis_group',           'same column name'),
  ('silver_campaign_group_metric',    'gold_group_period_metric',      'metric_value (pivot keys: cohort, comparison, group_label, period, metric_name); feeds gold_group_change, gold_true_impact'),
  ('silver_campaign_excel_delta',     'gold_group_change / gold_true_impact', 'recomputed as pct_change / true_impact; Excel value checked in dq_excel_delta_reconciliation'),
  ('silver_campaign_lift_ftb',        'gold_first_time_buyers',        'same column name; excel_conversion_rate checked in dq_excel_delta_reconciliation'),
  ('silver_campaign_kpi',             'gold_campaign_kpi',             'kpi_value keyed by kpi_name; pivoted into gold_campaign_scorecard'),
  ('silver_campaign_top_product',     'gold_top_product',              'same column name'),
  ('silver_campaign_basket_summary',  'gold_basket_summary',           'same column name'),
  ('silver_campaign_question_result', 'gold_question_answer',          'answer map (raw, all Q&A rows)'),
  ('silver_campaign_insight',         'gold_campaign_insight',         'insight_text'),
  ('template_constant',               'gold_group_change / gold_true_impact', 'change_band / impact_band (+/-2% thresholds)'),
  ('silver_campaign_brief',           'gold_campaign_brief',           'same column name (campaign_name -> brief_campaign_name); linked on reward_id'),
  ('silver_campaign_brief_group',     'gold_campaign_brief_group',     'also pivoted into gold_campaign_brief control_/test_ columns'),
  ('silver_campaign_brief_question',  'gold_campaign_requested_question', 'question_text, question_type + answer_status / answered_in'),
  ('silver_campaign_brief_definition','gold_campaign_brief_definition','definition_label, formula_text'),
  ('silver_campaign_brief_note',      'gold_campaign_brief_note',      'note_text'),
  ('silver_campaign_brief_issue',     'gold_campaign_brief_issue',     'issue_type, issue_detail (+ brief-vs-workbook cross-checks)')
AS t(silver_table, gold_view, gold_column_rule)"""

VIEWS["gold_cell_lineage"] = f"""
SELECT l.campaign_id, l.sheet_name, l.cell_ref, l.row_num, l.col_num, l.source_value, l.role,
       l.silver_table, l.silver_field, m.gold_view, m.gold_column_rule, l.record_key
FROM {FQ}.silver_cell_lineage l LEFT JOIN {FQ}.gold_lineage_map m USING (silver_table)"""

# ----------------------------------------------------------------------------- analysis briefs (.docx)
# A brief is linked to its workbook by reward_id (brief file names carry no ticket id).
BRIEF_LINK = f"""(SELECT b.brief_id, c.campaign_id
                  FROM {FQ}.silver_campaign_brief b JOIN {FQ}.silver_campaign c ON b.reward_id = c.reward_id)"""

VIEWS["gold_campaign_brief"] = f"""
SELECT l.campaign_id,
       CASE WHEN l.campaign_id IS NULL THEN 'no_matching_workbook' ELSE 'matched_on_reward_id' END AS match_status,
       b.brief_id, b.brief_title, b.campaign_name AS brief_campaign_name, b.business_question, b.campaign_details,
       b.target_audience, b.business_units, b.qualifying_product_codes, b.group_design_note,
       b.start_date, b.start_time, b.start_timezone, b.end_date, b.end_time, b.end_timezone,
       b.reward_id, b.reward_validity_days, b.reward_validity_raw,
       g.control_group_code, g.control_audience_name, g.test_group_code, g.test_audience_name,
       b.source_file_name, b.source_file_id
FROM {FQ}.silver_campaign_brief b
LEFT JOIN {BRIEF_LINK} l USING (brief_id)
LEFT JOIN (SELECT brief_id,
             MAX(CASE WHEN group_role = 'control' THEN group_code END)    AS control_group_code,
             MAX(CASE WHEN group_role = 'control' THEN audience_name END) AS control_audience_name,
             MAX(CASE WHEN group_role = 'test'    THEN group_code END)    AS test_group_code,
             MAX(CASE WHEN group_role = 'test'    THEN audience_name END) AS test_audience_name
           FROM {FQ}.silver_campaign_brief_group GROUP BY brief_id) g USING (brief_id)"""

VIEWS["gold_campaign_brief_group"] = f"""
SELECT l.campaign_id, g.brief_id, g.group_code, g.group_role, g.group_description, g.audience_name
FROM {FQ}.silver_campaign_brief_group g LEFT JOIN {BRIEF_LINK} l USING (brief_id)"""

# Which requested questions does the workbook answer, and where?
ANSWER_MAP = """
SELECT * FROM VALUES
  ('reward_redemption_rate',           'gold_campaign_kpi',        'workbook_question'),
  ('reward_days_to_redeem',            'gold_campaign_kpi',        'workbook_question'),
  ('products_in_redemption_basket',    'gold_top_product',         'workbook_question'),
  ('basket_spend_redemption',          'gold_basket_summary',      'workbook_question'),
  ('days_to_complete_qualifying',      'gold_campaign_kpi',        'workbook_question'),
  ('products_qualifying_items',        'gold_top_product',         'workbook_question'),
  ('products_companion_to_qualifying', 'gold_top_product',         'workbook_question'),
  ('basket_spend_qualifying',          'gold_basket_summary',      'workbook_question'),
  ('pre_during_post_change',           'gold_group_change',        'group_change'),
  ('behavior_change_first_time',       'gold_first_time_buyers',   'first_time_buyers'),
  ('conversion_lift',                  'gold_first_time_buyers',   'first_time_buyers'),
  ('single_item_purchasers',           'gold_analysis_group',      'single_item_group'),
  ('statistical_significance',         NULL,                       'not_produced'),
  ('roi',                              NULL,                       'not_produced'),
  ('clv_rfm_migration',                NULL,                       'not_produced')
AS t(question_type, answered_in, evidence)"""

VIEWS["gold_campaign_requested_question"] = f"""
WITH q AS (
  SELECT l.campaign_id, q.* FROM {FQ}.silver_campaign_brief_question q LEFT JOIN {BRIEF_LINK} l USING (brief_id)),
m AS ({ANSWER_MAP}),
ev AS (
  SELECT DISTINCT campaign_id, question_type, 'workbook_question' AS evidence FROM {FQ}.silver_campaign_question_result
  UNION ALL SELECT DISTINCT campaign_id, NULL, 'group_change' FROM {FQ}.silver_campaign_group_metric
  UNION ALL SELECT DISTINCT campaign_id, NULL, 'first_time_buyers' FROM {FQ}.silver_campaign_lift_ftb
  UNION ALL SELECT DISTINCT campaign_id, NULL, 'single_item_group' FROM {FQ}.silver_campaign_analysis_group
            WHERE lower(group_label) RLIKE 'only 1|only one')
SELECT q.campaign_id, q.brief_id, q.section, q.question_seq, q.question_text, q.question_type,
       CASE WHEN q.campaign_id IS NULL THEN 'no_matching_workbook'
            WHEN m.evidence IS NULL OR q.question_type = 'unclassified' THEN 'unclassified'
            WHEN m.evidence = 'not_produced' THEN 'not_in_workbook'
            WHEN EXISTS (SELECT 1 FROM ev WHERE ev.campaign_id = q.campaign_id AND ev.evidence = m.evidence
                           AND (ev.question_type IS NULL OR ev.question_type = q.question_type)) THEN 'answered'
            ELSE 'not_in_workbook' END AS answer_status,
       m.answered_in
FROM q LEFT JOIN m USING (question_type)"""

VIEWS["gold_campaign_brief_definition"] = f"""
SELECT l.campaign_id, d.brief_id, d.section, d.definition_label, d.formula_text, d.context_text
FROM {FQ}.silver_campaign_brief_definition d LEFT JOIN {BRIEF_LINK} l USING (brief_id)"""

VIEWS["gold_campaign_brief_note"] = f"""
SELECT l.campaign_id, n.brief_id, n.section, n.note_text
FROM {FQ}.silver_campaign_brief_note n LEFT JOIN {BRIEF_LINK} l USING (brief_id)"""

# Issues to raise with the business: parser findings + brief-vs-workbook cross-checks
VIEWS["gold_campaign_brief_issue"] = f"""
SELECT l.campaign_id, i.brief_id, 'brief' AS issue_source, i.issue_type, i.issue_detail
FROM {FQ}.silver_campaign_brief_issue i LEFT JOIN {BRIEF_LINK} l USING (brief_id)
UNION ALL
SELECT c.campaign_id, b.brief_id, 'brief_vs_workbook', 'start_date_mismatch',
       'Brief start ' || b.start_date || ' vs workbook ' || c.campaign_start_date
FROM {FQ}.silver_campaign_brief b JOIN {FQ}.silver_campaign c USING (reward_id)
WHERE b.start_date <> c.campaign_start_date
UNION ALL
SELECT c.campaign_id, b.brief_id, 'brief_vs_workbook', 'end_date_mismatch',
       'Brief end ' || b.end_date || ' vs workbook ' || c.campaign_end_date
FROM {FQ}.silver_campaign_brief b JOIN {FQ}.silver_campaign c USING (reward_id)
WHERE b.end_date <> c.campaign_end_date
UNION ALL
SELECT c.campaign_id, b.brief_id, 'brief_vs_workbook', 'reward_validity_mismatch',
       'Brief ' || b.reward_validity_days || ' days vs workbook ' || c.reward_validity_days || ' days'
FROM {FQ}.silver_campaign_brief b JOIN {FQ}.silver_campaign c USING (reward_id)
WHERE b.reward_validity_days <> c.reward_validity_days
UNION ALL
SELECT c.campaign_id, b.brief_id, 'brief_vs_workbook', 'campaign_name_differs',
       'Brief "' || b.campaign_name || '" vs workbook "' || c.campaign_name || '"'
FROM {FQ}.silver_campaign_brief b JOIN {FQ}.silver_campaign c USING (reward_id)
WHERE lower(trim(b.campaign_name)) <> lower(trim(c.campaign_name))
UNION ALL
SELECT q.campaign_id, q.brief_id, 'brief_vs_workbook', 'requested_but_not_in_workbook',
       q.section || ': ' || q.question_text
FROM {FQ}.gold_campaign_requested_question q WHERE q.answer_status = 'not_in_workbook'"""

VIEWS["gold_brief_lineage"] = f"""
SELECT l.campaign_id, x.brief_id, x.element_ref, x.source_text, x.role, x.silver_table, x.silver_field,
       CASE x.silver_table
         WHEN 'silver_campaign_brief'            THEN 'gold_campaign_brief'
         WHEN 'silver_campaign_brief_field'      THEN 'gold_campaign_brief (unrecognised labels: silver_campaign_brief_field)'
         WHEN 'silver_campaign_brief_group'      THEN 'gold_campaign_brief / gold_campaign_brief_group'
         WHEN 'silver_campaign_brief_question'   THEN 'gold_campaign_requested_question'
         WHEN 'silver_campaign_brief_definition' THEN 'gold_campaign_brief_definition'
         WHEN 'silver_campaign_brief_note'       THEN 'gold_campaign_brief_note' END AS gold_view
FROM {FQ}.silver_brief_lineage x LEFT JOIN {BRIEF_LINK} l USING (brief_id)"""

for name, sql in VIEWS.items():
    spark.sql(f"CREATE OR REPLACE VIEW {FQ}.{name} AS {sql}")
    print("view", name)
spark.sql(f"DROP VIEW IF EXISTS {FQ}.gold_basket_per_visit")   # replaced by gold_basket_summary

# COMMAND ----------
# MAGIC %md ### Coverage gate: every source cell -> silver -> gold, and every silver row is visible in gold

# COMMAND ----------
cov = spark.sql(f"""
SELECT 'source cells without lineage'          AS check, sum(unmapped_cell_count) AS failures FROM {FQ}.silver_parse_log
  WHERE (campaign_id, parsed_at) IN (SELECT campaign_id, max(parsed_at) FROM {FQ}.silver_parse_log GROUP BY 1)
UNION ALL SELECT 'bronze cells missing from lineage', count(*) FROM {FQ}.bronze_campaign_cell b
  JOIN (SELECT DISTINCT source_file_id FROM {FQ}.silver_campaign) s USING (source_file_id)
  LEFT ANTI JOIN {FQ}.silver_cell_lineage l ON b.source_file_id = l.source_file_id AND b.sheet_name = l.sheet_name AND b.cell_ref = l.cell_ref
  WHERE b.value IS NOT NULL
UNION ALL SELECT 'lineage rows without a gold view', count(*) FROM {FQ}.gold_cell_lineage WHERE gold_view IS NULL
UNION ALL SELECT 'silver metrics missing in gold', count(*) FROM {FQ}.silver_campaign_group_metric s
  LEFT ANTI JOIN {FQ}.gold_group_period_metric g USING (campaign_id, cohort, comparison, group_label, period, metric_name)
UNION ALL SELECT 'excel delta mismatches', count(*) FROM {FQ}.dq_excel_delta_reconciliation WHERE status <> 'MATCH'
UNION ALL SELECT 'conflicting repeated values', count(*) FROM {FQ}.gold_group_period_metric WHERE has_conflicting_values
UNION ALL SELECT 'row count silver<>gold: ' || t, abs(s - g) FROM (
  SELECT 'analysis_group' t, (SELECT count(*) FROM {FQ}.silver_campaign_analysis_group) s, (SELECT count(*) FROM {FQ}.gold_analysis_group) g UNION ALL
  SELECT 'lift_ftb',        (SELECT count(*) FROM {FQ}.silver_campaign_lift_ftb),        (SELECT count(*) FROM {FQ}.gold_first_time_buyers) UNION ALL
  SELECT 'kpi',             (SELECT count(*) FROM {FQ}.silver_campaign_kpi),             (SELECT count(*) FROM {FQ}.gold_campaign_kpi) UNION ALL
  SELECT 'top_product',     (SELECT count(*) FROM {FQ}.silver_campaign_top_product),     (SELECT count(*) FROM {FQ}.gold_top_product) UNION ALL
  SELECT 'basket_summary',  (SELECT count(*) FROM {FQ}.silver_campaign_basket_summary),  (SELECT count(*) FROM {FQ}.gold_basket_summary) UNION ALL
  SELECT 'question_result', (SELECT count(*) FROM {FQ}.silver_campaign_question_result), (SELECT count(*) FROM {FQ}.gold_question_answer) UNION ALL
  SELECT 'insight',         (SELECT count(*) FROM {FQ}.silver_campaign_insight),         (SELECT count(*) FROM {FQ}.gold_campaign_insight) UNION ALL
  SELECT 'campaign',        (SELECT count(*) FROM {FQ}.silver_campaign),                 (SELECT count(*) FROM {FQ}.gold_campaign) UNION ALL
  SELECT 'brief',           (SELECT count(*) FROM {FQ}.silver_campaign_brief),           (SELECT count(*) FROM {FQ}.gold_campaign_brief) UNION ALL
  SELECT 'brief_question',  (SELECT count(*) FROM {FQ}.silver_campaign_brief_question),  (SELECT count(*) FROM {FQ}.gold_campaign_requested_question) UNION ALL
  SELECT 'brief_definition',(SELECT count(*) FROM {FQ}.silver_campaign_brief_definition),(SELECT count(*) FROM {FQ}.gold_campaign_brief_definition) UNION ALL
  SELECT 'brief_note',      (SELECT count(*) FROM {FQ}.silver_campaign_brief_note),      (SELECT count(*) FROM {FQ}.gold_campaign_brief_note))
UNION ALL SELECT 'brief elements without lineage', coalesce(sum(unmapped_element_count), 0) FROM {FQ}.silver_brief_parse_log
  WHERE (brief_id, parsed_at) IN (SELECT brief_id, max(parsed_at) FROM {FQ}.silver_brief_parse_log GROUP BY 1)
UNION ALL SELECT 'bronze brief elements missing from lineage', count(*) FROM {FQ}.bronze_campaign_brief_element b
  JOIN (SELECT DISTINCT source_file_id FROM {FQ}.silver_campaign_brief) s USING (source_file_id)
  LEFT ANTI JOIN {FQ}.silver_brief_lineage l ON b.source_file_id = l.source_file_id AND b.element_ref = l.element_ref
""")
display(cov)
failed = [r.asDict() for r in cov.collect() if (r.failures or 0) > 0]

# Informational (does not fail the run): briefs without a workbook yet, and issues to raise with the business
display(spark.sql(f"SELECT match_status, count(*) AS briefs FROM {FQ}.gold_campaign_brief GROUP BY 1"))
display(spark.sql(f"SELECT answer_status, count(*) AS questions FROM {FQ}.gold_campaign_requested_question GROUP BY 1"))
display(spark.sql(f"SELECT * FROM {FQ}.gold_campaign_brief_issue ORDER BY campaign_id, issue_source, issue_type"))
display(spark.sql(f"SELECT * FROM {FQ}.gold_campaign_scorecard"))
if failed:
    raise RuntimeError(f"Coverage / data quality checks failed: {failed}")
