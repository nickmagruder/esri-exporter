# AGENTS.md — CrashMap Data Pipeline (ESRI Exporter)

> Agent context for the ESRI Exporter / CrashMap Data Pipeline project. Canonical for every
> AI tool; `CLAUDE.md` imports it and adds Claude-only notes.

## Shared standards (clankers)

Check clankers first. Universal standards, skills and agents come from the
**clankers** repo (<https://github.com/nickmagruder/clankers>, local:
`~/.claude/clankers`) and load globally: git, PRs, AI review, issues and docs
follow `~/.claude/clankers/standards/` here as in every repo. This file holds
only facts specific to this project and doesn't restate or override those
rules; this project's only exceptions are the ones listed for it under
"Exceptions to clankers standards" in `~/.claude/clankers/registry/PROJECTS.md`
(none today).

## Project Overview

**CrashMap Data Pipeline** (formerly ESRI Exporter) is a full-stack web tool for importing
crash data from the WSDOT collision REST API into CrashMap's PostgreSQL database. The backend
fetches data directly from WSDOT, decodes the JSON-string response, maps fields to
CrashMap's schema, and generates a `.sql` file for the operator to run against the Render DB.

- **WSDOT data source:** <https://remoteapps.wsdot.wa.gov/highwaysafety/collision/data/portal/public/>
- **CrashMap (destination):** <https://github.com/nickmagruder/crashmap>

---

## Stack

| Layer | Technology | Notes |
| --- | --- | --- |
| Frontend | React 19 + TypeScript 6.0 | Vite 8 build tool; TS pinned `~6.0` until typescript-eslint supports TS 7 |
| Styling | Tailwind CSS 4 | `@tailwindcss/vite`; config lives in `src/styles/global.css` (`@theme`) |
| Backend | Python 3.14 + Flask 3.1 | Python pinned in `backend/.python-version` |
| Production server | Gunicorn 27 | Render deployment |
| Hosting | Render (full-stack) | Two dashboard-managed services; `render.yaml` is reference only (see Deployment) |

Current version: see the `**Version:**` line in `README.md`. No database, no ORM, no auth. The pipeline is stateless — all processing is in-memory,
output is a downloadable `.sql` file.

---

## Key Architecture Decisions

### Data Source

The WSDOT portal has no export button. Data is retrieved via a public REST API:

```text
GET https://remoteapps.wsdot.wa.gov/highwaysafety/collision/data/portal/public/
    Api/CrashDataPortalService/GetPublicPortalData
    ?rptCategory=Pedestrians%20and%20Pedacyclists
    &rptName=Pedestrians%20by%20Injury%20Type   (or "Bicyclists by Injury Type")
    &reportStartDate=20250101
    &reportEndDate=20251231
```

The endpoint moved in 2026: the old `CrashDataPortalService.svc/REST/` path now returns 404.
If it moves again, read `baseRestUrl` in the portal's
`Scripts/ContentCode/runReportButtonClicked.js` (see `ARCHITECTURE.md` §2, "Endpoint history").

The pipeline backend calls this API directly using `requests`. The operator selects mode
and date range in the UI — no browser copy-paste needed.

Fallback for dev/testing: save the raw response from the browser DevTools Network tab
(the `GetPublicPortalData` request → Response tab → copy all) as a file and send it to
`POST /api/generate-sql`. The UI has no upload.

Response size: ~1.1 MB per year of statewide data per mode. The initial backfill
(2015–2025 full years + January 2026, both modes) was ~26 MB total across 24 API calls.

### Input Format

The WSDOT API response is a single-line JSON string containing the record array. The current
endpoint encodes it once. The legacy endpoint and the saved samples encode it twice, with excessive
quote escaping. Both SQL endpoints unwrap it with `parse_malformed_json()` in `backend/app.py`,
which returns the records and refuses JSON over 10 levels deep, 100,000 lists and objects or 1,000,000 values. The older
`fix_malformed_json()` reads the same input but returns indented text; only `/api/fix-json` uses it.

### SQL Output Strategy

- All generated inserts use a guarded upsert: `ON CONFLICT ("ColliRptNum") DO UPDATE SET` every inserted
  column, `WHERE crashdata."Mode" = EXCLUDED."Mode" OR EXCLUDED."Mode" = 'Pedestrian'`.
  Re-running the latest file for a period is safe; an older generated file would put its older
  values back. Re-importing a period refreshes its same-mode rows with WSDOT's current values.
- **The Pedestrian record is authoritative** for a crash in both reports, whichever file runs
  first: a Pedestrian row replaces the existing row, and a row in any other mode never replaces
  one in a different mode.
- A `ColliRptNum` repeated in the source starts a new `INSERT`, because PostgreSQL rejects an
  upsert that updates the same row twice.
- No direct database connection from the pipeline. The operator runs the `.sql` file
  via `psql` or a GUI tool against the Render PostgreSQL database.

### Mode Field

WSDOT API responses contain no `Mode` field. The operator selects the mode (`Pedestrian`,
`Bicyclist`, or future modes like `Motor Vehicle`) in the UI before fetching.
The selected value is stamped onto every record during SQL generation.

### Dropped Columns

`CrashStatePlaneX` and `CrashStatePlaneY` from the WSDOT data are **not inserted** into
CrashMap. CrashMap uses `Latitude`, `Longitude`, and the PostGIS `"geom"` column exclusively.

### PostGIS Geometry

`"geom"` is a **generated column** in the CrashMap schema — PostgreSQL computes it
automatically from `"Latitude"` and `"Longitude"`. Do **not** include `"geom"` in INSERT
statements; doing so raises `ERROR: cannot insert a non-DEFAULT value into column "geom"`.

---

## Field Mapping: WSDOT → CrashMap `crashdata`

| WSDOT Field | CrashMap Column | Notes |
| --- | --- | --- |
| `ColliRptNum` | `"ColliRptNum"` | Primary key |
| `Jurisdiction` | `"Jurisdiction"` | Direct map |
| *(not in WSDOT)* | `"StateOrProvinceName"` | Hardcoded `'Washington'` |
| `RegionName` | `"RegionName"` | `'` placeholder → `NULL` |
| `CountyName` | `"CountyName"` | Direct map |
| `CityName` | `"CityName"` | `'` placeholder → `NULL` |
| `FullDate` | `"FullDate"` | ISO 8601 text as-is |
| `FullDate` (parsed) | `"CrashDate"` | Date part only: `YYYY-MM-DD` |
| `FullTime` | `"FullTime"` | Direct map |
| `MostSevereInjuryType` | `"MostSevereInjuryType"` | Insert raw — CrashMap bucket-maps |
| `AgeGroup` | `"AgeGroup"` | Empty string → `NULL` |
| `InvolvedPersons` | `"InvolvedPersons"` | Integer (SmallInt in DB) |
| ~~`CrashStatePlaneX`~~ | *(dropped)* | Not needed by CrashMap |
| ~~`CrashStatePlaneY`~~ | *(dropped)* | Not needed by CrashMap |
| `Latitude` | `"Latitude"` | Double Precision |
| `Longitude` | `"Longitude"` | Double Precision |
| *(UI-selected)* | `"Mode"` | `'Pedestrian'`, `'Bicyclist'`, etc. |
| *(generated)* | `"geom"` | Generated column — DB computes from Lat/Lng automatically; **not inserted** |

---

## Key Files

| File | Purpose |
| --- | --- |
| `backend/app.py` | Flask app — `parse_malformed_json()`, `fix_malformed_json()`, `generate_sql()` + API endpoints |
| `backend/requirements.in`, `backend/requirements.txt` | Direct Python deps (Flask, Werkzeug, Flask-Cors, Gunicorn, requests, urllib3) and the hash-locked file compiled from them with the `uv pip compile` command in its header. Edit `requirements.in`, then recompile; don't edit `requirements.txt` by hand. A recompile keeps existing pins; add `--upgrade` or `--upgrade-package <name>` to move them |
| `backend/test_json_fixer.py` | Unit tests for the JSON parsing, `generate_sql()` and the endpoints |
| `backend/test_e2e.py` | End-to-end integration tests (live WSDOT API calls, both modes) |
| `backend/seattle short.txt` | Sample malformed WSDOT response for testing |
| `backend/seattle.txt` | Full-size sample (same format, more records) |
| `frontend/src/App.tsx` | Page layout: header, form column, result column |
| `frontend/src/components/export-form.tsx`, `export-results.tsx`, `fix-json-panel.tsx` | The export form, the result and log panel, and **Debug: Fix Raw JSON** |
| `frontend/src/components/ui/`, `frontend/src/lib/color-mode.ts` | Copied from [derailleur](https://github.com/nickmagruder/derailleur) (v0.1.8 for `input`, `native-select`, `textarea` and `color-mode.ts`; v0.1.1 for the rest). **Never edit them here**: fix derailleur, tag it and re-add (`npx shadcn@4 add nickmagruder/derailleur/<item>#<tag> -y`, `-y -o` to replace a changed item) |
| `frontend/src/hooks/use-sql-export.ts` | `useSqlExport`: runs one export at a time and keeps each outcome, newest first |
| `frontend/src/lib/sql-export.ts` | The export's API call, file name, download and record count |
| `frontend/src/lib/local-date.ts` | Today's local date, and the page-return events that refresh it |
| `frontend/src/App.test.tsx`, `*.test.ts(x)` beside the form, hook and library, `frontend/src/test/setup.ts` | Frontend tests (Vitest) and their setup |
| `frontend/vite.config.ts` | Dev proxy: `/api` → `localhost:5000`; `@/` imports (`paths` in `tsconfig.app.json`); Vitest settings |
| `backend/.python-version` | Pins Render's Python (3.14.3); Render reads it even without a Blueprint |
| `frontend/src/styles/global.css` | Tailwind 4 entry and the derailleur theme: color tokens for both modes, radius and the sans and mono fonts |
| `render.yaml` | Reference deployment config; **not applied** by the live services |
| `GLOSSARY.md` | What the app's terms mean (export, record, result…); use them in names and docs |
| `ARCHITECTURE.md` | Technical reference: field mapping, SQL strategy, WSDOT endpoint history, deployment |
| `TUTORIAL.md` | Operator guide: fetch → generate → import → refresh; troubleshooting |
| `DEPENDENCY_UPGRADE_PLAN.md` | Nov 2026 upgrade plan, all phases done; deferrals and rationale |
| `AGENTS.md` / `CLAUDE.md` | Agent context; `AGENTS.md` is canonical, `CLAUDE.md` imports it plus Claude-only notes |
| `backend/requirements-dev.txt`, `backend/ruff.toml` | Test, coverage and lint tools (pytest, pytest-cov, ruff) and ruff's rule set (defaults plus bugbear `B`) |
| `package.json`, `lint-staged.config.js`, `.husky/`, `.nvmrc` | Repo tooling only: pre-commit (ESLint on staged frontend files, then `scripts/gitleaks-staged.sh`) and commit-msg (`scripts/commit-msg.ts`, rules in `scripts/commit-msg-rules.ts`) hooks, set up by `npm install` at the root |
| `.markdownlint-cli2.jsonc` | Markdown lint rules, from clankers; table pipe style (MD060) is off pending #51 |
| `.github/workflows/` | `ci.yml` (the required `check` job and the `markdown` lint job), `smoke.yml` (production smoke test after each push to `main`, daily and by hand), `codeql.yml`, `scorecard.yml`, `dependency-review.yml` (fails PRs adding a high advisory), `dependabot-auto-merge.yml` (dev-dependency patches only: the frontend `dev-patch` group, or a patch-only `repo-tooling` or `python` update; after its own dependency review; Render then deploys them; a push by anyone but Dependabot, "Update branch" included, turns auto-merge off); actions pinned by SHA |
| `scripts/change-guards.ts`, `scripts/change-guards-rules.ts` | CI check for weakened tests and suppressions in TS and Python, and PR size (tests in `scripts/__tests__/`). Verbatim copies of clankers `templates/change-guards/`: change the rules there and re-sync; settings in `scripts/change-guards.config.ts` |
| `smoke/`, `playwright.config.ts` | Production smoke test (Playwright): the page loads and `/api/fix-json` answers. Never calls WSDOT |
| `scripts/wait-for-deploy.ts`, `scripts/wait-for-deploy-rules.ts` | `smoke.yml` step: waits until the live API runs this commit's backend and the site serves its frontend build (tests in `scripts/__tests__/`) |
| `.github/copilot-instructions.md`, `.github/instructions/`, `.github/skills/code-review/` | PR reviewers' instructions (the skill is synced from clankers `skills/pr-review`) |
| `.github/ISSUE_TEMPLATE/`, `.github/pull_request_template.md`, `.github/dependabot.yml` | Issue forms, PR template, weekly grouped updates |
| `CONTRIBUTING.md`, `SECURITY.md` | Coding standards (also read by PR reviewers); vulnerability reporting |

---

## API Endpoints

### `GET /api`

Health check: 200 with a small JSON `message`, plus the running `commit` on Render.

### `POST /api/fix-json` (existing — retained for debugging)

```json
{ "malformed_json": "<raw API response>" }
```

Returns `{ "fixed_json": "<pretty JSON>", "message": "JSON successfully formatted" }`.
Invalid JSON, JSON over 10 levels deep, 100,000 lists and objects or 1,000,000 values, an empty body and valid JSON that isn't an object
return 400; a request over 4 MB returns 413; a `Content-Type` that isn't JSON returns 415.

### `POST /api/generate-sql` (implemented)

```text
Request:  multipart/form-data
  file:        <.txt upload>  (fallback path)
  mode:        "Pedestrian" | "Bicyclist" | <other>  (any single line of at most 100 characters without a NUL; a slug of it names the download)
  batch_size:  500 (optional, 1 to 5000)

Response 200: Content-Disposition: attachment — .sql file download
Response 400: { "error": "Missing required field: <mode|file>" }
Response 400: { "error": "Invalid mode: must not contain a newline" }   (or "a null character")
Response 400: { "error": "Invalid mode: must be 100 characters or fewer" }
Response 400: { "error": "Invalid batch_size: expected a whole number from 1 to 5000" }
Response 400: { "error": "Failed to read file: expected UTF-8 text" }   (a leading byte order mark is accepted)
Response 400: { "error": "Failed to parse JSON: <message>" }   (a JSON syntax error gives its position; anything else gets fixed text)
Response 400: { "error": "Invalid <field> in record <number>" }   (a bad number, or a NUL, unpaired surrogate, list or object in a text value)
Response 413: { "error": "Request is too large" }   (over 16 MB)
```

### `POST /api/fetch-and-generate-sql` (implemented)

```text
Request:  application/json
  mode:          "Pedestrian" | "Bicyclist"
  start_date:    "YYYYMMDD"
  end_date:      "YYYYMMDD" (not before start_date, at most 11 years)
  batch_size:    500 (optional, 1 to 5000)

Response 200: Content-Disposition: attachment — .sql file download
Response 400: { "error": "Missing required field: <mode|start_date|end_date>" }
Response 400: { "error": "Request body must be valid JSON" }   (also for an empty body)
Response 400: { "error": "Request body must be a JSON object" }
Response 400: { "error": "Unrecognized mode: <mode>" }
Response 400: { "error": "Invalid <mode|start_date|end_date|batch_size>: <what was expected>" }
Response 400: { "error": "start_date must not be after end_date" }
Response 400: { "error": "Date range must be 11 years or less" }
Response 400: { "error": "JSON is over the limit of 10 levels, 100000 lists and objects or 1000000 values" }
Response 413: { "error": "Request is too large" }   (over 4 MB)
Response 415: { "error": "Content-Type must be application/json" }
Response 502: { "error": "WSDOT API request failed (HTTP <status>). Please retry." }   (no suffix without a response)
Response 502: { "error": "WSDOT returned an invalid response. Please retry or narrow the date range." }
Response 502: { "error": "Invalid <field> in record <number> from WSDOT. Narrow the date range to leave it out." }
Response 502: { "error": "WSDOT response is too large. Narrow the date range." }   (over 16 MB)
Response 504: { "error": "WSDOT request timed out. Please retry or narrow the date range." }
```

---

## Development Setup

```bash
# Backend
cd backend
python -m venv venv
source venv/bin/activate    # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py               # http://localhost:5000 (FLASK_DEBUG=true for reload and debugger)

# Frontend (new terminal)
cd frontend
npm install
npm run dev                 # http://localhost:5173
```

Vite proxies `/api/*` to Flask automatically (`vite preview` on :4173 reuses the same proxy).

**Test with sample data:** Send `backend/seattle short.txt` to `POST /api/generate-sql` as `file`
with `mode=Pedestrian`, and check that the SQL matches the field mapping table above.

---

## Testing & Verification

CI (`.github/workflows/ci.yml`, job `check`) runs the frontend lint (zero warnings), knip, typecheck,
tests and build, `ruff check` and `pytest test_json_fixer.py` with a coverage report, the repo tooling tests
(`npm test` at the root) and the change guards (`npm run guards`: no `.only`/`.skip`, pytest skips,
suppression comments or net-removed assertions without a `Test-guard: <reason>` commit line). The
WSDOT end-to-end tests stay manual. A second job, `markdown`, lints the Markdown files
(`npm run lint:md` at the root; rules in `.markdownlint-cli2.jsonc`).

**Production smoke test** (at the root): `npx playwright install chromium` once, then `npm run smoke`.
It tests the live site; set `SMOKE_URL` for another one. `smoke.yml` runs it after each push to `main`.

**Backend** (in `backend/`, venv active; `pip install -r requirements-dev.txt` for the tools):

- `ruff check .`: lint (`ruff.toml`).
- `pytest -W error test_json_fixer.py`: all the unit and endpoint tests, as CI runs them; needs
  `seattle short.txt`. `python test_json_fixer.py` runs only the 12 original tests.
- `python test_e2e.py`: 10 tests against the **live** WSDOT API (Jan 2025 window). A failure can
  mean WSDOT is down or has moved the endpoint; check with `curl` before blaming code.
- **SQL guardrail for dependency or refactor work:** generate SQL from `seattle short.txt` (both
  modes) and `seattle.txt` before the change, save it outside the repo, regenerate after, and
  compare byte-for-byte, ignoring only the `-- Generated:` line. It must be identical.
- gunicorn doesn't run on Windows. To smoke-test it, use WSL (Ubuntu): WSL's Python has no `venv`
  module, so `pip install --target <dir> --platform manylinux2014_x86_64 --only-binary=:all:` from
  the Windows venv and run `PYTHONPATH=<dir> python3 -m gunicorn app:app` in WSL. Run `wsl` with
  `MSYS_NO_PATHCONV=1` from Git Bash.

**Frontend** (in `frontend/`):

- `npm test` (Vitest, jsdom): `src/App.test.tsx` renders the app with a mocked `fetch`, and the form,
  hook and library have their own tests beside them; `src/test/setup.ts` stubs the browser APIs
  jsdom lacks. Find elements by role or label, never by class, so the tests survive a restyle.
- `npm run typecheck` (`tsc -b`): **`npm run build` does not type-check** (it's `vite build` only), so run this separately.
- `npm run lint` (ESLint 10 flat config + React Compiler rules) and `npm run build`.
- **Visual regression check used for upgrades:** in the browser, snapshot `getComputedStyle` of
  every element (debug panel open) before the change, then compare after, in both `npm run dev`
  and the production build via `npm run preview`. Expect 0 differences.
- Manual flow: fetch → `.sql` download through the `/api` proxy, **Debug: Fix Raw JSON**, and the
  start > end date validation.

---

## Deployment (Render)

| Service | Type | URL | Deploys |
| --- | --- | --- | --- |
| `esri-exporter` | Python web service (API) | <https://esri-exporter.onrender.com> | Auto on commit to `main` |
| `esri-exporter-web` | Static site (the app) | <https://esri-exporter-web.onrender.com> | Auto on commit (root `./frontend`) |

- Both services were **created in the dashboard, not from `render.yaml`**: the names differ from
  the file, and its env vars are not applied. Pin versions in ways Render reads directly:
  - Backend Python: `backend/.python-version`
  - Frontend Node: dashboard env var `NODE_VERSION=24`
- Set the backend dashboard Start Command to `gunicorn --timeout 120 --bind 0.0.0.0:$PORT app:app`;
  the reference `render.yaml` does not update the live service. Gunicorn also reads
  `backend/gunicorn.conf.py` (two sync workers), which needs no dashboard change.
- Static site build command (dashboard): `npm install && npm run build` (`render.yaml` and
  `netlify.toml` use `npm ci`; change the dashboard to match); publish dir `dist`. The
  `/api/*` → backend rewrite is a **dashboard** rule.
- The backend root `/` returns 404 (only `/api/...` routes exist). Render's deploy-time probe
  (`HEAD /`) also gets a 404, which is harmless. `GET /api` is the health check.
- PR Previews are **off** on both services.
- The Render deploy-log page can lag several minutes behind the actual deploy. Comparing the live
  asset file names (`curl <site> | grep assets/index-`) with the build output is a faster check.
- Rollback: revert the PR, or use the dashboard's **Rollback** on the previous deploy. The pipeline
  is stateless.

---

## Git Workflow

Clankers `standards/git.md` and `standards/github.md`, as in every repo: agents branch, commit,
push and open the PR as the natural next step of finished work, request its AI review themselves
(the best reviewer available, never the author), and handle the findings; a PR merges when Nick
asks (only Dependabot's dev-dependency patches auto-merge, see `.github/workflows/`).
esri-exporter facts:

- Issues go on the [Map Data Exporter board](https://github.com/users/nickmagruder/projects/3)
  (`gh project item-add 3 --owner nickmagruder --url <url>`).
- `main` is protected by a ruleset (PR required, `check` green and up to date); PRs squash-merge,
  and merging deploys both Render services (see Deployment).
- `AGENTS.md` and `CLAUDE.md` are **tracked, and this repo is public**: keep secrets and personal
  details out of them. `.claude/` stays gitignored. Deeper technical detail belongs in
  `ARCHITECTURE.md`, `TUTORIAL.md` and `README.md`.

---

## Memory

Clankers `global/AGENTS.md` "Memory": `memory/MEMORY.md` here, and `memory/local/` (gitignored) for
facts that mustn't be committed. Read both indexes at the start of a session (`CLAUDE.md` imports
them). Never keep memory in a tool's own store: don't save to or rely on Codex memories, Copilot
Memory, Claude Code's auto-memory folder or any other in-app memory or sidecar. When a tool offers
to remember something, write it to `memory/` instead.

---

## Versioning and changelog

Follows the clankers docs standard. Project specifics:

- The version is the `**Version:**` line near the top of `README.md`; `frontend/package.json`'s
  `0.1.0` isn't the project version and doesn't change. MINOR examples here: SQL
  generation, direct API fetch, bulk import. MAJOR: breaking changes to the API or pipeline behavior.
- The changelog is at the bottom of `README.md`, **newest first**, one `### YYYY-MM-DD — Title`
  heading per change.

---

## Phase 8: Build Data Ingestion Pipeline

### Phases 8.1–8.5 — Docs, generate_sql, API, frontend, hardening ✅

Done 2026-02-12 to 2026-02-24 (see the README changelog): `ARCHITECTURE.md` and `TUTORIAL.md`,
`generate_sql()` with unit tests, both SQL-generating endpoints, the mode and date-range UI on
TanStack Query v5, live end-to-end tests for both modes, the Render deploy, and the initial import.

### Phase 8.6 — Dependency Upgrades (Nov 2026) ✅

Done in v1.0.1–v1.0.7 (PRs #39, #42–#46, issue #38). See `DEPENDENCY_UPGRADE_PLAN.md`.

- [x] Restore test fixtures; patch/minor bumps; remove unused frontend packages; pin Werkzeug
- [x] Runtimes: Python 3.14.3 (`backend/.python-version`), Node 24 (Render dashboard)
- [x] ESLint 8 → 10 (fixed: lint previously couldn't run); `npm run lint` script added
- [x] Flask 3.1, Flask-Cors 6, gunicorn 27 (no code changes)
- [x] React 19 (no code changes; JS bundle 180 → 261 kB)
- [x] Tailwind 4 via `@tailwindcss/vite`. Two overrides in `global.css` keep the UI identical:
  Tailwind 3's `--font-sans` stack, and `padding: revert` on `::-webkit-datetime-edit-fields-wrapper`.
  Both overrides are gone since the derailleur restyle (v1.1.0), which styles with utility classes.
- [x] TypeScript 6.0 (pinned `~6.0`; typescript-eslint peer range is `<6.1.0`)
- [x] Vite 7 → 8 (Rolldown/Oxc; build ~0.1–0.4 s), plugin-react 6
- Deferred: **TypeScript 7** (typescript-eslint can't run on it yet; TS 7.0 has no programmatic API)
  and **Python 3.15** (released 2026-10-09; wait for a few point releases)
- Fixed along the way (v1.0.2): WSDOT endpoint moved, and stale `test_e2e.py` `"geom"` assertion

### Phase 9 — Iteration & Bugs (Ongoing)

- [ ] Add fallback "Paste / Upload" tab for manual input
- [ ] Show SQL preview (first 50 lines) before download (the record count now shows in the result
  panel after download)
- [ ] Add a root `/` route to the Flask backend. `https://esri-exporter.onrender.com/` currently
  returns 404, because only `/api/...` routes exist, and both the Render dashboard link and Render's
  deploy probe (`HEAD /`) hit it. Either redirect to `https://esri-exporter-web.onrender.com` or
  return a small status JSON. This is about 5 lines and must not touch `/api` routes or SQL
  generation. Ship it as the next PATCH.
- [x] Fix stale `frontend/index.html` metadata (`<meta name="description">`)
- [ ] Re-run the 2025 import (both modes). As of 2026-11-16, WSDOT returns 2,205 pedestrian
  crashes for 2025, vs 2,037 in the Feb 2026 backfill (late reports). The guarded upsert
  adds the new crashes and refreshes the existing same-mode rows.
  Records WSDOT later removes are never deleted by the pipeline.
- [x] Close issue #38. The deferred TypeScript 7 / Python 3.15 upgrades are tracked in #53.
- [ ] Remove leftover starter-kit and hosting files: `STARTHERE.md` (old "Python-React Starter
  Kit" readme), `netlify.toml`, `vercel.json` and the `.vercel` line in `.gitignore`. The app is
  hosted only on Render.

#### Phase 9.1 — Bulk Import

- [ ] Add "Bulk Import" mode: year range selector (e.g. 2015–2024)
- [ ] Backend loops through each year, concatenates all records, generates one `.sql` file
- [ ] Add progress indicator for multi-year fetches

---

## Initial Import ✅

The initial backfill (2015–2025 full years plus January 2026, pedestrians before bicyclists for
each period, 24 files) ran in Feb 2026. The generated files are kept in `data/imported/`. Since
then, only periodic refreshes are imported.

## Post-Import Steps (CrashMap)

After running the generated `.sql` against the Render database:

```sql
REFRESH MATERIALIZED VIEW filter_metadata;
REFRESH MATERIALIZED VIEW available_years;
```

These materialized views power CrashMap's filter dropdowns (counties, cities, years).
They must be refreshed manually after every import. See `TUTORIAL.md` for the full runbook.

---

## Important Constraints

- **Do NOT add a direct database connection** to the pipeline. Output is always a `.sql` file.
- **Do NOT modify `fix_malformed_json()`** — it is stable and tested. Build on top of it.
- **Always keep the guard on the upsert**: `ON CONFLICT ("ColliRptNum") DO UPDATE SET ...` with
  `WHERE crashdata."Mode" = EXCLUDED."Mode" OR EXCLUDED."Mode" = 'Pedestrian'`. Without it, a
  Bicyclist import would overwrite Pedestrian records.
- **Import order doesn't matter** — the guard enforces Pedestrian priority in the SQL. Do not add
  code that detects or depends on the order. The archived files in `data/imported/` predate the
  guard and use `DO NOTHING`: run Pedestrian first if you replay them, or regenerate them.
- **CrashMap column names are double-quoted PascalCase** in all SQL. Never use unquoted
  column names — PostgreSQL will lowercase them and the query will fail.
