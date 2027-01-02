# CrashMap Data Pipeline — Operator Tutorial

> This guide walks through the complete process of downloading crash data from the WSDOT
> portal, generating SQL with the CrashMap Data Pipeline, and importing it into CrashMap's
> database.

---

## Overview

The full workflow has five stages, plus a one-time database preparation stage for initial setup:

0. **Database Preparation** *(initial setup only)* — Drop unneeded columns, clear existing data, update Prisma schema
1. **Fetch** — The pipeline calls the WSDOT API directly; you select mode and date range in the UI
2. **Generate** — The pipeline converts the response to SQL and offers a `.sql` file download
3. **Import** — Run the `.sql` file against CrashMap's PostgreSQL database
4. **Refresh** — Refresh CrashMap's materialized views so the filters include the new data
5. **Validate** — Run data integrity checks to confirm the import is complete and correct

> **Important — Pedestrian data is authoritative for shared crashes.**
> The guarded upsert ensures Pedestrian records replace Bicyclist records regardless of
> import order, and Bicyclist records cannot overwrite an existing Pedestrian record.

---

## Stage 0: Database Preparation (Initial Setup Only)

> **Skip this stage for routine monthly imports.** It is only needed when resetting the
> database for a full data replacement from scratch.

Before the initial bulk import, the CrashMap `crashdata` table must be prepared: unneeded
columns removed, existing data cleared, and the Prisma schema in the CrashMap repo updated
to match.

### 0.1 Inspect the current schema

```sql
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_name = 'crashdata'
ORDER BY ordinal_position;
```

Compare the output against the pipeline's field mapping (see `ARCHITECTURE.md` §3). Columns
not in the mapping table are candidates for removal.

### 0.2 Drop unneeded columns

The WSDOT source data includes `CrashStatePlaneX` and `CrashStatePlaneY` (Washington State
Plane coordinate system). CrashMap uses only `Latitude`, `Longitude`, and the PostGIS `geom`
generated column — the State Plane columns are never queried or exposed. Drop them:

```sql
ALTER TABLE crashdata
  DROP COLUMN "CrashStatePlaneX",
  DROP COLUMN "CrashStatePlaneY";
```

### 0.3 Clear all existing data

For a full data replacement, truncate the table:

```sql
TRUNCATE TABLE crashdata;
```

`TRUNCATE` is faster than `DELETE FROM` for a full clear and preserves the table structure,
constraints, and indexes.

### 0.4 Update Prisma schema in CrashMap

After dropping DB columns, the CrashMap Prisma schema must be updated to match — otherwise
every `crashdata` query will fail with "column does not exist."

In `prisma/schema.prisma` (CrashMap repo), remove these two lines from the `CrashData` model:

```prisma
crashStatePlaneX     Float?   @map("CrashStatePlaneX") @db.Real
crashStatePlaneY     Float?   @map("CrashStatePlaneY") @db.Real
```

Regenerate the Prisma client and deploy:

```bash
npx prisma generate
```

Push to `main` to trigger Render auto-deploy. No `prisma migrate` is needed — the DB change
was applied manually in step 0.2.

---

## Stage 1: Fetch Data from WSDOT

The pipeline calls the WSDOT REST API directly from the backend — no browser export,
no copy-paste required.

### 1.1 Open the CrashMap Data Pipeline

Navigate to the deployed pipeline app (Render URL) or run it locally:

```bash
# Local development
cd backend && python app.py
# In another terminal:
cd frontend && npm run dev
# Open http://localhost:5173
```

### 1.2 Select the mode

In the **Mode** dropdown, select:

- `Pedestrian` — fetches "Pedestrians by Injury Type"
- `Bicyclist` — fetches "Bicyclists by Injury Type"

> **Double-check the mode.** Every record in the `.sql` file is stamped with the selected
> mode. Fetching bicyclist data while `Pedestrian` is selected will mislabel all records.

### 1.3 Set the date range

Enter a **Start Date** and **End Date**. The WSDOT tool goes back 10 years.

For the initial 10-year backfill, run the import separately for each year range you need.

> **Tip:** For the initial backfill, run Pedestrian for all 10 years first, then Bicyclist, to
> make the priority rule easy to follow while validating the import.

<!-- -->

> **WSDOT revises past data.** Late-filed crash reports keep arriving for months. For example,
> WSDOT returned 2,205 pedestrian crashes for 2025 in Nov 2026, vs 2,037 at the Feb 2026
> backfill. Re-running an earlier period refreshes matching-mode records and adds new ones.
> The pipeline never deletes records that WSDOT later removes.

### 1.4 Generate and download

Click **Fetch from WSDOT & Download SQL**. The backend will:

1. Call the WSDOT API for the selected mode and date range
2. Decode the JSON-string response
3. Map all fields to CrashMap's schema
4. Generate batched `INSERT ... ON CONFLICT DO UPDATE` statements with a Pedestrian-priority guard
5. Return a `.sql` file download

The `.sql` file downloads automatically to your browser's default download folder.
The filename follows the pattern `crashmap_<mode>_<startdate>_<enddate>.sql`
(e.g. `crashmap_pedestrian_20250101_20251231.sql`).

### 1.5 Repeat for the other mode

Run the full workflow a second time with the other mode selected.

The guarded upsert preserves Pedestrian priority regardless of import order.

---

### Fallback: Manual Copy from DevTools

If the direct API fetch is unavailable (network restrictions, API changes, testing), you
can manually copy the response from the browser and send it to the API as a file.

1. Open the WSDOT portal in a browser
2. Open **DevTools** → **Network** tab
3. Apply your filters (date range, report type) and trigger the data load
4. Find the `GetPublicPortalData` request in the Network tab
5. Click it → **Response** tab → select all → copy
6. In the pipeline, expand the **Debug: Fix Raw JSON** section and paste the response
   to confirm the JSON parses correctly. Skip this step for a response of more than about three
   years: the panel takes requests up to 4 MB, and the upload in step 7 up to 16 MB
7. To generate SQL, save the copied response as a UTF-8 `.txt` file (with or without a byte
   order mark) and send it to `POST /api/generate-sql` with `curl` or a tool like Insomnia/Postman
   (see `ARCHITECTURE.md` §7). The UI has no upload:

   ```bash
   curl --fail-with-body -F "file=@response.txt" -F "mode=Pedestrian" \
     -o crashmap_pedestrian.sql http://localhost:5000/api/generate-sql
   ```

   If `curl` reports an error, don't import `crashmap_pedestrian.sql`: it isn't the new SQL.

The raw response is a single line of escaped JSON (a JSON string containing the array) — this is expected.

---

## Stage 2: Generate SQL

Stage 2 is handled automatically inside Stage 1. When you click **Fetch from WSDOT &
Download SQL**, the backend fetches the data, decodes the JSON, maps the fields, and
streams the resulting `.sql` file back to your browser as an automatic download.

There is no separate "generate" step — the download is the output of the fetch.

---

## Stage 3: Import into CrashMap's Database

### 3.1 Get the database connection string

The `DATABASE_URL` for CrashMap's Render PostgreSQL is stored in the Render dashboard
environment variables. It looks like:

```text
postgresql://user:password@hostname.render.com:5432/dbname?sslmode=require
```

> **Never commit this value to git.** Copy it temporarily into your terminal session only.

### 3.2 Run the SQL file

#### Option A — `psql` (command line)

```bash
psql "$DATABASE_URL" -f crashmap_pedestrian_20250101_20251231.sql
```

You should see output like:

```text
INSERT 0 500
INSERT 0 500
INSERT 0 432
```

Each line corresponds to one batch. The number after `INSERT 0` is the rows inserted or
updated; guarded-upsert rows ignored by the priority rule are not counted. Re-imports may
update existing same-mode rows.

#### Option B — GUI tool (pgAdmin, TablePlus, DBeaver)

1. Connect to the Render database using the connection string
2. Open a Query window
3. Open or paste the `.sql` file contents
4. Execute

### 3.3 Verify the import

Run a quick check to confirm records were inserted:

```sql
SELECT "Mode", EXTRACT(YEAR FROM "CrashDate") AS year, COUNT(*)
FROM crashdata
GROUP BY "Mode", year
ORDER BY year DESC, "Mode";
```

Expected: new rows visible for the mode and year(s) you imported.

Also spot-check a specific record from your source data:

```sql
SELECT * FROM crashdata WHERE "ColliRptNum" = '3838031';
```

---

## Stage 4: Refresh CrashMap Materialized Views

CrashMap's filter dropdowns (counties, cities, years) are populated from two materialized
views. **These must be refreshed manually after every import.** Until you refresh them,
new records will appear on the map but may not show in filters.

### 4.1 Run the refresh

```sql
REFRESH MATERIALIZED VIEW filter_metadata;
REFRESH MATERIALIZED VIEW available_years;
```

Run these in the same `psql` session or GUI tool used in Stage 3.

### 4.2 Verify the refresh

```sql
-- Check that new counties/cities appear
SELECT DISTINCT county FROM filter_metadata ORDER BY county;

-- Check that new years appear
SELECT year FROM available_years ORDER BY year DESC;
```

### 4.3 Check the CrashMap app

Open CrashMap and verify:

- New records appear as dots on the map
- Year filter includes newly imported year(s)
- County and city filters include newly imported locations

---

## Full Import Checklist

Use this checklist each time you import new data.

### Pedestrian Import

- [ ] Open CrashMap Data Pipeline
- [ ] Set Mode = `Pedestrian`
- [ ] Set Start Date and End Date (e.g. January 1 to December 31, 2025)
- [ ] Click **Fetch from WSDOT & Download SQL** — file downloads automatically
- [ ] Run `.sql` against Render PostgreSQL: `psql "$DATABASE_URL" -f <file>.sql`
- [ ] Confirm insert counts in psql output
- [ ] Spot-check a record in the database

### Bicyclist Import (either order works)

- [ ] Open CrashMap Data Pipeline
- [ ] Set Mode = `Bicyclist`
- [ ] Set same date range as Pedestrian import
- [ ] Click **Fetch from WSDOT & Download SQL** — file downloads automatically
- [ ] Run `.sql` against Render PostgreSQL: `psql "$DATABASE_URL" -f <file>.sql`
- [ ] Confirm insert counts (they can be lower than the batch size: rows that would overwrite a Pedestrian record are skipped)

### After Both Imports

- [ ] `REFRESH MATERIALIZED VIEW filter_metadata;`
- [ ] `REFRESH MATERIALIZED VIEW available_years;`
- [ ] Verify new records visible in CrashMap app
- [ ] Verify year and location filters updated

---

## Stage 5: Data Validation

Run these checks after completing any import — single year or full backfill — before
declaring the import complete. Run them after Stage 4 (materialized view refresh).

### 5.1 Record counts by mode and year

```sql
SELECT "Mode", EXTRACT(YEAR FROM "CrashDate") AS year, COUNT(*)
FROM crashdata
GROUP BY "Mode", year
ORDER BY year DESC, "Mode";
```

Expected: both `Pedestrian` and `Bicyclist` rows for every year in scope, with plausible
record counts. No unexpected `NULL` mode or years.

**Reference — initial backfill totals (2015–2026):**

| Mode | Total records |
| ------ | -------------- |
| Pedestrian | 22,419 |
| Bicyclist | 13,213 |
| **Combined** | **35,632** |

### 5.2 Null checks on required fields

```sql
SELECT COUNT(*) FROM crashdata WHERE "ColliRptNum" IS NULL;
SELECT COUNT(*) FROM crashdata WHERE "Latitude" IS NULL OR "Longitude" IS NULL;
SELECT COUNT(*) FROM crashdata WHERE "CrashDate" IS NULL;
SELECT COUNT(*) FROM crashdata WHERE "Mode" IS NULL;
```

All four should return `0`.

### 5.3 PostGIS geometry check

```sql
SELECT COUNT(*) FROM crashdata WHERE geom IS NULL;
```

Expected: `0`. A non-zero count means some records have NULL coordinates — PostGIS cannot
generate `geom` for those rows and they will not appear on the map.

### 5.4 Spot-check sample records

```sql
SELECT "ColliRptNum", "Mode", "CrashDate", "CountyName", "CityName",
       "Latitude", "Longitude", ST_AsText(geom)
FROM crashdata
ORDER BY "CrashDate" DESC
LIMIT 5;
```

Verify: `CrashDate` is `YYYY-MM-DD` format, coordinates are within Washington State
(lat ~45–49°N, lon ~-124 to -116°W), `geom` is a valid `POINT(lng lat)`.

### 5.5 Mode totals

```sql
SELECT "Mode", COUNT(*) FROM crashdata GROUP BY "Mode" ORDER BY "Mode";
```

Cross-reference against expected totals for the imported date range. Significant
under-counts may indicate a failed or incomplete import batch.

---

## Troubleshooting

### WSDOT timeout, invalid response, or JSON parse error

**Direct fetch path:** The WSDOT API may be temporarily unavailable or the date range
may have returned an invalid response or timed out. Try a narrower date range, or wait and retry.
Use the DevTools fallback (see Stage 1) if the API is consistently unreachable.

**`Invalid <field> in record <number>`:** That record has a latitude, longitude or number of
involved persons that isn't valid, or a text value that is a list or object or holds a character
the database can't store. Retrying won't help, and neither will the upload fallback, which refuses
the same record. Split the date range into shorter exports to leave the record out.

**`WSDOT API request failed (HTTP 404)`:** WSDOT has moved the endpoint. This
happened in 2026, when `CrashDataPortalService.svc/REST/` became
`Api/CrashDataPortalService/`. Retrying won't help. To find the new URL, see
"Endpoint history" in `ARCHITECTURE.md` §2. Then update `_WSDOT_BASE_URL` in
`backend/app.py` and `backend/test_e2e.py`, and run `python test_e2e.py` to confirm.

**Fallback path (Debug: Fix Raw JSON or `POST /api/generate-sql`):** The pasted or uploaded
content may be incomplete.
Copy the full response again from the DevTools Network tab — ensure you selected all
text in the Response panel. Pasting it into a text editor and saving
it is fine, but don't reformat or edit the content.

### psql: SSL connection required

Add `?sslmode=require` to your connection string if it's not already present. Render
requires SSL for all external connections.

### psql: permission denied for table crashdata

You are connecting with the wrong database user or to the wrong database. Check the
`DATABASE_URL` in the Render dashboard.

### Records imported but don't appear on the map

The map reads `crashdata` directly, so it doesn't depend on the materialized views. Check that
CrashMap's filters include the mode, dates and place you imported, then hard-refresh the browser tab
(`Ctrl+Shift+R` / `Cmd+Shift+R`).

### New counties, cities or years are missing from the filters

The materialized views need refreshing. Run:

```sql
REFRESH MATERIALIZED VIEW filter_metadata;
REFRESH MATERIALIZED VIEW available_years;
```

### Duplicate records (same crash in both ped and bike reports)

This is expected behavior, not an error. The guarded upsert keeps Pedestrian data authoritative
regardless of import order: an incoming Pedestrian record replaces a Bicyclist record, while
an incoming Bicyclist record cannot replace a Pedestrian record. You may see fewer affected
rows than the batch size because protected conflicts are skipped.

### Wrong mode selected for a file

If you realize you imported a bicyclist file as "Pedestrian" (or vice versa), the
affected records must be updated manually:

```sql
-- Fix mode for specific collision report numbers
UPDATE crashdata
SET "Mode" = 'Bicyclist'
WHERE "ColliRptNum" IN ('3838031', '3887523', ...);
```

Or, if the entire import needs to be redone, delete the affected records and re-import
with the correct mode:

```sql
-- Remove all records from a specific import date range with wrong mode
DELETE FROM crashdata
WHERE "Mode" = 'Pedestrian'
  AND "CrashDate" BETWEEN '2025-01-01' AND '2025-12-31'
  AND "ColliRptNum" IN (<list of affected ColliRptNums>);
```

Then refresh the materialized views and re-import with the correct mode.

---

## Local Development Setup

To run the pipeline locally:

```bash
# 1. Clone the repo
git clone https://github.com/nickmagruder/esri-exporter.git
cd esri-exporter

# 2. Backend
cd backend
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py              # Runs on http://localhost:5000

# 3. Frontend (new terminal)
cd frontend
npm install
npm run dev                # Runs on http://localhost:5173
```

The Vite dev server proxies `/api/*` requests to the Flask backend automatically.

To verify the local setup: select Mode = `Bicyclist`, set a date range, and click
**Fetch from WSDOT & Download SQL**. Confirm a `.sql` file downloads and the INSERT
statements match the field mapping in `ARCHITECTURE.md`.
