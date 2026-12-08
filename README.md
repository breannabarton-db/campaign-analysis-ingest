# Campaign analysis ingest

Loads loyalty **campaign analysis Excel workbooks** (test vs control, pre/during/post) and **test-and-learn analysis briefs**
(Word) into Unity Catalog Delta tables, ready for dashboards and a Genie space.

- Every cell and text box is kept (bronze). The workbook and brief sections are parsed into typed tables (silver). One gold view is published per section, with the Excel calculations recomputed and checked (gold).
- Sections are found by their **labels and headers, not cell positions**, so workbooks whose blocks sit on different rows or columns load the same way.
- Every source cell is traced to the gold view it lands in. The job **fails** if anything is unmapped or if an Excel calculation doesn't match.
- Pure Python standard library: no extra packages. It runs on serverless compute.

## Setup (about 5 minutes)

**You need:** a Unity Catalog workspace with serverless compute for jobs, and permission to create a schema and volume in a catalog (`USE CATALOG` + `CREATE SCHEMA`).

1. **Add the repo as a Git folder.** Workspace → *Create* → *Git folder* → paste the repo URL.
2. **Run the setup notebook.** Open `src/00_setup` in the Git folder, set the **catalog** widget (the other widgets have defaults), attach it to serverless compute and click **Run all**. This creates:
   - the schema `<catalog>.campaign_analysis`
   - the volume `raw_files`, with the landing folder `/Volumes/<catalog>/campaign_analysis/raw_files/campaign_analysis/`
   - a job, **Campaign analysis ingest**, that runs the notebooks from your Git folder

   The notebook prints links to the volume and the job.
3. **Upload your files** to the landing folder (Catalog Explorer → volume → *Upload to this volume*). Both `.xlsx` workbooks and `.docx` briefs go in the same folder; subfolders are fine.
4. **Run the job** (*Run now*), or set the setup notebook's `file_arrival_trigger` widget to `active` so the job runs whenever files are uploaded.
5. **Check the results:**
   ```sql
   SELECT * FROM <catalog>.campaign_analysis.gold_campaign_scorecard;
   SELECT * FROM <catalog>.campaign_analysis.gold_campaign_brief_issue;   -- items to review
   ```
   The output of the job's last task (`gold_views_and_dq`) shows the coverage checks.

**To update:** pull the Git folder. The job runs the notebooks straight from the folder, so there's nothing to redeploy. When the parser changes, its template version changes too, and the next run re-parses existing files from bronze automatically.

**Alternative, using the Databricks CLI:** run `databricks bundle deploy -t dev --var catalog=<catalog>`, then `databricks bundle run campaign_analysis_ingest`. Use either this or the setup notebook, not both: they create separate jobs.

## File conventions

| File | Naming | Notes |
|---|---|---|
| Analysis workbook (.xlsx) | `<YYYY-MM-DD>; <ticket>; <title>.xlsx`, e.g. `2026-01-15; ABC-1234; Spring Snack Promo Analysis.xlsx` | The ticket becomes `campaign_id`. A file re-sent for the same ticket replaces the earlier rows. |
| Analysis brief (.docx) | Any name | Linked to its workbook by **Reward ID**. Including the ticket in the name is recommended. |

Files are de-duplicated by content: uploading the same file twice does nothing.

## What gets created

| Layer | Objects | Purpose |
|---|---|---|
| Bronze | `bronze_campaign_file`, `bronze_campaign_cell`, `bronze_campaign_textbox`, `bronze_campaign_brief_element` | Every file, cell (value + formula), text box and Word paragraph or table cell, exactly as received |
| Silver | `silver_campaign*`, `silver_campaign_brief*`, `silver_cell_lineage`, `silver_brief_lineage`, `silver_parse_log`, `silver_brief_parse_log` | Typed, normalized tables, plus lineage and parse warnings |
| Gold | `gold_campaign_scorecard` (one row per campaign), `gold_campaign`, `gold_group_period_metric`, `gold_group_change`, `gold_true_impact`, `gold_first_time_buyers`, `gold_campaign_kpi`, `gold_top_product`, `gold_basket_summary`, `gold_campaign_insight`, `gold_analysis_group`, `gold_question_answer`, `gold_campaign_brief`, `gold_campaign_brief_group`, `gold_campaign_requested_question`, `gold_campaign_brief_definition`, `gold_campaign_brief_note`, `gold_campaign_brief_issue` | One view per workbook or brief section |
| Checks | `dq_excel_delta_reconciliation`, `gold_cell_lineage`, `gold_brief_lineage`, `gold_lineage_map` | Excel vs recomputed values; where every source cell landed |

See **[docs/MAPPING.md](docs/MAPPING.md)** for where every section of the workbook and brief lands, column by column.

## The job

| Task | Notebook | What it does |
|---|---|---|
| `bronze_ingest` | `src/01_bronze_ingest` | Finds new `.xlsx` / `.docx` files in the landing folder (by content hash) and stores every cell, text box and paragraph as-is |
| `silver_parse` | `src/02_silver_parse` | Locates sections by label and header, writes typed silver tables and lineage, and logs warnings (e.g. a table title that doesn't match its data) |
| `gold_views_and_dq` | `src/03_gold_views` | Publishes the gold views, recomputes % changes and True Impact, and fails the run if any cell is unmapped, any Excel calculation mismatches, or any silver row is missing from gold |

## Troubleshooting

| Symptom | Where to look |
|---|---|
| A file didn't load | `bronze_campaign_file.status` / `error` |
| A section is missing or looks wrong | `silver_parse_log.warnings` (workbooks), `silver_brief_parse_log.warnings` (briefs) |
| The job failed in `gold_views_and_dq` | The task output lists which check failed. `gold_cell_lineage` shows where each cell went. |
| A brief isn't linked to a workbook | `gold_campaign_brief.match_status`: the Reward ID must match the workbook's "Reward ID's Issued" |
| A new workbook layout isn't recognised | Its data is still in bronze and in `gold_question_answer`. Update the parser, then re-run (the template version change triggers a re-parse). |

## Local tests (optional)

These need Python 3.10+ only. Run them against your own files; no sample data is included in the repo.

```bash
python3 tests/local_parse_test.py          path/to/*.xlsx   # parse and print each section
python3 tests/local_lineage.py             path/to/*.xlsx   # every non-empty cell must be mapped (unmapped = 0)
python3 tests/local_reconcile.py           path/to/*.xlsx   # Excel deltas / True Impact vs recomputed
python3 tests/local_layout_robustness.py   path/to/*.xlsx   # shifted / padded / reordered / relabelled layouts -> identical output
python3 tests/local_brief_test.py          path/to/*.docx   # parse briefs, list requested questions and issues
```
`tests/verify_gold_vs_bronze.sql` checks the gold values against the original Excel cells (replace `${schema}`).

---
Sample code provided as-is to help evaluate Databricks for this use case. It is not an officially supported Databricks product.
