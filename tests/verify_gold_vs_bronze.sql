-- Value-level check: every gold number / product name traced back to its Excel cell in bronze. Replace ${schema}.
WITH b AS (SELECT source_file_id, sheet_name, cell_ref, value FROM ${schema}.bronze_campaign_cell),
gm AS (SELECT campaign_id, metric_value, explode(source_cells) AS ref FROM ${schema}.gold_group_period_metric),
metric AS (
  SELECT gm.campaign_id, 'CB: metric blocks (vs source cells)' section, count(*) checked,
         sum(CASE WHEN abs(gm.metric_value - CAST(b.value AS DOUBLE)) < 1e-9 THEN 1 ELSE 0 END) matched
  FROM gm JOIN ${schema}.gold_campaign gc USING (campaign_id)
  JOIN b ON b.source_file_id = gc.source_file_id AND b.sheet_name = 'Customer Behavior' AND b.cell_ref = gm.ref
  GROUP BY 1),
lin AS (SELECT * FROM ${schema}.silver_cell_lineage WHERE role = 'value'),
prod AS (
  SELECT l.campaign_id, 'RB/BA: top-30 lists (' || l.sheet_name || ')' section, count(*) checked,
    sum(CASE WHEN CASE l.silver_field
        WHEN 'sales' THEN abs(p.sales - CAST(l.source_value AS DOUBLE)) < 1e-9
        WHEN 'units_sold' THEN abs(p.units_sold - CAST(l.source_value AS DOUBLE)) < 1e-9
        WHEN 'transaction_count' THEN p.transaction_count = CAST(l.source_value AS DOUBLE)
        WHEN 'member_count' THEN p.member_count = CAST(l.source_value AS DOUBLE)
        WHEN 'product_name' THEN p.product_name = l.source_value
        WHEN 'product_department' THEN p.product_department = l.source_value
        WHEN 'product_category' THEN p.product_category = l.source_value
        WHEN 'product_reporting_group' THEN p.product_reporting_group = l.source_value END THEN 1 ELSE 0 END) matched
  FROM lin l JOIN ${schema}.gold_top_product p
    ON p.campaign_id = l.campaign_id AND p.list_type = replace(split(l.record_key, '[|]')[0], 'products_', '')
   AND p.rank = CAST(split(l.record_key, '[|]')[2] AS INT)
  WHERE l.silver_table = 'silver_campaign_top_product' GROUP BY 1, 2),
bask AS (
  SELECT l.campaign_id, 'RB/BA: basket spend with/without fuel' section, count(*) checked,
    sum(CASE WHEN abs(CASE l.silver_field WHEN 'member_count' THEN s.member_count WHEN 'total_sales' THEN s.total_sales
        WHEN 'total_units' THEN s.total_units WHEN 'fuel_units' THEN s.fuel_units WHEN 'merch_sales' THEN s.merch_sales
        WHEN 'merch_units' THEN s.merch_units WHEN 'total_transactions' THEN s.total_transactions
        WHEN 'total_visits' THEN s.total_visits END - CAST(l.source_value AS DOUBLE)) < 1e-9 THEN 1 ELSE 0 END) matched
  FROM lin l JOIN ${schema}.gold_basket_summary s
    ON s.campaign_id = l.campaign_id AND s.basket_context = replace(split(l.record_key, '[|]')[0], 'basket_spend_', '')
   AND s.includes_fuel = (lower(split(l.record_key, '[|]')[1]) LIKE 'with %')
  WHERE l.silver_table = 'silver_campaign_basket_summary' GROUP BY 1, 2),
kpi AS (
  SELECT l.campaign_id, 'RB/BA: single-value KPIs' section, count(*) checked,
    sum(CASE WHEN abs(k.kpi_value - CAST(l.source_value AS DOUBLE)) < 1e-9 THEN 1 ELSE 0 END) matched
  FROM lin l JOIN ${schema}.gold_campaign_kpi k ON k.campaign_id = l.campaign_id AND k.kpi_name = l.silver_field
  WHERE l.silver_table = 'silver_campaign_kpi' GROUP BY 1, 2),
ftb AS (
  SELECT l.campaign_id, 'CB: LIFT & first-time buyers' section, count(*) checked,
    sum(CASE WHEN abs(CASE l.silver_field WHEN 'total_members' THEN f.total_members WHEN 'eligible_buyers_pre' THEN f.eligible_buyers_pre
        WHEN 'eligible_buyers_during' THEN f.eligible_buyers_during WHEN 'first_time_buyers' THEN f.first_time_buyers
        WHEN 'pct_first_time' THEN f.pct_first_time END - CAST(l.source_value AS DOUBLE)) < 1e-9 THEN 1 ELSE 0 END) matched
  FROM lin l JOIN ${schema}.gold_first_time_buyers f ON f.campaign_id = l.campaign_id AND f.group_label = l.record_key
  WHERE l.silver_table = 'silver_campaign_lift_ftb' GROUP BY 1, 2),
ag AS (
  SELECT l.campaign_id, 'CB: analysis group counts' section, count(*) checked,
    sum(CASE WHEN a.member_count = CAST(l.source_value AS DOUBLE) THEN 1 ELSE 0 END) matched
  FROM lin l JOIN ${schema}.gold_analysis_group a ON a.campaign_id = l.campaign_id
   AND l.record_key = a.group_ordinal || '. ' || a.group_label
  WHERE l.silver_table = 'silver_campaign_analysis_group' AND l.silver_field = 'member_count' GROUP BY 1, 2)
SELECT section, campaign_id, checked, matched, checked - matched AS mismatched FROM (
  SELECT * FROM metric UNION ALL SELECT * FROM prod UNION ALL SELECT * FROM bask UNION ALL SELECT * FROM kpi
  UNION ALL SELECT * FROM ftb UNION ALL SELECT * FROM ag) ORDER BY 1, 2
