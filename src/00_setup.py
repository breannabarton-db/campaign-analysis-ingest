# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Setup — run this once
# MAGIC Creates everything the campaign analysis ingest needs, in **your** workspace:
# MAGIC 1. Schema `<catalog>.<schema>` and volume `<volume>` with a landing folder for the files.
# MAGIC 2. A Lakeflow job (*Campaign analysis ingest*) that runs notebooks 01 → 02 → 03 from **this Git folder**,
# MAGIC    on serverless compute. Pulling new commits into the Git folder updates the job automatically.
# MAGIC
# MAGIC Re-running this notebook is safe: it updates the existing job instead of creating a duplicate.
# MAGIC
# MAGIC **Requires:** Unity Catalog, serverless compute for jobs, and `USE CATALOG`, `CREATE SCHEMA`
# MAGIC (or an existing schema with `CREATE TABLE` + `CREATE VOLUME`) on the target catalog.

# COMMAND ----------
dbutils.widgets.text("catalog", "", "1. Catalog (required)")
dbutils.widgets.text("schema", "campaign_analysis", "2. Schema")
dbutils.widgets.text("volume", "raw_files", "3. Volume")
dbutils.widgets.text("landing_subdir", "campaign_analysis", "4. Landing folder in volume")
dbutils.widgets.text("job_name", "Campaign analysis ingest", "5. Job name")
dbutils.widgets.text("notify_email", "", "6. Failure email (optional)")
dbutils.widgets.dropdown("file_arrival_trigger", "paused", ["paused", "active"], "7. Run when files arrive")
dbutils.widgets.dropdown("run_now", "false", ["false", "true"], "8. Run the job after setup")

catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
volume = dbutils.widgets.get("volume").strip()
subdir = dbutils.widgets.get("landing_subdir").strip().strip("/")
job_name = dbutils.widgets.get("job_name").strip()
notify = [e.strip() for e in dbutils.widgets.get("notify_email").split(",") if e.strip()]
trigger_active = dbutils.widgets.get("file_arrival_trigger") == "active"
run_now = dbutils.widgets.get("run_now") == "true"
if not catalog:
    raise ValueError("Set the 'catalog' widget at the top of the notebook, then run again.")

# COMMAND ----------
# MAGIC %md ## 1 · Schema, volume and landing folder

# COMMAND ----------
import os
spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}` "
          "COMMENT 'Campaign analysis workbooks (.xlsx) and analysis briefs (.docx) parsed into Delta'")
spark.sql(f"CREATE VOLUME IF NOT EXISTS `{catalog}`.`{schema}`.`{volume}` "
          "COMMENT 'Drop campaign analysis .xlsx workbooks and .docx briefs in the landing folder'")
landing = f"/Volumes/{catalog}/{schema}/{volume}/{subdir}"
os.makedirs(landing, exist_ok=True)
print("Landing folder:", landing)

# COMMAND ----------
# MAGIC %md ## 2 · Create or update the job

# COMMAND ----------
from databricks.sdk import WorkspaceClient
from databricks.sdk.service import jobs

w = WorkspaceClient()
ctx = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
this_nb = ctx.notebookPath().get()
nb_dir = this_nb.rsplit("/", 1)[0]          # the Git folder's src/ directory
for nb in ("01_bronze_ingest", "02_silver_parse", "03_gold_views"):
    w.workspace.get_status(f"{nb_dir}/{nb}")  # fails fast if the repo layout is different

def task(key, nb, depends=None, params=None):
    return jobs.Task(task_key=key,
                     notebook_task=jobs.NotebookTask(notebook_path=f"{nb_dir}/{nb}", base_parameters=params or {}),
                     depends_on=[jobs.TaskDependency(task_key=d) for d in (depends or [])])

settings = dict(
    name=job_name,
    max_concurrent_runs=1,
    parameters=[jobs.JobParameterDefinition(name="catalog", default=catalog),
                jobs.JobParameterDefinition(name="schema", default=schema)],
    tasks=[task("bronze_ingest", "01_bronze_ingest", params={"volume": volume, "landing_subdir": subdir}),
           task("silver_parse", "02_silver_parse", depends=["bronze_ingest"]),
           task("gold_views_and_dq", "03_gold_views", depends=["silver_parse"])],
    trigger=jobs.TriggerSettings(
        file_arrival=jobs.FileArrivalTriggerConfiguration(url=landing + "/"),
        pause_status=jobs.PauseStatus.UNPAUSED if trigger_active else jobs.PauseStatus.PAUSED),
    email_notifications=jobs.JobEmailNotifications(on_failure=notify) if notify else None,
    tags={"project": "campaign-analysis-ingest"},
)

existing = [j for j in w.jobs.list(name=job_name)]
if existing:
    job_id = existing[0].job_id
    w.jobs.reset(job_id=job_id, new_settings=jobs.JobSettings(**settings))
    print(f"Updated job {job_id}")
else:
    job_id = w.jobs.create(**settings).job_id
    print(f"Created job {job_id}")

host = w.config.host.rstrip("/")
if run_now:
    run = w.jobs.run_now(job_id=job_id)
    print("Started run:", f"{host}/jobs/{job_id}/runs/{run.run_id}")

# COMMAND ----------
# MAGIC %md ## 3 · Next steps

# COMMAND ----------
displayHTML(f"""
<h3>Setup complete</h3>
<ol>
  <li>Upload your <b>.xlsx</b> analysis workbooks and <b>.docx</b> analysis briefs to
      <a href="{host}/explore/data/volumes/{catalog}/{schema}/{volume}" target="_blank"><code>{landing}/</code></a>
      (Catalog Explorer &rarr; volume &rarr; <i>Upload to this volume</i>, then choose the <code>{subdir}</code> folder).</li>
  <li>Open the <a href="{host}/jobs/{job_id}" target="_blank">{job_name}</a> job and click <b>Run now</b>
      {"(or just upload: the file-arrival trigger is <b>active</b>)" if trigger_active else ""}.</li>
  <li>Check the results: <code>SELECT * FROM {catalog}.{schema}.gold_campaign_scorecard</code>
      and the <code>gold_views_and_dq</code> task output (coverage checks).</li>
</ol>
""")
