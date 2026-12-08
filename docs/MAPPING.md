# Workbook & brief → gold table map

This map applies to every campaign analysis workbook (test vs control, pre/during/post) and every test-and-learn analysis brief. The pipeline finds each section by its **label and header text, never by cell location**, so sections can sit on different rows or columns, appear in a different order, or have extra blank rows, and still land in the same gold views.

Gold layer: <catalog>.<schema> (default schema: campaign_analysis). Every gold view is keyed by **campaign_id**, which comes from the workbook file name.

## Sections in this document

| Section | Covers |
|---|---|
| (this page) | How the pipeline works, location rules, checks |
| Customer Behavior | Campaign header, groups, pre/during/post metric tables, LIFT & first-time buyers |
| Reward Behavior | Redemption KPIs, top products bought with the reward, reward basket spend |
| Basket Analysis | Qualifying-purchase KPIs, top qualifying and companion products, qualifying basket spend |
| Analysis Brief | Test-and-Learn brief (.docx): test details, audience, requested questions, formulas, issues |
| Gold Views | Every gold view: grain, source sections, key columns |

## How a workbook flows

| Layer | What happens |
|---|---|
| Landing | .xlsx workbooks and .docx briefs are dropped in the UC volume raw_files/campaign_analysis/ |
| Bronze | Every non-empty cell (value and formula) and every text box is stored as-is. Files are de-duplicated by content hash. |
| Silver | Sections are located by label or header and parsed into typed tables, with one lineage row per source cell |
| Gold | One view per section; Excel calculations are recomputed; one-row-per-campaign scorecard |

## File name

| Part of file name | Example | Gold column |
|---|---|---|
| Analysis date | 2026-11-11 | gold_campaign.analysis_date |
| Ticket (campaign key) | ABC-1234 | campaign_id (every gold view) |
| Title | Spring Snack Promo Analysis | gold_campaign.file_title |

Expected naming: **<YYYY-MM-DD>; <ticket>; <title>.xlsx**. If a campaign's workbook is re-sent, the newer file replaces the older one's rows.

## How sections are located

- **Label / value pairs** (e.g. Campaign Name, Reward ID): the label text is found anywhere on the sheet, and the value is the next non-empty cell to its right.
- **Tables with a title** (e.g. DURING Vs PRE): the title text is found, and the next non-empty row is the header row. Columns are identified by header text (Group, Period, metric names), not by position.
- **Question sections** (Reward Behavior, Basket Analysis): any cell containing a question ("?") starts a section. Each table under it is a header row plus its contiguous rows, read by header text.
- **Text boxes**: every text box on a sheet is read, and each bullet ("-- …") becomes one written finding.
- **Wording differences** are normalized. For example, "Eligible snack txns per member" and "Eligible beverage txns per member" both become eligible_transactions_per_member.

## Finding the exact cells for one file

The positions differ by file, so use the lineage view to see where each cell of a given workbook landed:

| Query | Returns |
|---|---|
| SELECT * FROM gold_cell_lineage WHERE campaign_id = '<ticket>' | Source sheet and cell, source value, silver table and field, gold view |

## Checks on every run

The job fails if any of these is non-zero:

- Source cells with no lineage (a cell that wasn't mapped)
- Lineage rows with no gold view
- Silver rows missing from gold
- Excel calculations (deltas, True Impact, LIFT %) that don't match the gold recalculation
- Conflicting values for the same metric (e.g. Pre rows repeated across tables that disagree)

## What needs attention

These changes are flagged rather than silently lost. The data still lands in bronze and in gold_question_answer, and the job warns or fails:

- A section title renamed beyond recognition (e.g. "DURING Vs PRE" becomes "Campaign vs Baseline")
- A table transposed (groups as columns instead of rows)
- A new question whose wording doesn't match a known question type


## Customer Behavior

### Sections → gold

| Section | How it's found | Gold view | Gold columns |
|---|---|---|---|
| Report title | First text cell at the top of the sheet | gold_campaign | report_title |
| Campaign name | First short label ending in "Name" (e.g. "Campaign Name", "Program Name") → value to the right | gold_campaign | campaign_name |
| Campaign start / end date | Labels "Campaign Start Date", "Campaign End Date" | gold_campaign | campaign_start_date, campaign_end_date |
| Campaign details | Label "Campaign Details" | gold_campaign | campaign_details |
| Reward | Label "Reward ID's Issued" (e.g. "1234 - FREE Coffee") | gold_campaign | reward_id, reward_name |
| Reward validity | Label "Reward Validity" (e.g. "30days", "7 days") | gold_campaign | reward_validity_days, reward_validity_raw |
| Control / test group definitions | Labels starting "Group - A", "Group - C" (member count read from "Mem count : n") | gold_campaign | control_group_label, control_group_description, control_members, test_group_label, test_group_description, test_members |
| Design note | Text containing "only test and control" / "groups exist" | gold_campaign | design_note |
| Pre / During / Post windows | Labels "Pre Period", "During Period…", "Post Period" ('From "…" to "…", n days') | gold_campaign | pre/during/post_period_start, _end, _days |
| Analysis Groups list | Title "Analysis Groups", member count under the "Mem counts" header, scope label (Overall / Selective) to the right | gold_analysis_group | group_ordinal, group_label, member_count, population_scope |
| Metric tables (any number) | Title "DURING Vs PRE" or "POST Vs PRE", cohort label to its right, header row with Group, Period and metric headers | gold_group_period_metric | cohort, comparison, group_label, group_role, period, metric_name, metric_label, metric_value, source_cells |
| "change in Behaviour (delta)" rows | Row label in the Group column of a metric table | gold_group_change | pre_value, compare_value, pct_change (recomputed), change_band |
| "True Impact of Campaign" row | Row label in the Group column of an overall-cohort table | gold_true_impact | test_pct_change, control_pct_change, true_impact (recomputed), impact_band |
| Colour-code legend | Text to the right of the metric columns (≥2%, ≤-2%, between) | gold_group_change, gold_true_impact | change_band / impact_band = positive, negative, flat |
| LIFT % & first-time buyers | Title containing "LIFT" and "FIRST TIME BUYERS", header row "Group A" / "Group C", rows read by label | gold_first_time_buyers | total_members, eligible_buyers_pre, eligible_buyers_during, first_time_buyers, pct_first_time, conversion_rate, conversion_lift_vs_control |
| "Grp A / Grp C LIFT %" (when present) | Header "Grp X LIFT %", value below it | gold_first_time_buyers | excel_conversion_rate (checked against conversion_rate) |
| Written findings | Text box(es) on the sheet | gold_campaign_insight | section = 'Customer Behavior', insight_seq, insight_text |

### How metric tables are keyed

| Key | Values | Comes from |
|---|---|---|
| cohort | overall, selective | Label next to the table title ("OVER ALL COHORT", "Selective members COHORT") |
| comparison | during_vs_pre, post_vs_pre | The Period values in the table (not the title, which is sometimes wrong) |
| group_label | e.g. Group A - Control, Group C - Test, Reward Issued Members | Group column |
| group_role | control, test, segment | Derived from group_label (Control/Holdout → control, Test → test, other → segment) |
| period | pre, during, post | Period column |

### Metric headers → metric_name

| Header text in workbook | metric_name |
|---|---|
| # Member count | member_count |
| # Total Transactions | total_transactions |
| # Avg transactions per member | avg_transactions_per_member |
| Eligible <category> txns per member | eligible_transactions_per_member |
| Total Sales in $ | total_sales |
| Sales per member | sales_per_member |
| Total fuel Trxns | total_fuel_transactions |
| Fuel trxn per mem | fuel_transactions_per_member |
| Total Gallons | total_gallons |
| Gallons per mem | gallons_per_member |
| Non fuel trxn per mem | non_fuel_transactions_per_member |
| Non fuel sales per mem | non_fuel_sales_per_member |
| Any new header | snake_case of the header (kept, not dropped) |

### LIFT row labels → gold columns

| Row label contains | Gold column |
|---|---|
| Total Member Count | total_members |
| eligible trxn in pre campaign period | eligible_buyers_pre |
| eligible trxn in campaign period | eligible_buyers_during |
| First time buyers | first_time_buyers |
| Percentage purchased first time | pct_first_time |


## Reward Behavior

Each question on the sheet (any cell containing "?") starts a section, and its type is set by keywords in the question text. Tables are read by their header text, so column order doesn't matter.

### Sections → gold

| Section (question) | Identified by keywords | Gold view | Gold columns |
|---|---|---|---|
| Sheet title (e.g. "Free coffee(<reward id>) REWARD BEHAVIOR") | First text above the first question | gold_question_answer | sheet_title |
| What was the reward redemption rate…? | "redemption rate" | gold_campaign_kpi (also gold_campaign_scorecard) | kpi_name = total_rewards_issued, total_rewards_redeemed, redemption_rate, redemption_rate_pct_display |
| What was the average number of days to redeem…? | "days to redeem" | gold_campaign_kpi (also scorecard) | kpi_name = avg_days_to_redeem |
| What was purchased with the redemption of reward? (Top 30) | "purchased with the redemption" | gold_top_product | list_type = in_redemption_basket |
| What was the average basket spend with the redemption…? (with / without fuel) | "basket spend with the redemption" | gold_basket_summary | basket_context = redemption, includes_fuel = true / false |
| Written findings | Text box(es) on the sheet | gold_campaign_insight | section = 'Reward Behavior' |
| Every question and raw answer row | All questions, including unrecognized ones | gold_question_answer | question_text, question_type, sub_label, answer (map of header → value) |

### Top-30 table headers → gold_top_product

| Header text | Gold column |
|---|---|
| Product Dept desc | product_department |
| Product Name | product_name |
| Product Category | product_category |
| Product reporting group | product_reporting_group |
| sales | sales |
| Units sold | units_sold |
| Trxn count | transaction_count |
| Member count | member_count |
| (row order) | rank |
| (derived) | avg_unit_price, share_of_list_sales |

### Basket spend headers → gold_basket_summary

| Header text | Gold column |
|---|---|
| "With Fuel" / "Without Fuel" sub-label | includes_fuel |
| member_count | member_count |
| Total_sales | total_sales |
| Total_units | total_units |
| Fuel_units | fuel_units |
| Merch_sales | merch_sales |
| Merch_units | merch_units |
| Total Num_of_Transactions | total_transactions |
| Total Num_of_Visits | total_visits |
| (derived) | sales_per_visit, merch_sales_per_visit, fuel_gallons_per_visit, merch_units_per_visit |


## Basket Analysis

This sheet uses the same question-section rules as Reward Behavior. The KPI name is set by the question, not the label under it: some workbooks reuse "Avg days to Redeem" for days-to-complete.

### Sections → gold

| Section (question) | Identified by keywords | Gold view | Gold columns |
|---|---|---|---|
| What was the average number of days to complete purchasing…? | "days to complete" | gold_campaign_kpi (also gold_campaign_scorecard) | kpi_name = avg_days_to_complete_qualifying |
| What <qualifying> items were purchased? (Top 30) | "items were purchased" | gold_top_product | list_type = qualifying_items (product_name level) |
| What did customers buy with the purchase of <qualifying items>? (Top 30) | "buy with the purchase" | gold_top_product | list_type = companion_to_qualifying |
| What was the average basket spend with the completion…? (with / without fuel) | "basket spend with the completion" | gold_basket_summary | basket_context = qualifying, includes_fuel = true / false |
| Written findings | Text box(es) on the sheet | gold_campaign_insight | section = 'Basket Analysis' |
| Every question and raw answer row | All questions, including unrecognized ones | gold_question_answer | question_text, question_type, sub_label, answer |

The Top-30 and basket spend table headers map to the same gold columns as on the Reward Behavior tab.

### gold_top_product list types

| list_type | Sheet | Meaning |
|---|---|---|
| in_redemption_basket | Reward Behavior | Products bought in the same visit as the reward redemption |
| qualifying_items | Basket Analysis | The qualifying products themselves (e.g. the snack or beverage items the campaign targeted) |
| companion_to_qualifying | Basket Analysis | Products bought alongside the qualifying purchase |

### gold_basket_summary contexts

| basket_context | Sheet | Meaning |
|---|---|---|
| redemption | Reward Behavior | Visits where the reward was redeemed |
| qualifying | Basket Analysis | Visits where the qualifying purchase was completed |


## Analysis Brief (.docx)

The brief is the analysis *request* (Personalization Test-and-Learn Analysis template); the workbook is the *answer*.
It is linked to its workbook by **reward_id**, because brief file names carry no ticket id. Sections are found by their
header rows ("Pre-Work", "Test Details", "Customer Behavior", …) and fields by label text.

### Sections → gold

| Section | How it's found | Gold view | Gold columns |
|---|---|---|---|
| Title | First paragraph | gold_campaign_brief | brief_title |
| Pre-Work · target audience | Text rows under "Pre-Work" (business units read from "BU's: FR, GL, …") | gold_campaign_brief | target_audience, business_units |
| Pre-Work · groups | Lines starting "Group A:", "Group B:", "Group C:"; the audience name is the next line | gold_campaign_brief_group (also pivoted into gold_campaign_brief) | group_code, group_role, group_description, audience_name |
| Test Details | Label / value rows ("Campaign name", "Start date", "Start date and time (EST)", "Business question", "Reward ID", …) | gold_campaign_brief | brief_campaign_name, start_date/time/timezone, end_date/time/timezone, business_question, campaign_details, reward_id, reward_validity_days |
| Qualifying product codes | Codes in parentheses in the business question, e.g. "(1234 + 5678)" | gold_campaign_brief | qualifying_product_codes |
| Any other label / value row | Two-cell rows with an unrecognised label | silver_campaign_brief_field (catch-all) | field_label, field_value |
| Requested analysis questions | Single-cell rows under Customer Behavior, Overall KPIs, Reward Behavior, Basket Analysis | gold_campaign_requested_question | section, question_text, question_type, answer_status, answered_in |
| Results Validation formulas | Rows with a cell starting "=" | gold_campaign_brief_definition | definition_label, formula_text, context_text |
| Free-text notes | Paragraphs after the title (e.g. "*Post campaign analysis can begin …") | gold_campaign_brief_note | note_text |
| Inconsistencies | Parser checks + brief-vs-workbook cross-checks | gold_campaign_brief_issue | issue_source, issue_type, issue_detail |

### answer_status (gold_campaign_requested_question)

| Value | Meaning |
|---|---|
| answered | The workbook contains the matching section (answered_in names the gold view) |
| not_in_workbook | Requested in the brief, but the workbook doesn't contain it (e.g. ROI, statistical significance, CLV/RFM) |
| no_matching_workbook | No workbook with the same reward_id has been loaded yet |
| unclassified | The question wording isn't recognised yet; it's still stored |

### Issue checks (gold_campaign_brief_issue)

| issue_type | Raised when |
|---|---|
| timezone_mismatch | Start and end times use different time zones |
| audience_label_swapped | The control group's audience name looks like a target audience (or vice versa) |
| note_date_before_campaign | A date in a note is earlier than the campaign start |
| formula_sign | "Conversion in % points" is defined as pre minus during |
| start_date_mismatch / end_date_mismatch / reward_validity_mismatch | The brief and workbook disagree |
| campaign_name_differs | The brief and workbook use different campaign names |
| requested_but_not_in_workbook | A requested question isn't answered by the workbook |

## Gold Views

| Gold view | Grain (one row per…) | Fed by workbook section | Key columns |
|---|---|---|---|
| gold_campaign | campaign | Customer Behavior header, group definitions, periods, file name | campaign_id |
| gold_analysis_group | campaign × analysis group | Customer Behavior › Analysis Groups | campaign_id, group_ordinal |
| gold_group_period_metric | campaign × cohort × comparison × group × period × metric | Customer Behavior › metric tables | campaign_id, cohort, comparison, group_label, period, metric_name |
| gold_group_change | campaign × cohort × comparison × group × metric | Recomputed from gold_group_period_metric (replaces the Excel delta rows) | campaign_id, cohort, comparison, group_label, metric_name |
| gold_true_impact | campaign × comparison × metric | Recomputed test change minus control change (replaces the Excel True Impact row) | campaign_id, comparison, metric_name |
| gold_first_time_buyers | campaign × group (A / C) | Customer Behavior › LIFT % & first-time buyers | campaign_id, group_label |
| gold_campaign_kpi | campaign × KPI | Reward Behavior and Basket Analysis single-value answers | campaign_id, kpi_name |
| gold_top_product | campaign × list × rank | Reward Behavior and Basket Analysis Top-30 lists | campaign_id, list_type, rank |
| gold_basket_summary | campaign × basket context × fuel flag | Reward Behavior and Basket Analysis basket spend tables | campaign_id, basket_context, includes_fuel |
| gold_campaign_insight | campaign × section × bullet | Text boxes on all three sheets | campaign_id, section, insight_seq |
| gold_question_answer | campaign × question × answer row | Every question table, raw (catch-all) | campaign_id, sheet_name, question_seq, table_seq, row_seq |
| gold_campaign_scorecard | campaign | Summary: dates, reward, group sizes, redemption, days, True Impact, conversion and first-time-buyer rates | campaign_id |
| dq_excel_delta_reconciliation | Excel-calculated cell | Excel delta, True Impact and LIFT % cells vs the gold recalculation | campaign_id, cell_ref |
| gold_campaign_brief | campaign (brief) | Analysis brief test details, audience, groups | campaign_id, brief_id |
| gold_campaign_brief_group | brief × group | Analysis brief Pre-Work groups | brief_id, group_code |
| gold_campaign_requested_question | brief × requested question | Analysis brief question rows, matched to the workbook | brief_id, section, question_seq |
| gold_campaign_brief_definition | brief × formula | Analysis brief Results Validation table | brief_id, definition_label |
| gold_campaign_brief_note | brief × note | Analysis brief free-text notes | brief_id |
| gold_campaign_brief_issue | issue | Brief checks and brief-vs-workbook cross-checks | campaign_id, brief_id, issue_type |
| gold_brief_lineage | brief element | Every paragraph / table cell → silver field → gold view | brief_id, element_ref |
| gold_cell_lineage | source cell | Every non-empty cell and text box → silver field → gold view | campaign_id, sheet_name, cell_ref |
| gold_lineage_map | silver table | Which gold view each silver table feeds | silver_table |


