---
applyTo: 'backend/app.py,backend/requirements.in,backend/requirements.txt,frontend/vite.config.ts,render.yaml,.github/workflows/**'
---

# Security-critical code

`backend/app.py` builds SQL that an operator runs against CrashMap's
production database and calls an external API on request. Review every
change here as a possible security regression.

- **SQL generation:** values reach the script only through `sql_str`
  (single quotes doubled), `sql_num` or the mapping helpers built on them. The script sets
  `standard_conforming_strings`, and text values with a NUL or an unpaired surrogate are
  rejected.
  `sql_num` accepts only numbers within the column's range.
  A new column or code path that formats a value straight into SQL is an
  injection bug, even though the source is WSDOT: the script runs with
  write access to production.
- **Input validation:** dates must be `YYYYMMDD` and `batch_size` an integer
  within a sane range before they reach the WSDOT request or the SQL. The
  fetch endpoint accepts only known modes. The upload endpoint accepts any
  single-line `mode` of at most 100 characters: it must reach rows only through `sql_str`, the `--`
  comment only without a newline or a NUL, and the download filename only as the
  `sql_filename` slug.
- **Outbound requests:** only the WSDOT endpoint, always with a timeout, a size cap and a
  total deadline; no user-controlled URL (no server-side request forgery).
- **Resource limits:** keep gunicorn's sync workers (`backend/gunicorn.conf.py`): its `--timeout`
  is what ends a request from a stalled client.
- **Errors:** error responses don't echo stack traces or environment
  details; production runs under gunicorn with Flask debug off.
- **Secrets:** none belong in this repo. The pipeline never connects to a
  database.
- **Workflows:** least-privilege `permissions`, actions pinned by commit SHA,
  `persist-credentials: false` on checkout.
