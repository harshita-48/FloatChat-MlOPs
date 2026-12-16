# FloatChat

A working local chatbot for Argo ocean observations, with two deliberately separate data sources:

1. **Permanent ARGO collection:** administrators pre-ingest NetCDF files into a persistent SQLite database. Users ask questions and get plain-English answers, charts, maps, tables and the executed SQL.
2. **Temporary workspace:** choose an ocean area and dates, select a float, and let FloatChat download its Argo file. Click **Upload** to activate the prepared file. Measurements are held in a separate SQLite `:memory:` database for that session. Questions in this mode can access **only that file**. Neither discovery nor Upload invokes permanent ingestion.

Groq generates SQL using the schema and relevant example queries, then explains the actual query results. There is no scheduled data import or requirement to keep downloading the global archive.

## Run on this computer

Double-click **`Start FloatChat.cmd`**, then open **http://127.0.0.1:8000**. The Python environment and starter database have already been prepared in this workspace.

In the top navigation, open **Groq settings**, enter your key and save. It stays in server session memory, not browser storage or the database. The default model is `openai/gpt-oss-120b`; the model field is editable.

Without a key, the app explicitly displays **Example mode**. Its eight ordinary example questions run real SQL against the selected data. Four anomaly commands and the anomaly controls also work locally without a key. It does not pretend that these fixed examples are arbitrary AI conversation. Custom questions and follow-ups require a working Groq key.

Alternatively, copy `.env.example` to `.env`, set `GROQ_API_KEY`, and restart the server. `.env` is ignored by Git. Do not share it.

## Setup from a fresh checkout

Python 3.11+ is required; this project was tested with Python 3.11 on Windows. From this folder in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m app.cli seed
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Linux/macOS, use `python3 -m venv .venv` and `.venv/bin/python` in the corresponding commands. No JavaScript build step is needed. Chart and map assets are bundled locally; they do not require a live CDN. Groq, public float discovery and Argo downloads need internet access. Existing permanent queries in example mode can run offline.

The launcher installs dependencies only if its virtual environment does not exist, and automatically runs `seed` if `data\argo.sqlite3` is missing. To re-download the starter manifest files and rebuild the permanent database cleanly, run `.\.venv\Scripts\python.exe -m app.cli seed --refresh`. If you change dependencies, reinstall them explicitly. `requirements.txt` states compatible version ranges; `requirements-lock.txt` records the versions used for verification.

## Included real data

The initial collection contains **675,733 observation rows, 1,268 profiles and 9 floats**, spanning **10 December 2015–14 December 2026**. These are real downloaded GDAC observations across the Indian, Southern, Equatorial, and North Atlantic oceans, not generated demo measurements. This is a bounded historical collection, not the whole global array or a live feed. No oxygen values are present in these nine core files.

`data/seed-manifest.json` contains the nine public source URLs. `data/downloads/` is the administrator's download cache; `data/argo.sqlite3` is the permanent database. Both are ignored by Git. The seed command reuses cached downloads and skips already imported identical file contents; pass `--refresh` to re-download and cleanly rebuild the permanent database.

To load more data permanently, explicitly run:

```powershell
.\.venv\Scripts\python.exe -m app.cli ingest "C:\path\to\profile.nc"
.\.venv\Scripts\python.exe -m app.cli ingest "C:\path\to\folder-of-profiles"
.\.venv\Scripts\python.exe -m app.cli stats
```

Folder ingestion is recursive. Unsupported files are reported individually; a failed import is rolled back. File fingerprints make re-importing the same bytes idempotent. **Different files containing overlapping profiles are not deduplicated semantically**; choose non-overlapping files for a scientific collection. In particular, do not import a float's individual cycle files alongside its combined `*_prof.nc` file. Refresh the page after administrator ingestion.

## Try both modes

1. Select **Permanent collection** and click **Temperature, from surface to deep**. Inspect the chart, table, SQL and assumptions.
2. Select **Temporary workspace**. Click a location on the world map or enter latitude and longitude. Choose a radius and **From / To** dates, then **Find floats**. Dates use UTC; the initial range is the preceding year.
3. The results show each float's WMO ID, its last observation in the selected area/date range, and the matching date coverage. Search counts refer to profile files in the catalogue, while loaded-file counts refer to usable profiles within those files. Markers represent historical observations, not current/live float positions. Up to 50 nearest matching floats are displayed, with the total count disclosed.
4. Click a float. **Full float history** downloads automatically into memory and is parsed into an inactive temporary table. The card shows its actual usable date/location coverage and counts. This file can include other regions and dates; the search filters select floats, not the contents of full-history files.
5. Alternatively choose **Latest matching profile file** to prepare the smaller file for the latest matching observation. One Argo file may contain multiple sampling profiles; the card reports its actual usable profile count. This is not every observation in the selected region. The observation preview shows up to 100 matching locations.
6. When **File ready** appears, click **Upload**. This activates the prepared file for chat and anomaly detection. Until that click, an existing active temporary file remains active and unchanged. There is no file picker, drag-and-drop area, external redirect, or manual save/re-upload step.
7. Switch back to **Permanent collection**. Its data and conversation are separate. **Remove file** clears the temporary data and conversation without switching to permanent data silently. **About the data → End session** also clears prepared files and the session key.

A reproducible discovery example is latitude **3**, longitude **90**, radius **250 km**, **1–31 March 2024**. On 14 November 2026 this returned floats **2902395** and **2903132**. Public catalogue results can change as Argo updates records.

### Discovery implementation and limits

The backend queries the public [Ifremer Argo profile index](https://erddap.ifremer.fr/erddap/tabledap/ArgoFloats-index.html) by geographic bounds and dates, then applies a great-circle radius filter. It handles the date line and legacy 0–360° longitudes. Searches and results stay in session memory; no full global index or measurement archive is imported. The UI shows when the catalogue was checked, not a claimed upstream last-update time.

WMO and data-centre paths come from validated index entries. A session-bound opaque choice ID selects an official GDAC file; the browser cannot supply an arbitrary URL. Only fixed HTTPS hosts are contacted, with redirects disabled, bounded response bytes and timeouts. Overly broad searches (over 20,000 matching profiles or 6 MB per index response) fail explicitly and ask for narrower filters. Offline/unavailable upstream services show a retryable error; they never substitute permanent data.

Download and activation are separate operations: `POST /api/discovery/search`, `POST /api/discovery/prepare`, `POST /api/discovery/upload`. Preparing creates an inactive in-memory SQLite connection. Upload promotes that connection without re-downloading or copying it into the permanent database. New searches, replacement, clearing selection, expiry and session ending clear obsolete prepared data. The existing low-level `/api/upload` endpoint remains for compatibility/testing; the UI uses only the automated discovery flow.

Example questions available without a key:

- Summarize this dataset
- Where are the floats?
- Show temperature by pressure
- Show salinity by pressure
- Show monthly average temperature
- What's the temperature near the equator in March?
- Compare temperature and salinity
- Show the warmest measurements

## Anomaly detection

Open **Find anomalies** in the sidebar, choose temperature or salinity, a method and sensitivity, then run the check. Optional controls select a float and pressure range. The comparison chart distinguishes flagged candidates from a sample of assessed readings. The result includes an assessment count, unassessed count, explanation, flagged-location map when positions are available, a candidate table, SQL selection and its bound parameters, and CSV export.

These exact chat commands also work without Groq:

- `Find temperature anomalies`
- `Find salinity anomalies`
- `Find temperature spikes`
- `Find salinity spikes`

With Groq, differently worded requests and follow-ups can select the same local detector and supported controls. The model routes the request; the application computes the scores and the factual explanation. A request requiring unsupported anomaly filters (such as a geographic or date restriction) should receive a clarification. These filters are deliberately not implied by the available float/pressure controls.

**Compare similar profiles** produces one mean per profile per 50 dbar pressure band. It compares only the same float, calendar month across all years, 5° latitude/longitude cell and parameter processing mode. A group must have at least eight distinct profiles. The expected value is the group median, including the tested profile. Profiles with missing positions or timestamps cannot participate. This deliberately narrow comparison can leave many records unassessed, especially small uploads; use the spike method for a single profile.

**Find spikes within each profile** excludes the tested value and interpolates between three neighboring readings above and three below it in pressure. The median of the nine bracketing predictions provides a local expectation that follows linear pressure gradients and tolerates an isolated bad neighbor. The profile median residual adjusts that expectation. A flagged spike must also be higher than both immediate neighbors or lower than both, so a curved but monotonic thermocline is not flagged solely for its curvature. All six neighbors must be within 100 dbar of the test reading, and a profile needs at least eight eligible interior test points (at least 14 readings total). Edges, duplicate-pressure readings, large gaps and sparse profiles are not assessed. This is an exploratory heuristic, **not an implementation of the official Argo spike test**.

Both methods use the signed robust score:

```text
scale = max(1.4826 × median absolute deviation, scale floor)
score = (observed − expected) / scale
flag when abs(score) > selected threshold
```

For profile comparisons, the median absolute deviation (MAD) describes the comparison group. For spikes, it describes the residuals within that profile and processing mode. The default threshold is 3.5; higher sensitivity uses 2.5 and lower sensitivity uses 5. The scale floors are 0.05 °C and 0.01 PSU, chosen as **application heuristics**, not calibrated sensor uncertainty or official Argo thresholds. Floors prevent zero-MAD groups and tiny numerical differences from producing infinite scores.

The robust scoring idea follows [NIST's outlier-screening guidance](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35h.htm). These scores are **not probabilities or formal significance tests**. Natural variability, thermoclines, fronts, float drift and groups containing multiple unusual profiles can cause false positives or missed anomalies. [Argo's quality-control guidance](https://euroargodev.github.io/argoonlineschool/Lessons/L02_TheArgoData/Chapter23_QualityControl.html) explains why expert review is needed to distinguish natural variability from sensor issues.

Anomaly checks use only the selected source for both observations and baselines, and never modify data or QC flags. Existing QC-rejected values remain excluded. They do not send measurement data to Groq. The direct controls and four exact commands make no AI request; custom wording may be sent to Groq for routing.

Limits: up to 1,000,000 selected analysis records and a 20-second scan budget. All selected eligible records are assessed before limiting output. A scan that exceeds the input budget fails explicitly rather than fitting a baseline on a silently truncated sample. The table/CSV show the 200 highest-scoring candidates, with the total count displayed separately. The chart adds up to 300 evenly sampled unflagged records for context. A zero-flag result is distinguished from insufficient data. Profile comparison counts refer to **profile-pressure bins**, while spike counts refer to **individual measurements**.

API: `POST /api/anomalies`, with the same `X-Session-ID` header as chat:

```json
{
  "source": "permanent",
  "options": {
    "variable": "temperature_c",
    "method": "spikes",
    "threshold": 3.5,
    "float_id": null,
    "min_pressure": 0,
    "max_pressure": 2000
  }
}
```

For an upload, use `source: "upload"` and its current `upload_id`. Stale IDs and other sessions' upload IDs are rejected. Results live only in the response and current conversation; no anomaly table or permanent upload storage is created.

## How NL → SQL → answer works

```text
Question + selected source
          │
          ▼
Canonical schema + coverage + relevant examples + same-source history
          │
          ▼
Groq returns a structured SQL plan and assumptions
          │
          ▼
SQL syntax validation + table restrictions + SQLite authorizer
          │
          ├── permanent: read-only connection to data/argo.sqlite3
          └── upload: this session's independent :memory: connection
          │
          ▼
Bounded SQL execution → actual rows → Groq explanation
          │
          ▼
Answer + source + visualization + table + SQL + CSV export
```

One correction attempt is allowed after invalid SQL. An unavailable variable or ambiguous request can produce a clarification instead. If explanation generation fails after a successful query, the application shows a factual summary of its rows and a visible note. Groq failures during SQL planning are explicit errors, not silent substitutions with example queries.

Examples are retrieved by lexical overlap from a small curated set. This is lightweight schema-and-example retrieval, not a trained NL2SQL model or a vector database. A fixed, small schema does not need a separate vector store.

## Scientific interpretation

- Supported structure: standard Argo profile files with `N_PROF` and `N_LEVELS`, `PRES`, `LATITUDE`, `LONGITUDE`, `JULD` and temperature, salinity or oxygen. Arbitrary gridded NetCDF, metadata and trajectory files are rejected with an explanation.
- Raw values are selected for parameter mode `R`; **only adjusted values** for `A` and `D`. No fallback to raw values when an adjusted value is missing. `PARAMETER_DATA_MODE` overrides profile `DATA_MODE` where provided.
- Canonical values require QC flag **1 or 2**. Rejected, missing or unflagged measurements become SQL `NULL`, not zero. The same policy is applied to positions and times. Flags and parameter modes remain available in the table.
- Raw oxygen is excluded. Adjusted oxygen is supported in micromoles/kg. Unknown or incompatible units are excluded with a warning rather than silently relabelled.
- Pressure is in **dbar**, not depth in metres. Temperature is °C and salinity is practical salinity, conventionally labelled PSU.
- Profile charts use 50 dbar bins. Simple means are observation-weighted, across the pressures and regions selected by the SQL; these are not automatically unbiased climatological estimates.
- Strict scientific analyses may require QC=1 only, delayed-mode-only data, adjustment uncertainties and other domain-specific screening. This application does not yet expose the `*_ADJUSTED_ERROR` variables.
- SQL validation protects execution boundaries; it cannot prove that every model-generated query interprets the user's intent correctly. Inspect the visible SQL, units and assumptions for consequential analyses.

## Temporary data and limits

- Public downloads stream into bounded memory buffers. The legacy upload API also uses a raw byte stream, not multipart buffering to disk.
- NetCDF is opened using `netCDF4.Dataset(memory=...)`; the original uploaded bytes are released after parsing. Records live in a separate `:memory:` SQLite connection with `temp_store=MEMORY`.
- Removal, replacement, explicit session ending, server shutdown and inactivity expiry close that connection. The default inactivity window is 30 minutes; cleanup runs every 15 seconds. Closing a browser tab alone is not a guaranteed immediate deletion signal; inactivity expiry remains the fallback.
- The application does not persist upload bytes, rows, keys or chat history. Operating-system swap, crash dumps and a reverse proxy's request buffering are outside this application-level guarantee. The provided local server has no upload-spooling proxy.
- Defaults: 50 MB/file, 500,000 expanded profile-level cells/file, 8 sessions, 1,000,000 active plus prepared temporary rows across sessions, one simultaneous upload, 500 returned query rows, and a 5-second SQLite execution budget. Settings are in `.env.example`.
- Recent conversation context is stored separately for each source. Replacing/removing a file clears its context. The browser keeps its displayed conversation only in page memory; a reload starts a fresh visible conversation.
- Groq receives the question, schema, coverage, relevant examples and recent same-source question/SQL pairs. The explanation request sends up to 30 result rows. **The original NetCDF file is not sent to Groq**, but query-derived data is. This is disclosed in Settings.
- This is a **single-process, local-first application**. Run one Uvicorn worker. Multiple workers would not share session memory. Do not expose the local prototype to the public internet as-is; deployment would need authentication, HTTPS, process isolation for file parsing and shared session routing.

## Tests and project map

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --check web/app.js
```

`tests/` covers actual NetCDF3/NetCDF4 parsing, quality control, adjusted values, parameter modes, SQL restrictions, result caps, query timeouts, temporary source isolation, unchanged permanent-database bytes, session expiry, replacement, and simulated Groq API planning/repair/summarization. Live Groq access requires your own key; no key is bundled.

| File | Responsibility |
| --- | --- |
| `app/main.py` | HTTP API, source routing and application lifecycle |
| `app/discovery.py` | Public geographic/date catalogue search and bounded official-file download |
| `app/netcdf.py` | In-memory NetCDF parsing and Argo normalization |
| `app/schema.py` | Shared table definition and data dictionary |
| `app/database.py` | Permanent ingestion, read-only connections and query controls |
| `app/sessions.py` | Temporary databases, session keys and cleanup |
| `app/llm.py` | Groq planning, repair and result-grounded explanations |
| `app/examples.py` | Curated NL2SQL examples and retrieval |
| `app/anomalies.py` | Source-local peer and spike screening with robust scores |
| `app/cli.py` | Explicit administrator ingestion and starter download |
| `web/` | Responsive chat interface, maps, charts and CSV export |

Interactive API documentation is available at `/docs`; Swagger's assets require internet access. The app itself uses local frontend assets.

## References and credits

The implementation is original. It uses established patterns from [Vanna's text-to-SQL project](https://github.com/vanna-ai/vanna) (schema and example context) and [LangChain's SQL-agent example](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/sql-agent.mdx) (inspect schema, validate, execute and repair). Neither library is required at runtime.

- [Argo: how to use profile files](https://argo.ucsd.edu/data/how-to-use-argo-files/) — variable selection and QC semantics.
- [Argo data access](https://www.argodatamgt.org/DataAccess.html) and [Ifremer GDAC](https://data-argo.ifremer.fr/) — public source files.
- [netCDF4 Python documentation](https://unidata.github.io/netcdf4-python/) — reading NetCDF from memory.
- [Groq compatibility documentation](https://console.groq.com/docs/openai) and [supported models](https://console.groq.com/docs/models).
- [Apache ECharts](https://echarts.apache.org/) — charts, Apache 2.0; license in `web/vendor/ECHARTS-LICENSE.txt`.
- [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) — public-domain map geometry; bundled from its [official repository](https://github.com/nvkelso/natural-earth-vector).

These data were collected and made freely available by the International Argo Program and the national programs that contribute to it. Dataset citation: [Argo (2000), Argo float data and metadata from Global Data Assembly Centre (Argo GDAC), SEANOE, DOI 10.17882/42182](https://doi.org/10.17882/42182).

## Ocean Intelligence Lab (enhanced build)

The website now includes an **Ocean Intelligence Lab** with five additional research workflows, all operating on the currently selected workspace (Permanent collection or Temporary upload):

1. **Latest Observation Intelligence** — retrieves the newest available quality-controlled observation with its float ID, profile, UTC timestamp, coordinates, pressure, temperature and salinity. It deliberately labels this as the latest record in the selected dataset, not a live sensor reading.
2. **Ocean Anomaly Early-Warning Assistant** — runs the existing local anomaly-screening engine for temperature or salinity and displays assessed/flagged counts. Flags are candidates for scientific review, not confirmed events.
3. **Multi-Float Comparison** — compares 2–8 float IDs using profile counts, mean/min/max temperature, mean salinity and each float's latest record.
4. **Ocean Depth Explorer** — plots temperature or salinity against pressure in 50 dbar bins, optionally filtered to one float. The vertical axis is explicitly labelled pressure (dbar), not metres.
5. **AI Scientific Report Generator** — creates a structured report with dataset coverage, sample counts, summary statistics, latest observation and scientific limitations; users can download it as a text file.

### New API routes

- `POST /api/intelligence/latest`
- `POST /api/intelligence/compare`
- `POST /api/intelligence/depth`
- `POST /api/intelligence/report`

These routes use the existing session header and selected workspace isolation. The anomaly feature reuses `POST /api/anomalies`.

### Scientific interpretation

“Latest” means the most recent observation available in the selected local dataset. The bundled database snapshot currently ends on **2026-12-14**; it cannot truthfully report a measurement from after that snapshot unless newer Argo data has been discovered/imported or refreshed. Averages are observation-weighted summaries. Argo pressure is measured in dbar and is not interchangeable with metres of depth.

## Global latest available observations

The home page includes a **Latest available Argo observation** panel. It queries the public Ifremer Argo profile index across the globe, checks recent profiles newest-first, and retrieves an individual NetCDF profile. The table contains paired `PRES` (dbar) and `TEMP` (°C) values at each level, along with their QC flags, float ID, cycle, UTC observation time and position. It does not calculate a mean and does not label an older profile as a live reading.

The public Argo GDAC catalogue is updated as new profiles arrive. Float transmissions are near-real-time rather than continuous; the displayed observation timestamp is the float profile time. If no usable recent profile can be retrieved, the panel reports that refresh failed instead of fabricating values.

## MLOps Architecture & Local Runbook

FloatChat-MlOPs implements a **local-first MLOps lifecycle** (no cloud deployment) classified as **External API-only / Hybrid MLOps** (Groq API `openai/gpt-oss-120b` for NL2SQL and explanation, paired with a real Argo NetCDF preprocessing pipeline and deterministic MAD anomaly screening):

- **Containerization (`Dockerfile`, `docker-compose.yml`):**
  Run both the FastAPI app (`http://127.0.0.1:8000`) and the local MLflow UI (`http://127.0.0.1:5001`) cleanly in Docker:
  ```powershell
  docker compose up --build
  ```
- **API Resilience & Model Versioning (`app/llm.py`):**
  `GroqClient.complete()` uses exponential backoff with jitter on transient `429` / `5xx` / timeout failures, records the exact returned `model` version and token `usage`, and falls back to `fallback_summary` if summarization fails after a successful SQL query.
- **Structured Telemetry & Monitoring (`app/telemetry.py`, `GET /api/metrics`):**
  Every `/api/chat` and `/api/anomalies` execution logs latency, status, SQL repair count, retry count, model version, and token counts to `logs/inference.jsonl` (without logging API keys). `GET /api/metrics` exposes aggregated success rates, p95 latency, retries, fallbacks, and dataset coverage.
- **Local MLflow Tracking (`app/mlflow_tracking.py`, `scripts/run_mlflow_experiments.py`):**
  Logs anomaly screening parameter sweeps (`floatchat-anomaly-screening`) and golden NL2SQL evaluations (`floatchat-nl2sql-eval`) to local file storage (`mlruns/`):
  ```powershell
  .\.venv\Scripts\python.exe -m scripts.run_mlflow_experiments
  .\.venv\Scripts\mlflow.exe ui --host 127.0.0.1 --port 5001 --backend-store-uri file:///D:/Documents/FloatChat%20MLOP/mlruns
  ```
- **Automated CI Gate (`.github/workflows/ci.yml`):**
  GitHub Actions runs `pytest -q`, `node --check web/app.js`, a secret-leak scan, and a Docker image build + `/api/health` smoke test on every push and pull request (CI only, no cloud deploy).

