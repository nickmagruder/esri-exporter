# CrashMap Data Pipeline — Architecture Guide

> **CrashMap Data Pipeline** is a refactored version of the ESRI Exporter tool, purpose-built
> to fetch crash data from the WSDOT collision REST API and convert it into SQL ready for
> insertion into CrashMap's PostgreSQL database.

---

## 1. Introduction

### Purpose

The Washington State Department of Transportation (WSDOT) exposes bicyclist and pedestrian
crash data through a public REST API (the ESRI map portal's data service). The response is a
double-encoded JSON string that is not directly usable.

This pipeline calls the WSDOT API from the backend, normalizes the JSON, maps fields to
CrashMap's database schema, and outputs a `.sql` file containing batched `INSERT` statements
ready to run against CrashMap's PostgreSQL database on Render.

### Design Philosophy

- **Stateless.** No database connection in the pipeline itself. The output is a portable `.sql`
  file that the operator runs manually via `psql` or a GUI tool. Credentials never touch the
  pipeline.
- **Server-side fetching and processing.** The backend calls the WSDOT API directly — no
  browser copy-paste required. Supports bulk multi-year imports.
- **Non-destructive.** Guarded upserts refresh matching modes and preserve Pedestrian
  records when a crash appears in both reports.
- **Minimal dependencies.** SQL generation uses only Python's standard library. Only `requests`
  is added for the WSDOT API calls.

### Source → Destination

```text
WSDOT REST API
(Api/CrashDataPortalService)
         │  HTTP GET (from Flask backend)
         ▼
┌─────────────────────────────┐
│   CrashMap Data Pipeline    │
│   (ESRI Exporter — refact.) │
│                             │
│   React Frontend (Vite)     │  ← date range + mode UI
│      + Flask Backend        │  ← fetches WSDOT, generates SQL
└──────────────┬──────────────┘
               │ .sql file download
               ▼
    Operator runs via psql
               │
               ▼
┌──────────────────────────────┐
│  CrashMap PostgreSQL + PostGIS│
│  crashdata table (Render)    │
└──────────────────────────────┘
               │
               ▼
    REFRESH MATERIALIZED VIEW
               │
               ▼
    CrashMap app (crashmap.io)
    reflects new records
```

---

## 2. Input Data Structure

### WSDOT REST API

The pipeline calls the WSDOT collision data REST API directly from the Flask backend.
There is no export button on the portal — the data is fetched programmatically.

**Endpoint** (current as of 2026-11-16):

```text
GET https://remoteapps.wsdot.wa.gov/highwaysafety/collision/data/portal/public/
    Api/CrashDataPortalService/GetPublicPortalData
```

> **Endpoint history.** Until late 2026 the endpoint was
> `.../public/CrashDataPortalService.svc/REST/GetPublicPortalData`. WSDOT retired that
> WCF path (it now returns HTTP 404) when the portal front end was updated (portal
> `index.html` last modified 2026-07-06). The query parameters are unchanged.
>
> **If the endpoint moves again:** the portal's own JavaScript is the source of truth.
> Open `.../public/Scripts/ContentCode/runReportButtonClicked.js` and look for
> `baseRestUrl`; the data call is `baseRestUrl + "GetPublicPortalData?" + ...`.
> Alternatively, run a report in the portal with the DevTools Network tab open.
> Update `_WSDOT_BASE_URL` in both `backend/app.py` and `backend/test_e2e.py`.

**Parameters:**

| Parameter | Values | Notes |
| --- | --- | --- |
| `rptCategory` | `Pedestrians and Pedacyclists` | Same for both modes |
| `rptName` | `Pedestrians by Injury Type` or `Bicyclists by Injury Type` | Driven by Mode selector |
| `reportStartDate` | `YYYYMMDD` | e.g. `20250101` |
| `reportEndDate` | `YYYYMMDD` | e.g. `20251231` |
| `locationType` | *(empty)* | Optional geographic filter |
| `locationName` | *(empty)* | Optional geographic filter |
| `jurisdiction` | *(empty)* | Optional geographic filter |

**Example — one year of statewide pedestrian data:**

```text
https://remoteapps.wsdot.wa.gov/highwaysafety/collision/data/portal/public/
Api/CrashDataPortalService/GetPublicPortalData
?rptCategory=Pedestrians%20and%20Pedacyclists
&rptName=Pedestrians%20by%20Injury%20Type
&locationType=&locationName=&jurisdiction=
&reportStartDate=20250101&reportEndDate=20251231
```

**Response size:** ~1.1 MB per year of statewide data per mode. The initial backfill
(2015–2025 full years + January 2026, both modes) required 24 API calls and generated
roughly 26 MB of JSON total.

**Workaround for development/testing:** If direct API calls are unavailable (network
restrictions, API changes), the original text-paste / file-upload workflow still works.
Paste or upload the raw response body copied from the browser DevTools Network tab.

### Response Format

The API returns a single-line JSON *string* whose contents are the JSON array of records.
`parse_malformed_json()` unwraps it, reading the same input as the older `fix_malformed_json()`.

- **Current endpoint** (`Api/CrashDataPortalService`, `application/json`): encoded once —
  `"[{\"ColliRptNum\":\"3926011\", ...}]"`.
- **Legacy endpoint and older saved samples** (e.g. `backend/seattle short.txt`): encoded
  twice, as below. Both functions handle both forms; the decoded records have the
  same 14 fields either way.

Verified 2026-11-16: January 2025 data from the new endpoint matched the February 2026
backfill for ~97% of rows byte-for-byte after SQL generation; the remainder were normal
WSDOT revisions (late-filed crashes added, a few records removed or reclassified).

**Legacy raw file content (abbreviated):**

```text
"\"[{\\\"ColliRptNum\\\":\\\"3838031\\\",\\\"Jurisdiction\\\":\\\"City Street\\\", ...}]\""
```

**After decoding** (what the array actually contains):

```json
[
  {
    "ColliRptNum": "3838031",
    "Jurisdiction": "City Street",
    "RegionName": "'",
    "CountyName": "King",
    "CityName": "Seattle",
    "FullDate": "2025-02-21T00:00:00",
    "FullTime": "11:06 AM",
    "MostSevereInjuryType": "Suspected Minor Injury",
    "AgeGroup": "",
    "InvolvedPersons": 4,
    "CrashStatePlaneX": 1192299.06,
    "CrashStatePlaneY": 837515.73,
    "Latitude": 47.615677169795,
    "Longitude": -122.316864546986
  }
]
```

### Known Data Quality Issues

| Field | Issue | Handling |
|-------|-------|----------|
| `RegionName` | Often contains `'` as a placeholder value | Normalize to `NULL` |
| `CityName` | Occasionally contains `'` as a placeholder value | Normalize to `NULL` |
| `AgeGroup` | Frequently empty string | Normalize empty string to `NULL` |
| `ColliRptNum` | May appear in both ped and bike exports | Guarded upsert makes Pedestrian authoritative regardless of import order |
| `CrashStatePlaneX/Y` | Present but not used by CrashMap | Dropped during field mapping |

---

## 3. Field Mapping: WSDOT → CrashMap

CrashMap's `crashdata` table uses PascalCase quoted column names (a PostgreSQL convention
inherited from the original Prisma schema introspection). All column names in INSERT
statements must be double-quoted.

### Complete Mapping

| WSDOT Field             | CrashMap Column            | Type            | Notes                                          |
|-------------------------|----------------------------|-----------------|------------------------------------------------|
| `ColliRptNum`           | `"ColliRptNum"`            | String (PK)     | Primary key; drives conflict resolution        |
| `Jurisdiction`          | `"Jurisdiction"`           | String          | Direct map                                     |
| *(not in WSDOT)*        | `"StateOrProvinceName"`    | String          | Hardcoded `'Washington'` — WSDOT is WA-only    |
| `RegionName`            | `"RegionName"`             | String          | `'` placeholder → `NULL`                       |
| `CountyName`            | `"CountyName"`             | String          | Direct map                                     |
| `CityName`              | `"CityName"`               | String          | `'` placeholder → `NULL`                       |
| `FullDate`              | `"FullDate"`               | String          | ISO 8601: `2025-02-21T00:00:00`               |
| `FullDate` (parsed)     | `"CrashDate"`              | Date            | Date portion only: `2025-02-21`               |
| `FullTime`              | `"FullTime"`               | String          | Direct map                                     |
| `MostSevereInjuryType`  | `"MostSevereInjuryType"`   | String          | Direct map                                     |
| `AgeGroup`              | `"AgeGroup"`               | String          | Empty string → `NULL`                          |
| `InvolvedPersons`       | `"InvolvedPersons"`        | SmallInt        | Integer                                        |
| ~~`CrashStatePlaneX`~~  | *(dropped)*                | —               | Not used; CrashMap uses Lat/Long + PostGIS     |
| ~~`CrashStatePlaneY`~~  | *(dropped)*                | —               | Not used; CrashMap uses Lat/Long + PostGIS     |
| `Latitude`              | `"Latitude"`               | Double Precision| Direct map                                     |
| `Longitude`             | `"Longitude"`              | Double Precision| Direct map                                     |
| *(UI-selected)*         | `"Mode"`                   | String          | Manually set per export — see §4               |
| *(generated)*           | `"geom"`                   | geometry        | Generated by DB from Lat/Lng — **not inserted**|

---

## 4. Mode Field

### Why Mode Is Manual

The WSDOT portal exports separate reports by victim type:

- **"Pedestrians by Injury Type"** — all records are pedestrian crashes
- **"Bicyclists by Injury Type"** — all records are bicyclist crashes

The WSDOT API response contains **no field indicating the mode**. The operator selects
the mode in the pipeline UI before fetching. The selected value is stamped onto every record
during SQL generation.

### Future Extensibility

CrashMap may expand to include motor vehicle crashes. The Mode selector is an open dropdown
(not hardcoded to two values) so that `"Motor Vehicle"` or other modes can be added to the
UI without a backend code change.

---

## 5. SQL Generation Strategy

### Statement Structure

```sql
INSERT INTO crashdata (
  "ColliRptNum", "Jurisdiction", "StateOrProvinceName", "RegionName",
  "CountyName", "CityName", "FullDate", "CrashDate", "FullTime",
  "MostSevereInjuryType", "AgeGroup", "InvolvedPersons",
  "Latitude", "Longitude", "Mode"
) VALUES
  (...),
  (...)
ON CONFLICT ("ColliRptNum") DO UPDATE SET
  "ColliRptNum" = EXCLUDED."ColliRptNum",
  "Jurisdiction" = EXCLUDED."Jurisdiction",
  "StateOrProvinceName" = EXCLUDED."StateOrProvinceName",
  "RegionName" = EXCLUDED."RegionName",
  "CountyName" = EXCLUDED."CountyName",
  "CityName" = EXCLUDED."CityName",
  "FullDate" = EXCLUDED."FullDate",
  "CrashDate" = EXCLUDED."CrashDate",
  "FullTime" = EXCLUDED."FullTime",
  "MostSevereInjuryType" = EXCLUDED."MostSevereInjuryType",
  "AgeGroup" = EXCLUDED."AgeGroup",
  "InvolvedPersons" = EXCLUDED."InvolvedPersons",
  "Latitude" = EXCLUDED."Latitude",
  "Longitude" = EXCLUDED."Longitude",
  "Mode" = EXCLUDED."Mode"
WHERE crashdata."Mode" = EXCLUDED."Mode"
  OR EXCLUDED."Mode" = 'Pedestrian';
```

> **Note:** `"geom"` is omitted — it is a generated column; PostgreSQL computes it
> automatically from `"Latitude"` and `"Longitude"`. Explicitly inserting a value raises
> `ERROR: cannot insert a non-DEFAULT value into column "geom"`.

### ON CONFLICT / Duplicate Handling

The same `ColliRptNum` can appear in both the pedestrian and bicyclist exports when a single
crash involves both a pedestrian and a bicyclist (e.g., a car hits a cyclist who was walking
their bike). Both reports contain identical data except that the operator would have selected
different modes.

**Rule: the pedestrian record is authoritative.**

- On conflict, update the row when the incoming mode matches the existing mode
- An incoming **Pedestrian** row always updates the conflicting row
- An incoming **Bicyclist** row never updates an existing **Pedestrian** row

This means:

- Cross-report duplicates resolve to the Pedestrian record regardless of import order
- Re-importing same-mode data refreshes the existing record with current WSDOT values
- An incoming Bicyclist record can refresh an existing Bicyclist record

Duplicate source rows are retained but split across INSERT statements when necessary.
PostgreSQL rejects a single `INSERT ... ON CONFLICT DO UPDATE` statement that would affect
the same target row more than once.

Verified 2026-02-24 with live data: the 2025 pedestrian and bicyclist `ColliRptNum` sets
were disjoint (no cross-report duplicates in that year). Cross-report handling is covered
by the unit test `test_generate_sql_cross_report_duplicate_guarded_upsert`.

### Batching

Large exports are split into batches of 500 rows per INSERT statement. This prevents hitting
PostgreSQL's parameter limit and keeps individual statements manageable in logs and query plans.
Batch size is configurable via the API.

### String Escaping

All string values use manual `''` escaping (doubling single quotes). No external database
driver is needed in the pipeline — the output is a plain text `.sql` file.

Examples:

- `O'Brien` → `'O''Brien'`
- `""` (empty) → `NULL`
- `'` (RegionName placeholder) → `NULL`

Numeric values must be real numbers within the column's range. A missing or `null` value becomes `NULL`; anything else rejects the request.

### CrashDate Derivation

`"CrashDate"` is a proper PostgreSQL `DATE` column used for range filtering in CrashMap.
It is derived from `FullDate` by extracting the date portion:

```text
"2025-02-21T00:00:00"  →  '2025-02-21'
```

### PostGIS Geometry Column

The `"geom"` column uses the PostGIS `geometry` type with SRID 4326 (WGS 84 / GPS coordinates).
It is a **generated column** — the CrashMap schema defines it as:

```sql
GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint("Longitude", "Latitude"), 4326)) STORED
```

PostgreSQL computes `"geom"` automatically whenever `"Latitude"` and `"Longitude"` are inserted
or updated. **Do not include `"geom"` in INSERT statements** — doing so raises
`ERROR: cannot insert a non-DEFAULT value into column "geom"`.

### Sample Output

```sql
-- CrashMap Data Import
-- Mode: Pedestrian
-- Generated: 2026-02-24
-- Records: 7

INSERT INTO crashdata (
  "ColliRptNum", "Jurisdiction", "StateOrProvinceName", "RegionName",
  "CountyName", "CityName", "FullDate", "CrashDate", "FullTime",
  "MostSevereInjuryType", "AgeGroup", "InvolvedPersons",
  "Latitude", "Longitude", "Mode"
) VALUES
  ('3838031', 'City Street', 'Washington', NULL, 'King', 'Seattle',
   '2025-02-21T00:00:00', '2025-02-21', '11:06 AM', 'Suspected Minor Injury',
   NULL, 4, 47.615677169795, -122.316864546986, 'Pedestrian'),
  ('3887523', 'City Street', 'Washington', NULL, 'King', 'Seattle',
   '2025-02-01T00:00:00', '2025-02-01', '1:20 AM', 'Died in Hospital',
   NULL, 2, 47.668680009423, -122.376289485757, 'Pedestrian')
ON CONFLICT ("ColliRptNum") DO UPDATE SET
  "ColliRptNum" = EXCLUDED."ColliRptNum",
  "Jurisdiction" = EXCLUDED."Jurisdiction",
  "StateOrProvinceName" = EXCLUDED."StateOrProvinceName",
  "RegionName" = EXCLUDED."RegionName",
  "CountyName" = EXCLUDED."CountyName",
  "CityName" = EXCLUDED."CityName",
  "FullDate" = EXCLUDED."FullDate",
  "CrashDate" = EXCLUDED."CrashDate",
  "FullTime" = EXCLUDED."FullTime",
  "MostSevereInjuryType" = EXCLUDED."MostSevereInjuryType",
  "AgeGroup" = EXCLUDED."AgeGroup",
  "InvolvedPersons" = EXCLUDED."InvolvedPersons",
  "Latitude" = EXCLUDED."Latitude",
  "Longitude" = EXCLUDED."Longitude",
  "Mode" = EXCLUDED."Mode"
WHERE crashdata."Mode" = EXCLUDED."Mode"
  OR EXCLUDED."Mode" = 'Pedestrian';
```

---

## 6. Application Architecture

### System Overview

```text
┌─────────────────────────────────────────────────────────┐
│                  React Frontend (Vite)                   │
│                                                          │
│  ┌──────────────────────────────────────────────────┐   │
│  │  App.tsx                                         │   │
│  │                                                  │   │
│  │  components/export-form.tsx                      │   │
│  │    [Mode ▼]  [Start Date]  [End Date]            │   │
│  │    [Fetch from WSDOT & Download SQL]             │   │
│  │                                                  │   │
│  │  components/export-results.tsx                   │   │
│  │    Result  ·  Log (this visit)                   │   │
│  │                                                  │   │
│  │  components/fix-json-panel.tsx                   │   │
│  │    [Debug: Fix Raw JSON ▼]  (collapsible)        │   │
│  └─────────────────────────┬────────────────────────┘   │
└────────────────────────────┼────────────────────────────┘
                             │ POST /api/fetch-and-generate-sql
                             │ application/json
                             ▼
┌─────────────────────────────────────────────────────────┐
│                  Flask Backend (Python)                  │
│                                                          │
│  POST /api/fetch-and-generate-sql                        │
│    1. Build WSDOT URL from mode + date range             │
│    2. requests.get(wsdot_url) → raw response             │
│    3. parse_malformed_json() → unwrap, check the limits  │
│    4. Check for a list of crash dicts                    │
│    5. generate_sql(records, mode, batch_size)            │
│    6. Return .sql as file download                       │
│                                                          │
│  POST /api/generate-sql  (fallback: file/paste upload)   │
│  POST /api/fix-json       (debug utility)                │
└─────────────────────────────────────────────────────────┘
```

### Tech Stack

| Layer | Technology | Version |
|-------|-----------|---------|
| Frontend | React + TypeScript | 19.x / 6.0.x |
| Build tool | Vite | 8.x |
| Styling | Tailwind CSS (via `@tailwindcss/vite`) | 4.x |
| Server state | TanStack Query (`@tanstack/react-query`) | 5.x |
| Backend | Python + Flask | 3.14 / 3.1 |
| Production server | Gunicorn | 27.x |
| Hosting | Render (full-stack) | — |

### Key Files

| File | Role |
|------|------|
| `backend/app.py` | Flask app — JSON fixer + SQL generator + API endpoints |
| `backend/test_json_fixer.py` | Unit tests for the JSON parsing, `generate_sql()` and the endpoints |
| `backend/test_e2e.py` | End-to-end integration tests (live WSDOT API, both modes) |
| `backend/seattle short.txt` | Sample malformed JSON for testing |
| `frontend/src/App.tsx` | Page layout: header, skip link and the three panels |
| `frontend/src/components/export-form.tsx` | Export form: mode, dates and date check |
| `frontend/src/components/export-results.tsx` | Result of the latest export and the log of this visit |
| `frontend/src/components/fix-json-panel.tsx` | Debug panel for fixing raw JSON |
| `frontend/src/components/ui/` | Components added from derailleur; don't edit here |
| `frontend/src/hooks/use-sql-export.ts` | `useSqlExport`: runs one export at a time and keeps each outcome, newest first |
| `frontend/src/lib/sql-export.ts` | The export's API call, file name, download and record count |
| `frontend/src/lib/local-date.ts` | Today's local date, and the page-return events that refresh it |
| `frontend/src/App.test.tsx`, `*.test.ts(x)` beside the form, hook and library, `frontend/src/test/setup.ts` | Frontend tests (Vitest) and their setup |
| `backend/.python-version` | Pins the backend's Python version on Render |
| `render.yaml` | Reference Render config (not applied by the live services; see below) |

### Deployment (Render)

| Service | Type | URL |
|---------|------|-----|
| `esri-exporter` | Python web service (Flask API, gunicorn) | <https://esri-exporter.onrender.com> |
| `esri-exporter-web` | Static site (React app, built by Vite) | <https://esri-exporter-web.onrender.com> |

- **Both services auto-deploy** on merge to `main`. The static site only rebuilds for changes under
  `frontend/` (its root directory is `./frontend`).
- The services were created in the Render dashboard, **not from `render.yaml`**. Their names differ
  from the file, and the file's env vars are not applied. Runtime versions are therefore pinned in
  places Render reads directly:
  - Python: `backend/.python-version` (3.14.3)
  - Node: `NODE_VERSION=24`, set in the static site's dashboard environment
- Static site build command: `npm install && npm run build`; publish directory `dist`.
- Set the backend's **Start Command** in the Render dashboard to
  `gunicorn --timeout 120 --bind 0.0.0.0:$PORT app:app`. The 120-second worker timeout
  leaves room for the WSDOT request's 60-second timeout and SQL generation; changing
  `render.yaml` alone does not update the live service. The `requests` timeout applies per connect
  and per read, not to total elapsed time, so a very slowly streaming response could still hit the
  120-second worker kill and return a bare HTML 500.
- The app calls the API through a **dashboard rewrite** on the static site: `/api/*` →
  `https://esri-exporter.onrender.com/api/*`. In local dev, Vite's proxy does the same.
- The API has no route at `/`, so the backend root URL returns 404. That's expected; use `GET /api`
  as the health check.
- Rollback: revert the merge, or use **Rollback** on a previous deploy in the dashboard. The pipeline
  is stateless, so there is no data impact.

---

## 7. API Reference

### Existing: `POST /api/fix-json`

Retained for debugging raw JSON output.

**Request:**

```json
{ "malformed_json": "<raw .txt file content>" }
```

**Response:**

```json
{ "fixed_json": "<pretty-printed JSON>", "message": "JSON successfully formatted" }
```

**Response 400:** the body is empty, isn't valid JSON, is over a JSON limit (below) or isn't a JSON object, or `malformed_json` is missing, not a string, over a JSON limit or can't be fixed. If `malformed_json` has a JSON syntax error, the message gives its position; every other 400 has fixed text.

**Response 413:** `{ "error": "Request is too large" }`, for a request over 4 MB. This applies to every endpoint except `generate-sql`.

**Response 415:** the `Content-Type` isn't JSON.

### New: `POST /api/fetch-and-generate-sql` (primary)

Calls the WSDOT API from the backend — no file upload needed.

**Request:** `application/json`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `mode` | String | Yes | `"Pedestrian"` or `"Bicyclist"` |
| `start_date` | String | Yes | `YYYYMMDD` — e.g. `"20250101"` |
| `end_date` | String | Yes | `YYYYMMDD` — e.g. `"20251231"` |
| `batch_size` | Integer | No | Rows per INSERT, 1 to 5000 (default: 500) |

**Response 200:**

```text
Content-Type: text/plain; charset=utf-8
Content-Disposition: attachment; filename="crashmap_import_pedestrian_20260224.sql"

<SQL file content>
```

**Response 400:** `{ "error": "Missing required field: mode" }`, or a message naming a body that is empty, isn't valid JSON, is over a JSON limit (below) or isn't a JSON object, or an invalid `mode` (not a string, or `Unrecognized mode: <mode>`), `start_date`, `end_date` (each a real `YYYYMMDD` date, start not after end) or `batch_size`.

**Response 415:** `{ "error": "Content-Type must be application/json" }`, when the `Content-Type` isn't JSON.

**Response 502:** `WSDOT API request failed (HTTP <status>). Please retry.` (no status when WSDOT never answered), `WSDOT returned an invalid response. Please retry or narrow the date range.` or `Invalid <field> in record <number> from WSDOT. Narrow the date range to leave it out.` Exception text and upstream bodies are logged server-side, not returned.

**Response 504:** WSDOT timed out; retry or narrow the date range.

### New: `POST /api/generate-sql` (fallback — file/paste upload)

For cases where direct API fetch is unavailable.

**Request:** `multipart/form-data`

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `file` | File (.txt) | Yes | Raw WSDOT response saved as file |
| `mode` | String | Yes | `"Pedestrian"`, `"Bicyclist"`, or any other single-line value of at most 100 characters without a NUL |
| `batch_size` | Integer | No | Rows per INSERT, 1 to 5000 (default: 500) |

**Response 200:** Same `.sql` file download as primary endpoint. The filename uses a slug of `mode` (`a-z`, `0-9` and hyphens, 50 characters at most, `other` if nothing is left); the SQL keeps `mode` as sent.

**Response 400:** `{ "error": "Missing required field: mode" }`, or a message for an invalid `mode` (contains a newline or a NUL, or is over 100 characters) or `batch_size`. A number that isn't valid for its column gives `Invalid <field> in record <number>`. A bad file gives `Failed to read file: expected UTF-8 text` or `Failed to parse JSON: <message>`. The parse message gives the position of a JSON syntax error; a file that is over a JSON limit, holds an integer too long for Python, isn't a list or has a record that isn't an object gets fixed text.

**Response 413:** `{ "error": "Request is too large" }`, for a request over 16 MB. All pedestrian records for 2015 to 2025 are about 12 MB as WSDOT sends them.

**JSON limits:** crash data may be nested 10 levels deep and hold 100,000 lists and objects in total. The same limits apply to the JSON body of a request, whose own outer object counts as a level but not toward the total. WSDOT's records use 2 levels and one object each. Past a limit, a request returns 400, and a response from WSDOT returns 502.

---

## 8. Development Phases

Hours per week are TBD based on team availability. Phases are ordered by dependency;
phases 1–3 must complete before 4–6.

### Phase 0 — Documentation

**Goal:** `ARCHITECTURE.md` and `TUTORIAL.md` complete and reviewed.

- `ARCHITECTURE.md` (this file) — technical reference for developers
- `TUTORIAL.md` — step-by-step operator guide for importing data

### Phase 1 — Foundation & Field Mapping

**Goal:** Working `generate_sql()` function with unit tests.

- Audit `fix_malformed_json()` for large-file robustness (currently processes strings
  in memory; uploads are limited to 16 MB, see §7)
- Implement `generate_sql(records, mode, batch_size=500) → str` in `backend/app.py`
- Implement field mapping: NULL coercion, `'` sanitization, string escaping, `CrashDate`
  derivation (`"geom"` is a generated column — excluded from INSERT)
- Add unit tests to `backend/test_json_fixer.py` covering:
  - Basic mapping with sample data
  - NULL coercion (empty string, `'` placeholder)
  - String escaping (apostrophes in city/county names)
  - Batch splitting
  - Known-duplicate `ColliRptNum` across two imports

### Phase 2 — Backend API

**Goal:** Tested Flask endpoint returning a valid `.sql` file.

- Implement `POST /api/generate-sql` in `backend/app.py`
- Accept `multipart/form-data` file upload (replaces JSON body for this endpoint)
- Return SQL as `Content-Disposition: attachment` response
- Validate required `mode` field; return 400 if missing
- Extend test suite

### Phase 3 — Frontend Refactor

**Goal:** Working end-to-end UI in local dev.

- Replace textarea input with `<input type="file" accept=".txt">` in `form.component.tsx`
- Add Mode selector (combobox or `<select>` with `Pedestrian`, `Bicyclist` as defaults;
  allow free-text entry for future modes)
- Add State field (pre-filled `Washington`, editable)
- Wire file upload to `POST /api/generate-sql` via `FormData`
- Add "Download .sql" button via Blob URL
- Retain "Debug: View Fixed JSON" as a collapsible section (still calls `/api/fix-json`)

### Phase 4 — Large File Handling

**Goal:** Pipeline handles statewide WSDOT exports without timeout.

- Profile with full county/statewide exports (estimated 10k–100k records)
- If memory is a concern: stream file in chunks before parsing
- Add progress indicator to frontend (indeterminate spinner during server processing)
- Adjust Render service timeout if needed (default: 30s; may need 120s for large files)

### Phase 5 — Testing & Hardening

**Goal:** Production-ready pipeline deployed to Render.

- End-to-end test with real WSDOT exports for both modes
- Verify guarded upsert behavior with known-duplicate `ColliRptNum` values
- Edge cases: `RegionName: "'"`, empty `AgeGroup`, extreme lat/long values
- Deploy to Render, validate `.sql` downloads and CrashMap materialized view refresh

---

## 9. Suggested Libraries and Tools

### Backend (Python — one new pip dependency: `requests`)

| Tool | Purpose | Notes |
| --- | --- | --- |
| `requests` | WSDOT API calls | Add to `backend/requirements.txt` |
| `json` (stdlib) | JSON parsing | Already used in `fix_malformed_json()` |
| `io` / `werkzeug` | File upload handling (fallback) | Flask provides via `request.files` |
| `datetime` (stdlib) | Date formatting | For header comment timestamps |

### Frontend

| Tool | Purpose | Notes |
| --- | --- | --- |
| `@tanstack/react-query` v5 | Server state, mutation lifecycle | `useMutation` for each POST; `useSqlExport` wraps the export's and keeps its outcomes |
| `Blob` + `URL.createObjectURL` | SQL file download | `downloadFile` in `lib/sql-export.ts`, called by `useSqlExport` before it reads the record count |
| React `useState` | UI-only state (mode, dates, debug toggle) | Used in `export-form.tsx` and `fix-json-panel.tsx` |

### Operator Tools (external)

| Tool | Purpose |
|------|---------|
| `psql` | Execute `.sql` file against Render PostgreSQL |
| pgAdmin / TablePlus / DBeaver | GUI alternative to `psql` for running SQL files |
| PostGIS (already on Render DB) | Computes the generated `"geom"` column (`ST_MakePoint` / `ST_SetSRID`); the pipeline never inserts it |

---

## 10. Post-Import Runbook

After executing the `.sql` file against CrashMap's Render database, run the following
to make new records visible in the app. See `TUTORIAL.md` for the full step-by-step guide.

```sql
-- Refresh both materialized views
REFRESH MATERIALIZED VIEW filter_metadata;
REFRESH MATERIALIZED VIEW available_years;
```

**Verify the import:**

```sql
-- Check record count by mode and year
SELECT "Mode", EXTRACT(YEAR FROM "CrashDate") AS year, COUNT(*)
FROM crashdata
GROUP BY "Mode", year
ORDER BY year DESC, "Mode";
```

CrashMap's filter dropdowns (counties, cities, years) are populated from these materialized
views. They will not reflect new data until both views are refreshed.

---

## 11. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Large files cause Render request timeout | High | High | Chunked reads; raise Render service timeout to 120s; add progress indicator |
| WSDOT export format adds or removes fields | Medium | High | Schema validation before SQL gen; log unknown fields as warnings |
| `RegionName: "'"` data quality issue | High | Low | Normalize any value that is only whitespace or `'` → `NULL` |
| Quotes or bad numbers in crash data break the SQL | Low | High | Text columns are quoted, with `'` doubled, and numeric columns accept only numbers in range (§5). Look over the script before running it |
| Operator runs bicyclist import before pedestrian | Medium | Medium | Warn prominently in TUTORIAL.md; consider a pipeline-level UI warning prompt |
| Bad coordinates cause `"geom"` generation failure | Low | Medium | Missing ones are inserted as `NULL`; a value outside the valid range rejects the request |
| Mode selected incorrectly for uploaded file | Medium | High | Show record count and sample data in preview before download; require explicit confirmation |
| Render DB PostGIS extension not enabled | Low | High | Verify once with `SELECT PostGIS_Version();`; document in TUTORIAL.md setup checklist |

---

## 12. Relationship to CrashMap

This pipeline feeds into CrashMap's data tier. Key CrashMap architectural details relevant
to this pipeline:

- **Table:** `crashdata` — single PostgreSQL table with PascalCase quoted column names
- **Primary key:** `"ColliRptNum"` (String)
- **Spatial index:** `idx_crashdata_geom` (GIST) on the `"geom"` column
- **Mode values:** CrashMap queries use `"Bicyclist"` and `"Pedestrian"` exactly — case matters
- **Severity mapping:** CrashMap maps raw `"MostSevereInjuryType"` values to display buckets
  (`Death`, `Major Injury`, `Minor Injury`, `None`) in its resolver layer — insert raw strings as-is
- **Materialized views:** `filter_metadata` and `available_years` must be refreshed after import
- **PostGIS:** Required for the `"geom"` column; already enabled on the Render database

CrashMap source: <https://github.com/nickmagruder/crashmap>

---

## 13. Database Schema Preparation

### Current `crashdata` Schema

After initial preparation, the `crashdata` table contains exactly 16 columns plus the
PostGIS generated column:

| Column | Type | Notes |
| --- | --- | --- |
| `"ColliRptNum"` | text (PK, NOT NULL) | Primary key |
| `"Jurisdiction"` | text | |
| `"StateOrProvinceName"` | text | Hardcoded `'Washington'` |
| `"RegionName"` | text | |
| `"CountyName"` | text | |
| `"CityName"` | text | |
| `"FullDate"` | text | ISO 8601 datetime string |
| `"FullTime"` | text | |
| `"MostSevereInjuryType"` | text | |
| `"AgeGroup"` | text | |
| `"InvolvedPersons"` | smallint | |
| `"Latitude"` | double precision | |
| `"Longitude"` | double precision | |
| `"Mode"` | text | Pipeline-stamped per export |
| `"CrashDate"` | date | Derived from `FullDate` |
| `"geom"` | geometry (PostGIS) | Generated from Lat/Lng — never inserted |

### Dropped Columns

`"CrashStatePlaneX"` and `"CrashStatePlaneY"` were present in the original schema
(inherited from the Prisma introspection of the WSDOT source format) but are unused by
CrashMap. All spatial work uses `"Latitude"`, `"Longitude"`, and the PostGIS `"geom"`
column exclusively. These columns were dropped from the Render database and removed from
`prisma/schema.prisma` in the CrashMap repo.

### Full Data Replacement Procedure

When replacing all data (e.g. re-importing a corrected backfill):

```sql
TRUNCATE TABLE crashdata;
```

Then re-run all import files (Pedestrian before Bicyclist for each year), refresh
materialized views, and run the Stage 5 validation checks in `TUTORIAL.md`.

### Prisma Schema Alignment

The CrashMap Prisma schema (`prisma/schema.prisma`) must always reflect the live DB columns.
After any manual `ALTER TABLE`, update the schema file and run `npx prisma generate` before
deploying. Do **not** run `prisma migrate` for manually-applied changes — it is only for
changes managed through Prisma's own migration system.
