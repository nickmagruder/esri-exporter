#!/usr/bin/env python3
"""Unit tests for the JSON parsing, generate_sql() and the endpoints in app.py.

Run with pytest:
    pytest test_json_fixer.py -v

Or directly:
    python test_json_fixer.py
"""

import gzip
import io
import os
import json
import re
import runpy
import socket
import threading
import time
from unittest.mock import Mock, patch

import pytest
import requests
from werkzeug.datastructures import FileStorage
from werkzeug.test import encode_multipart
from app import (
    MAX_JSON_CONTAINERS,
    MAX_JSON_DEPTH,
    MAX_JSON_VALUES,
    InvalidRecordError,
    _read_wsdot_text,
    app,
    fix_malformed_json,
    generate_sql,
    parse_malformed_json,
)

SAMPLE_FILE = os.path.join(os.path.dirname(__file__), "seattle short.txt")


def _load_sample_records():
    """Parse sample WSDOT data through fix_malformed_json and return as list of dicts."""
    with open(SAMPLE_FILE, "r") as f:
        raw = f.read()
    return json.loads(fix_malformed_json(raw))


# ---------------------------------------------------------------------------
# Existing fix_malformed_json tests
# ---------------------------------------------------------------------------

def test_json_fixer():
    """Test the JSON fixer function with various malformed JSON examples"""

    print("Testing JSON Fixer Function\n")

    # Test 1: Double-encoded JSON (like the seattle.json case)
    double_encoded = '"[{\\"ColliRptNum\\": \\"3838031\\", \\"Jurisdiction\\": \\"City Street\\", \\"CityName\\": \\"Seattle\\"}]"'
    print("Test 1: Double-encoded JSON")
    print("Input:", double_encoded)
    try:
        result = fix_malformed_json(double_encoded)
        print("Output:")
        print(result)
        print()
    except Exception as e:
        print(f"Error: {e}\n")

    # Test 2: Simple malformed JSON with extra escaping
    malformed_simple = '{"name": "John", "city": "Seattle"}'
    print("Test 2: Simple JSON (should work as-is)")
    print("Input:", malformed_simple)
    try:
        result = fix_malformed_json(malformed_simple)
        print("Output:")
        print(result)
        print()
    except Exception as e:
        print(f"Error: {e}\n")

    # Test 3: JSON string that's been stringified
    stringified_json = '"{\\"name\\": \\"Alice\\", \\"age\\": 30}"'
    print("Test 3: Stringified JSON")
    print("Input:", stringified_json)
    try:
        result = fix_malformed_json(stringified_json)
        print("Output:")
        print(result)
        print()
    except Exception as e:
        print(f"Error: {e}\n")

    print("Testing complete!")


# ---------------------------------------------------------------------------
# generate_sql tests
# ---------------------------------------------------------------------------

def _wsdot(text):
    """A streamed WSDOT response with this body."""
    return Mock(status_code=200, encoding="utf-8", raw=Mock(read1=Mock(side_effect=[text.encode(), b""])))


def test_generate_sql_basic_mapping():
    """Output SQL maps WSDOT fields to CrashMap columns per the field mapping spec."""
    records = _load_sample_records()
    assert len(records) == 7, f"Expected 7 sample records, got {len(records)}"

    sql = generate_sql(records, mode="Bicyclist")

    # Header block
    assert "-- Mode: Bicyclist" in sql
    assert "-- Records: 7" in sql

    # Column list is present and double-quoted
    assert '"ColliRptNum"' in sql
    assert '"StateOrProvinceName"' in sql
    assert '"CrashDate"' in sql

    # geom is a generated column in the DB — must NOT appear in the INSERT
    assert '"geom"' not in sql
    assert "ST_SetSRID" not in sql

    # First record field values (ColliRptNum 3838031)
    assert "'3838031'" in sql
    assert "'City Street'" in sql           # Jurisdiction
    assert "'Washington'" in sql            # StateOrProvinceName hardcoded
    assert "'King'" in sql                  # CountyName
    assert "'Seattle'" in sql              # CityName
    assert "'2025-02-21T00:00:00'" in sql   # FullDate as-is
    assert "'2025-02-21'" in sql            # CrashDate (date portion only)
    assert "'11:06 AM'" in sql              # FullTime
    assert "'Suspected Minor Injury'" in sql  # MostSevereInjuryType
    assert "'Bicyclist'" in sql             # Mode from UI

    # Every inserted column, including the conflict key, participates in the upsert.
    for column in (
        "ColliRptNum",
        "Jurisdiction",
        "StateOrProvinceName",
        "RegionName",
        "CountyName",
        "CityName",
        "FullDate",
        "CrashDate",
        "FullTime",
        "MostSevereInjuryType",
        "AgeGroup",
        "InvolvedPersons",
        "Latitude",
        "Longitude",
        "Mode",
    ):
        assert f'"{column}" = EXCLUDED."{column}"' in sql

    assert 'ON CONFLICT ("ColliRptNum") DO UPDATE SET' in sql
    assert (
        'WHERE crashdata."Mode" = EXCLUDED."Mode"\n'
        "  OR EXCLUDED.\"Mode\" = 'Pedestrian';"
    ) in sql

    # Dropped columns must not appear anywhere
    assert "CrashStatePlaneX" not in sql
    assert "CrashStatePlaneY" not in sql


def test_generate_sql_null_coercion_region_placeholder():
    """RegionName containing only a bare apostrophe is coerced to NULL."""
    rec = {
        "ColliRptNum": "R001",
        "Jurisdiction": "City Street",
        "RegionName": "'",     # WSDOT placeholder — must become NULL
        "CountyName": "King",
        "CityName": "Seattle",
        "FullDate": "2025-01-01T00:00:00",
        "FullTime": "12:00 PM",
        "MostSevereInjuryType": "No Injury",
        "AgeGroup": "Adult",
        "InvolvedPersons": 1,
        "Latitude": 47.0,
        "Longitude": -122.0,
    }
    sql = generate_sql([rec], mode="Pedestrian")

    # NULL must appear (for RegionName)
    assert "NULL" in sql

    # The apostrophe placeholder must not be inserted as a quoted string ('''')
    assert "''''" not in sql


def test_generate_sql_null_coercion_city_placeholder():
    """CityName containing only a bare apostrophe is coerced to NULL (same as RegionName)."""
    rec = {
        "ColliRptNum": "C001",
        "Jurisdiction": "County Road",
        "RegionName": "Northwest",
        "CountyName": "Klickitat",
        "CityName": "'",           # WSDOT placeholder — must become NULL
        "FullDate": "2025-10-01T00:00:00",
        "FullTime": "2:00 PM",
        "MostSevereInjuryType": "Suspected Minor Injury",
        "AgeGroup": "Adult",
        "InvolvedPersons": 2,
        "Latitude": 45.7,
        "Longitude": -121.5,
    }
    sql = generate_sql([rec], mode="Bicyclist")

    # NULL must appear (for CityName)
    assert "NULL" in sql

    # The apostrophe placeholder must not be inserted as a quoted string ('''')
    assert "''''" not in sql


def test_generate_sql_null_coercion_age_group_empty():
    """Empty AgeGroup string is coerced to NULL."""
    rec = {
        "ColliRptNum": "A001",
        "Jurisdiction": "City Street",
        "RegionName": "Northwest",
        "CountyName": "King",
        "CityName": "Seattle",
        "FullDate": "2025-01-01T00:00:00",
        "FullTime": "12:00 PM",
        "MostSevereInjuryType": "No Injury",
        "AgeGroup": "",        # Empty string — must become NULL
        "InvolvedPersons": 1,
        "Latitude": 47.0,
        "Longitude": -122.0,
    }
    sql = generate_sql([rec], mode="Pedestrian")

    # NULL must appear (for AgeGroup)
    assert "NULL" in sql

    # An empty quoted string should not appear
    assert "''" not in sql


def test_generate_sql_string_escaping():
    """Single quotes inside string values are doubled for SQL safety."""
    rec = {
        "ColliRptNum": "E001",
        "Jurisdiction": "State's Road",   # apostrophe in Jurisdiction
        "RegionName": "O'Brien Region",   # apostrophe in RegionName
        "CountyName": "King",
        "CityName": "O'Brien",            # apostrophe in CityName
        "FullDate": "2025-06-15T00:00:00",
        "FullTime": "3:00 PM",
        "MostSevereInjuryType": "No Injury",
        "AgeGroup": "Adult",
        "InvolvedPersons": 2,
        "Latitude": 48.0,
        "Longitude": -121.0,
    }
    sql = generate_sql([rec], mode="Pedestrian")

    assert "'State''s Road'" in sql
    assert "'O''Brien Region'" in sql
    assert "'O''Brien'" in sql

    # Raw unescaped apostrophes must not appear inside quoted strings
    # (the only apostrophes should be the SQL delimiters or doubled pairs)
    assert "State's" not in sql
    assert "O'Brien'" not in sql or "'O''Brien'" in sql  # doubled form is present


def test_generate_sql_batch_splitting():
    """Records are split into multiple INSERT statements at the batch boundary."""
    records = _load_sample_records()  # 7 records
    sql = generate_sql(records, mode="Bicyclist", batch_size=3)

    # 7 records at batch_size=3 → batches of [3, 3, 1] → 3 INSERT statements
    assert sql.count("INSERT INTO crashdata") == 3
    assert sql.count('ON CONFLICT ("ColliRptNum") DO UPDATE SET') == 3

    # All 7 ColliRptNums must still appear
    for crn in ("3838031", "3887523", "3889408", "3898784", "3908245", "3919354", "3922496"):
        assert f"'{crn}'" in sql


def test_generate_sql_single_batch():
    """All records land in one INSERT when batch_size exceeds record count."""
    records = _load_sample_records()  # 7 records
    sql = generate_sql(records, mode="Pedestrian", batch_size=500)

    assert sql.count("INSERT INTO crashdata") == 1
    assert sql.count('ON CONFLICT ("ColliRptNum") DO UPDATE SET') == 1


def test_generate_sql_pedestrian_upsert_can_replace_existing_row():
    """A Pedestrian import can insert a row or replace an existing non-Pedestrian row."""
    rec = {"ColliRptNum": "PED001"}
    sql = generate_sql([rec], mode="Pedestrian")

    assert "'Pedestrian'" in sql
    assert (
        'WHERE crashdata."Mode" = EXCLUDED."Mode"\n'
        "  OR EXCLUDED.\"Mode\" = 'Pedestrian';"
    ) in sql


def test_generate_sql_bicyclist_upsert_preserves_existing_pedestrian():
    """A Bicyclist import only updates a conflict when the existing row is not Pedestrian."""
    rec = {"ColliRptNum": "BIC001"}
    sql = generate_sql([rec], mode="Bicyclist")

    assert "'Bicyclist'" in sql
    assert (
        'WHERE crashdata."Mode" = EXCLUDED."Mode"\n'
        "  OR EXCLUDED.\"Mode\" = 'Pedestrian';"
    ) in sql


def test_generate_sql_duplicate_rows_remain_in_output():
    """Duplicate rows remain emitted, but in separate statements to keep each upsert valid."""
    rec = {
        "ColliRptNum": "DUP001",
        "Jurisdiction": "City Street",
        "RegionName": "Northwest",
        "CountyName": "King",
        "CityName": "Seattle",
        "FullDate": "2025-03-01T00:00:00",
        "FullTime": "9:00 AM",
        "MostSevereInjuryType": "No Injury",
        "AgeGroup": "Adult",
        "InvolvedPersons": 1,
        "Latitude": 47.0,
        "Longitude": -122.0,
    }
    sql = generate_sql([rec, rec], mode="Pedestrian")

    # Both source rows are emitted in order, and split so PostgreSQL never updates
    # the same conflict target twice within one INSERT statement.
    assert sql.count("'DUP001'") == 2
    assert sql.count("INSERT INTO crashdata") == 2

    assert 'ON CONFLICT ("ColliRptNum") DO UPDATE SET' in sql


def test_generate_sql_cross_report_duplicate_guarded_upsert():
    """
    Cross-report duplicate: the same ColliRptNum can appear in both the Pedestrian
    and Bicyclist WSDOT reports for the same crash event. The guarded upsert lets a
    Pedestrian row replace a Bicyclist row and prevents the reverse.

    This test uses a real ColliRptNum from the seattle short.txt sample dataset and
    verifies that:
      - Both generated SQL blocks contain the same CRN
      - Both use the guarded DO UPDATE clause
      - Mode is stamped correctly and differs between the two batches
    """
    # Real CRN from the seattle short.txt sample — stands in for a cross-report
    # duplicate that would appear in both WSDOT pedestrian and bicyclist exports.
    known_crn = "3838031"

    shared_record = {
        "ColliRptNum": known_crn,
        "Jurisdiction": "City Street",
        "RegionName": "Northwest",
        "CountyName": "King",
        "CityName": "Seattle",
        "FullDate": "2025-02-21T00:00:00",
        "FullTime": "11:06 AM",
        "MostSevereInjuryType": "Suspected Minor Injury",
        "AgeGroup": "Adult",
        "InvolvedPersons": 1,
        "Latitude": 47.615677169795,
        "Longitude": -122.316864546986,
    }

    ped_sql = generate_sql([shared_record], mode="Pedestrian")
    bic_sql = generate_sql([shared_record], mode="Bicyclist")

    # Same CRN must appear in both SQL files
    assert f"'{known_crn}'" in ped_sql
    assert f"'{known_crn}'" in bic_sql

    # Both use the same guard: Pedestrian always wins; Bicyclist only updates Bicyclist.
    for sql in (ped_sql, bic_sql):
        assert 'ON CONFLICT ("ColliRptNum") DO UPDATE SET' in sql
        assert (
            'WHERE crashdata."Mode" = EXCLUDED."Mode"\n'
            "  OR EXCLUDED.\"Mode\" = 'Pedestrian';"
        ) in sql

    # Mode is stamped correctly and differs between the two batches
    assert f"'{known_crn}'," in ped_sql
    assert "'Pedestrian')" in ped_sql
    assert f"'{known_crn}'," in bic_sql
    assert "'Bicyclist')" in bic_sql


def test_fetch_reports_wsdot_timeout():
    exception = (
        "System.AggregateException: One or more errors occurred. ---> "
        "System.Data.SqlClient.SqlException: Execution Timeout Expired. "
        "private upstream details"
    )
    for body in (json.dumps(exception), exception):
        response = _wsdot(body)
        with patch("app.requests.get", return_value=response):
            result = app.test_client().post(
                "/api/fetch-and-generate-sql",
                json={"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"},
            )
        assert result.status_code == 504
        assert result.is_json
        assert "timed out" in result.json["error"]
        assert "retry" in result.json["error"].lower()
        assert "narrow" in result.json["error"].lower()
        assert "private upstream details" not in result.json["error"]


def test_fetch_rejects_invalid_wsdot_responses():
    for body in ("not JSON", '{"error": "upstream failure"}', '"unexpected"', "[1]", '[{"ColliRptNum": "1"}, 1]'):
        response = _wsdot(body)
        with patch("app.requests.get", return_value=response):
            result = app.test_client().post(
                "/api/fetch-and-generate-sql",
                json={"mode": "Bicyclist", "start_date": "20250101", "end_date": "20251231"},
            )
        assert result.status_code == 502
        assert result.is_json
        assert "WSDOT" in result.json["error"]
        assert "retry" in result.json["error"].lower()
        assert "Failed to parse JSON" not in result.json["error"]


def test_fetch_handles_request_timeout_and_valid_payloads():
    request_data = {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"}
    with patch("app.requests.get", side_effect=requests.exceptions.Timeout):
        result = app.test_client().post("/api/fetch-and-generate-sql", json=request_data)
    assert result.status_code == 504
    assert "timed out" in result.json["error"]
    assert "narrow" in result.json["error"].lower()

    for body in (json.dumps([{"ColliRptNum": "123"}]), json.dumps(json.dumps([{"ColliRptNum": "123"}])), "[]"):
        response = _wsdot(body)
        with patch("app.requests.get", return_value=response):
            result = app.test_client().post("/api/fetch-and-generate-sql", json=request_data)
        assert result.status_code == 200
        assert b"-- CrashMap Data Import" in result.data


@pytest.mark.parametrize("mode, slug", [("Pedestrian", "pedestrian"), ("Bicyclist", "bicyclist")])
def test_fetch_names_the_download_after_the_mode(mode, slug):
    result, _ = _post_fetch(mode=mode)
    assert result.status_code == 200
    header = result.headers["Content-Disposition"]
    assert re.fullmatch(rf'attachment; filename="crashmap_import_{slug}_[0-9]{{8}}\.sql"', header)


def test_fetch_request_errors_do_not_leak_details():
    request_data = {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"}
    secret = "https://remoteapps.wsdot.wa.gov/private-host-detail"

    with patch("app.requests.get", side_effect=requests.exceptions.ConnectionError(secret)):
        result = app.test_client().post("/api/fetch-and-generate-sql", json=request_data)
    assert result.status_code == 502
    assert result.json["error"] == "WSDOT API request failed. Please retry."
    assert secret not in result.get_data(as_text=True)

    response = Mock(status_code=503, text="")
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(secret, response=response)
    with patch("app.requests.get", return_value=response):
        result = app.test_client().post("/api/fetch-and-generate-sql", json=request_data)
    assert result.status_code == 502
    assert "HTTP 503" in result.json["error"]
    assert secret not in result.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Request validation tests
# ---------------------------------------------------------------------------

def _post_fetch(**overrides):
    """POST to the fetch endpoint with WSDOT mocked; returns (response, mock_get)."""
    body = {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231", **overrides}
    with patch("app.requests.get", return_value=_wsdot('[{"ColliRptNum": "1"}]')) as mock_get:
        result = app.test_client().post("/api/fetch-and-generate-sql", json=body)
    return result, mock_get


def _post_upload(batch_size=None, mode="Pedestrian", content=b'[{"ColliRptNum": "1"}, {"ColliRptNum": "2"}]'):
    """POST a file, by default with two records, to the upload endpoint."""
    form = {"mode": mode, "file": FileStorage(io.BytesIO(content), "data.txt")}
    if batch_size is not None:
        form["batch_size"] = batch_size
    # Encoded here because the test client leaves a temporary file open for a large form.
    boundary, body = encode_multipart(form)
    return app.test_client().post(
        "/api/generate-sql", data=body, content_type=f"multipart/form-data; boundary={boundary}"
    )


@pytest.mark.parametrize("endpoint", ["/api/fetch-and-generate-sql", "/api/fix-json"])
@pytest.mark.parametrize("body", ["[1]", "[]", '["malformed_json"]', '"x"', '"malformed_json"', "5", "0", "true", "false", "null"])
def test_json_endpoints_reject_non_object_bodies(endpoint, body):
    with patch("app.requests.get") as mock_get:
        result = app.test_client().post(endpoint, data=body, content_type="application/json")
    assert result.status_code == 400
    assert result.json["error"] == "Request body must be a JSON object"
    mock_get.assert_not_called()


@pytest.mark.parametrize("endpoint, field", [("/api/fetch-and-generate-sql", "mode"), ("/api/fix-json", "malformed_json")])
def test_json_endpoints_report_missing_field_for_empty_object(endpoint, field):
    result = app.test_client().post(endpoint, json={})
    assert result.status_code == 400
    assert "Missing" in result.json["error"]
    assert field in result.json["error"]


@pytest.mark.parametrize("value", [5, 0, 1.5, True, False, ["Pedestrian"], [], {"name": "Pedestrian"}, {}])
def test_fetch_rejects_non_string_mode(value):
    result, mock_get = _post_fetch(mode=value)
    assert result.status_code == 400
    assert result.json["error"] == "Invalid mode: expected a string"
    mock_get.assert_not_called()


@pytest.mark.parametrize("value", [None, "", "   "])
def test_fetch_reports_missing_mode(value):
    result, mock_get = _post_fetch(mode=value)
    assert result.status_code == 400
    assert result.json["error"] == "Missing required field: mode"
    mock_get.assert_not_called()


def test_fetch_rejects_newline_in_mode():
    result, mock_get = _post_fetch(mode="Pedestrian\nBicyclist")
    assert result.status_code == 400
    assert result.json["error"].startswith("Unrecognized mode")
    mock_get.assert_not_called()


def test_fetch_still_trims_mode():
    result, _ = _post_fetch(mode=" Bicyclist\n")
    assert result.status_code == 200
    assert "-- Mode: Bicyclist\n" in result.get_data(as_text=True)


@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
def test_upload_rejects_newline_in_mode(newline):
    result = _post_upload(mode=f"Pedestrian{newline}DROP TABLE crashdata;")
    assert result.status_code == 400
    assert result.json["error"] == "Invalid mode: must not contain a newline"


def test_upload_rejects_null_character_in_mode():
    result = _post_upload(mode="a\0b")
    assert result.status_code == 400
    assert result.json["error"] == "Invalid mode: must not contain a null character"


@pytest.mark.parametrize("value, mode", [("Pedestrian", "Pedestrian"), (" Bicyclist\r\n", "Bicyclist"), ("Motor Vehicle", "Motor Vehicle")])
def test_upload_accepts_single_line_modes(value, mode):
    result = _post_upload(mode=value)
    assert result.status_code == 200
    assert f"-- Mode: {mode}\n" in result.get_data(as_text=True)


@pytest.mark.parametrize(
    "mode, slug",
    [
        ("Pedestrian", "pedestrian"),
        ("Bicyclist", "bicyclist"),
        ("Motor Vehicle", "motor-vehicle"),
        ("a\x01b\x1bc\x7fd\te", "a-b-c-d-e"),
        ('x"; filename="evil.exe', "x-filename-evil-exe"),
        ("it's", "it-s"),
        ("../../etc/passwd", "etc-passwd"),
        ("..\\..\\windows", "windows"),
        ("Vélo", "v-lo"),
        ("Bicyclist \u2013 e\u2011bike", "bicyclist-e-bike"),
        ("歩行者", "other"),
        ("\U0001f6b2", "other"),
        ("a\u2028b\u0085c", "a-b-c"),
        ("---", "other"),
        ('"', "other"),
        ("a" * 100, "a" * 50),
        ("a" * 49 + " b", "a" * 49),
    ],
)
def test_upload_mode_becomes_a_safe_filename(mode, slug):
    result = _post_upload(mode=mode)
    assert result.status_code == 200
    header = result.headers["Content-Disposition"]
    assert re.fullmatch(rf'attachment; filename="crashmap_import_{slug}_[0-9]{{8}}\.sql"', header)
    # Only the filename is a slug: the SQL keeps the mode as sent.
    sql = result.get_data(as_text=True)
    assert f"-- Mode: {mode}\n" in sql
    assert sql.count("'" + mode.replace("'", "''") + "')") == 2


def test_upload_limits_the_mode_length():
    # Spaces around the mode are trimmed before it is measured.
    for mode in ["m" * 100, " " + "m" * 100 + " "]:
        assert _post_upload(mode=mode).status_code == 200
    result = _post_upload(mode="m" * 101)
    assert result.status_code == 400
    assert result.json == {"error": "Invalid mode: must be 100 characters or fewer"}


@pytest.mark.parametrize("mode", ["", "   ", "\r\n"])
def test_upload_reports_missing_mode(mode):
    result = _post_upload(mode=mode)
    assert result.status_code == 400
    assert result.json["error"] == "Missing required field: mode"


@pytest.mark.parametrize("endpoint", ["/api/fetch-and-generate-sql", "/api/fix-json"])
@pytest.mark.parametrize("body", ["", "{", "not json", '{"malformed_json": }', b"\xff\xfe"])
def test_json_endpoints_reject_invalid_json(endpoint, body):
    with patch("app.requests.get") as mock_get:
        result = app.test_client().post(endpoint, data=body, content_type="application/json")
    assert result.status_code == 400
    assert result.json == {"error": "Request body must be valid JSON"}
    mock_get.assert_not_called()


@pytest.mark.parametrize(
    "endpoint, body",
    [
        ("/api/fetch-and-generate-sql", '{"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"}'),
        ("/api/fix-json", '{"malformed_json": "[1]"}'),
    ],
)
@pytest.mark.parametrize("content_type", [None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data"])
def test_json_endpoints_reject_wrong_content_type(endpoint, body, content_type):
    with patch("app.requests.get") as mock_get:
        result = app.test_client().post(endpoint, data=body, content_type=content_type)
    assert result.status_code == 415
    assert result.json == {"error": "Content-Type must be application/json"}
    mock_get.assert_not_called()


@pytest.mark.parametrize("content_type", ["application/json", "application/json; charset=utf-8", "application/vnd.api+json"])
def test_fix_json_accepts_json_content_types(content_type):
    result = app.test_client().post("/api/fix-json", data='{"malformed_json": "[1]"}', content_type=content_type)
    assert result.status_code == 200
    assert json.loads(result.json["fixed_json"]) == [1]


def test_fix_json_rejects_deeply_nested_json():
    result = app.test_client().post("/api/fix-json", data="[" * 200_000, content_type="application/json")
    assert result.status_code == 400
    assert result.json["error"] == "JSON is over the limit of 10 levels, 100000 lists and objects or 1000000 values"


def test_fix_json_unexpected_errors_do_not_leak_details():
    with patch("app.fix_malformed_json", side_effect=RuntimeError("private detail")):
        result = app.test_client().post("/api/fix-json", json={"malformed_json": "[1]"})
    assert result.status_code == 500
    assert result.json["error"] == "Unexpected error"


@pytest.mark.parametrize(
    "malformed_json",
    ["9" * 5_000, '[{"ColliRptNum": ' + "9" * 5_000 + "}]"],
    ids=["integer over Python's digit limit", "over-long integer in a record"],
)
def test_fix_json_hides_interpreter_errors(malformed_json):
    result = app.test_client().post("/api/fix-json", json={"malformed_json": malformed_json})
    assert result.status_code == 400
    assert result.json["error"] == "'malformed_json' could not be processed"


def test_fix_json_still_reports_unfixable_input():
    result = app.test_client().post("/api/fix-json", json={"malformed_json": "{nope"})
    assert result.status_code == 400
    assert result.json["error"] == (
        "Unable to parse JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
    )


@pytest.mark.parametrize(
    "content",
    [b"9" * 5_000, b'[{"ColliRptNum": ' + b"9" * 5_000 + b"}]"],
    ids=["integer over Python's digit limit", "over-long integer in a record"],
)
def test_upload_hides_interpreter_errors(content):
    result = _post_upload(content=content)
    assert result.status_code == 400
    assert result.json["error"] == "Failed to parse JSON: the file could not be processed"


def test_upload_hides_unexpected_parsing_errors():
    with patch("app.json.loads", side_effect=ValueError("private detail")):
        result = _post_upload()
    assert result.status_code == 400
    assert result.json["error"] == "Failed to parse JSON: the file could not be processed"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_upload_accepts_utf8_with_or_without_bom(encoding):
    content = '[{"ColliRptNum": "123", "CityName": "Montréal"}]'.encode(encoding)
    result = _post_upload(content=content)
    assert result.status_code == 200
    assert "'Montréal'" in result.get_data(as_text=True)


def _nested(levels):
    """JSON text with this many levels: a list holding one record whose value is nested lists."""
    return '[{"CityName": ' + "[" * (levels - 2) + "]" * (levels - 2) + "}]"


TOO_DEEP = pytest.mark.parametrize(
    "text",
    [_nested(11), json.dumps(_nested(11)), _nested(900), _nested(90_000), json.dumps(_nested(90_000)), '{"a":' * 11 + "1" + "}" * 11],
    ids=["one over", "one over, double-encoded", "900 levels", "90,000 levels", "90,000 levels, double-encoded", "objects"],
)


@TOO_DEEP
def test_upload_rejects_json_nested_too_deeply(text):
    result = _post_upload(content=text.encode())
    assert result.status_code == 400
    assert result.json["error"] == "Failed to parse JSON: over the limit of 10 levels, 100000 lists and objects or 1000000 values"


@TOO_DEEP
def test_fix_json_rejects_malformed_json_nested_too_deeply(text):
    with patch("app.fix_malformed_json") as spy:
        result = app.test_client().post("/api/fix-json", json={"malformed_json": text})
    assert result.status_code == 400
    assert result.json["error"] == "JSON is over the limit of 10 levels, 100000 lists and objects or 1000000 values"
    spy.assert_not_called()


MANY = "[" + "{}," * (MAX_JSON_CONTAINERS - 1) + "{}]"


@pytest.mark.parametrize(
    "text",
    [MANY, json.dumps(MANY), '""' + "\\u005b" * (MAX_JSON_CONTAINERS + 1) + '""'],
    ids=["one over", "one over, double-encoded", "escaped brackets"],
)
def test_too_many_lists_and_objects_are_rejected(text):
    message = "over the limit of 10 levels, 100000 lists and objects or 1000000 values"
    result = _post_upload(content=text.encode())
    assert result.status_code == 400
    assert result.json["error"] == f"Failed to parse JSON: {message}"
    result = app.test_client().post("/api/fix-json", json={"malformed_json": text})
    assert result.status_code == 400
    assert result.json["error"] == f"JSON is {message}"


def test_lists_and_objects_at_the_limit_are_accepted():
    text = "[" + "{}," * (MAX_JSON_CONTAINERS - 2) + "{}]"
    assert len(parse_malformed_json(text)) == MAX_JSON_CONTAINERS - 1
    assert app.test_client().post("/api/fix-json", json={"malformed_json": text}).status_code == 200


VALID_BODIES = {
    "/api/fix-json": {"malformed_json": "[1]"},
    "/api/fetch-and-generate-sql": {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20250131"},
}


@pytest.mark.parametrize("endpoint", VALID_BODIES)
@pytest.mark.parametrize(
    "extra",
    [
        "[" + "[]," * (MAX_JSON_CONTAINERS - 1) + "[]]",
        "[" + "{}," * (MAX_JSON_CONTAINERS - 1) + "{}]",
        "[" * 10 + "]" * 10,
        "[" * 90_000 + "]" * 90_000,
    ],
    ids=["one list over", "one object over", "one level over", "90,000 levels"],
)
def test_limits_apply_to_the_whole_request_body(endpoint, extra):
    body = json.dumps(VALID_BODIES[endpoint])[:-1] + ', "extra": ' + extra + "}"
    with patch("app.requests.get") as mock_get:
        result = app.test_client().post(endpoint, data=body, content_type="application/json")
    assert result.status_code == 400
    assert result.json["error"] == "JSON is over the limit of 10 levels, 100000 lists and objects or 1000000 values"
    mock_get.assert_not_called()


@pytest.mark.parametrize("endpoint", VALID_BODIES)
def test_chunked_request_bodies_are_limited(endpoint):
    def post(size):
        # As a chunked request reaches the app: no Content-Length, and the server ends the stream.
        return app.test_client().post(
            endpoint,
            input_stream=io.BytesIO(json.dumps(VALID_BODIES[endpoint]).encode().ljust(size)),
            content_type="application/json",
            headers={"Transfer-Encoding": "chunked"},
            environ_overrides={"wsgi.input_terminated": True},
        )

    with patch("app.requests.get", return_value=_wsdot("[]")) as mock_get:
        assert post(3_999_999).status_code == 200
        mock_get.reset_mock()
        result = post(4_000_001)
    assert result.status_code == 413
    assert result.json["error"] == "Request is too large"
    mock_get.assert_not_called()


def test_nesting_at_the_limit_is_accepted():
    text = _nested(MAX_JSON_DEPTH)
    assert _post_upload(content=text.encode()).status_code == 200
    result = app.test_client().post("/api/fix-json", json={"malformed_json": text})
    assert result.status_code == 200
    assert json.loads(result.json["fixed_json"]) == json.loads(text)


def test_fetch_rejects_wsdot_response_nested_too_deeply():
    with patch("app.requests.get", return_value=_wsdot(_nested(11))):
        result = app.test_client().post(
            "/api/fetch-and-generate-sql",
            json={"mode": "Pedestrian", "start_date": "20250101", "end_date": "20250131"},
        )
    assert result.status_code == 502
    assert result.json["error"] == "WSDOT returned an invalid response. Please retry or narrow the date range."


def test_sql_endpoints_do_not_build_the_indented_json():
    with patch("app.fix_malformed_json") as spy:
        assert _post_upload().status_code == 200
        assert _post_fetch()[0].status_code == 200
    spy.assert_not_called()


@pytest.mark.parametrize(
    "text",
    [
        '[{"a": "it\'s"}]',
        ' [1] ',
        json.dumps('[{"a": "x"}]'),
        json.dumps(json.dumps('[{"a": "x"}]')),
        '"[{\\"a\\": \\"x\\"}]"',
        '"' + json.dumps('[{"a": "x"}]') + '"',
        r'"[{\"a\": \"say \\\"hi\\\" C:\\\\dir\"}]"',
        '"plain"',
        '""',
        '"',
        "",
        "{nope",
        '"{nope"',
        "[NaN, 1e400, 1.10]",
        '["\\ud800"]',
        "null",
        "5",
    ],
)
def test_parse_malformed_json_agrees_with_fix_malformed_json(text):
    def outcome(function):
        try:
            return function(text)
        except ValueError as e:
            return str(e), type(e.__cause__)

    def fixed(value):
        return json.loads(fix_malformed_json(value))

    # repr, because NaN is not equal to itself.
    assert repr(outcome(parse_malformed_json)) == repr(outcome(fixed))


def test_parse_malformed_json_agrees_on_the_sample_file():
    with open(SAMPLE_FILE, encoding="utf-8") as f:
        raw = f.read()
    assert parse_malformed_json(raw) == json.loads(fix_malformed_json(raw))


def _post_fix_json_of_size(size):
    body = b'{"malformed_json": "[1]"}'
    return app.test_client().post("/api/fix-json", data=body.ljust(size), content_type="application/json")


def test_fix_json_limits_the_request_size():
    assert _post_fix_json_of_size(4_000_000).status_code == 200
    result = _post_fix_json_of_size(4_000_001)
    assert result.status_code == 413
    assert result.json["error"] == "Request is too large"


def test_upload_limits_the_request_size():
    assert _post_upload(content=b"[]".ljust(15_900_000)).status_code == 200
    result = _post_upload(content=b"[]".ljust(16_000_000))
    assert result.status_code == 413
    assert result.json["error"] == "Request is too large"


def test_fetch_limits_the_request_size():
    result = app.test_client().post(
        "/api/fetch-and-generate-sql", data=b"{}".ljust(4_000_001), content_type="application/json"
    )
    assert result.status_code == 413
    assert result.json["error"] == "Request is too large"


@pytest.mark.parametrize("content", [b"\xff\xfe[]", b'[{"CityName": "\xe9"}]'], ids=["UTF-16 BOM", "Latin-1"])
def test_upload_rejects_non_utf8_file(content):
    result = _post_upload(content=content)
    assert result.status_code == 400
    assert result.json["error"] == "Failed to read file: expected UTF-8 text"


@pytest.mark.parametrize(
    "content, message",
    [
        (b"", "Unable to parse JSON: Expecting value: line 1 column 1 (char 0)"),
        (b"{nope", "Unable to parse JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        (b'{"ColliRptNum": "1"}', "expected a list of records"),
    ],
    ids=["empty", "syntax error", "not a list"],
)
def test_upload_still_reports_unusable_json(content, message):
    result = _post_upload(content=content)
    assert result.status_code == 400
    assert result.json["error"] == f"Failed to parse JSON: {message}"


@pytest.mark.parametrize(
    "content",
    [
        b"[1]",
        b"[null]",
        b'["a"]',
        b"[[]]",
        b'[{"ColliRptNum": "1"}, 2]',
        b'[null, {"ColliRptNum": "1"}]',
        json.dumps('[{"ColliRptNum": "1"}, null]').encode(),
    ],
    ids=["number", "null", "string", "list", "good then bad", "bad then good", "double-encoded mix"],
)
def test_upload_rejects_records_that_are_not_objects(content):
    result = _post_upload(content=content)
    assert result.status_code == 400
    assert result.json["error"] == "Failed to parse JSON: expected every record to be an object"


@pytest.mark.parametrize("field", ["start_date", "end_date"])
@pytest.mark.parametrize(
    "value",
    [
        "2025-01-01",
        "2025011",
        "202501011",
        "2025 1 1",
        "abcdefgh",
        "20251301",
        "20250230",
        "20250229",
        "00000101",
        "２０２５０１０１",
        20250101,
    ],
)
def test_fetch_rejects_invalid_dates(field, value):
    result, mock_get = _post_fetch(**{field: value})
    assert result.status_code == 400
    assert result.json["error"] == f"Invalid {field}: expected a real date in YYYYMMDD format"
    mock_get.assert_not_called()


@pytest.mark.parametrize("field", ["start_date", "end_date"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_fetch_reports_missing_dates(field, value):
    result, mock_get = _post_fetch(**{field: value})
    assert result.status_code == 400
    assert result.json["error"] == f"Missing required field: {field}"
    mock_get.assert_not_called()


@pytest.mark.parametrize("start, end, status", [
    ("20150101", "20251231", 200),
    ("20150101", "20260101", 200),
    ("20150101", "20260102", 400),
    ("20160229", "20270228", 200),
    ("20160229", "20270301", 400),
    ("00010101", "99991231", 400),
])
def test_fetch_limits_the_date_range(start, end, status):
    result, mock_get = _post_fetch(start_date=start, end_date=end)
    assert result.status_code == status
    assert mock_get.called == (status == 200)
    if status == 400:
        assert result.json == {"error": "Date range must be 11 years or less"}


def test_fetch_stops_reading_a_response_over_the_size_limit():
    response = _wsdot("")
    chunks = iter([b" " * 1_000_000] * 20)
    response.raw.read1 = Mock(side_effect=chunks)
    with patch("app.requests.get", return_value=response) as mock_get:
        result = app.test_client().post(
            "/api/fetch-and-generate-sql",
            json={"mode": "Pedestrian", "start_date": "20250101", "end_date": "20250131"},
        )
    assert result.status_code == 502
    assert result.json == {"error": "WSDOT response is too large. Narrow the date range."}
    assert mock_get.call_args.kwargs["stream"] is True
    assert len(list(chunks)) == 3
    response.close.assert_called_once()


def test_fetch_stops_reading_after_the_deadline():
    response = _wsdot("[]")
    with patch("app.requests.get", return_value=response):
        with patch("app.time.monotonic", side_effect=[0, 101]):
            result = app.test_client().post(
                "/api/fetch-and-generate-sql",
                json={"mode": "Pedestrian", "start_date": "20250101", "end_date": "20250131"},
            )
    assert result.status_code == 504
    response.close.assert_called_once()


def test_too_many_values_are_rejected():
    text = "[[" + "1," * (MAX_JSON_VALUES + 1) + "1]]"
    with pytest.raises(ValueError, match="1000000 values"):
        parse_malformed_json(text)


@pytest.mark.parametrize("field", ["ColliRptNum", "Jurisdiction", "CityName", "FullDate", "AgeGroup"])
@pytest.mark.parametrize("value", ["a\0b", "a\ud800b", ["x"], {}], ids=["null", "surrogate", "list", "object"])
def test_upload_rejects_unstorable_text(field, value):
    records = [{"ColliRptNum": "1"}, {"ColliRptNum": "2", field: value}]
    result = _post_upload(content=json.dumps(records).encode())
    assert result.status_code == 400
    assert result.json == {"error": f"Invalid {field} in record 2"}


def test_sql_sets_how_backslashes_are_read_before_inserting():
    sql = generate_sql([{"ColliRptNum": "a\\"}], "Pedestrian")
    assert sql.index("SET standard_conforming_strings = on;") < sql.index("INSERT INTO")
    assert "'a\\'" in sql


def test_gunicorn_runs_two_sync_workers():
    config = runpy.run_path(os.path.join(os.path.dirname(__file__), "gunicorn.conf.py"))
    assert config["workers"] == 2
    assert "worker_class" not in config


def _serve_once(headers, pieces, pause):
    """Answer one HTTP request on localhost, sending the body a piece at a time; returns the URL."""
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(10)

    def serve():
        with server, server.accept()[0] as client:
            client.recv(65536)
            try:
                client.sendall(f"HTTP/1.1 200 OK\r\nConnection: close\r\n{headers}\r\n".encode())
                for piece in pieces:
                    client.sendall(piece)
                    time.sleep(pause)
            except OSError:
                pass  # The reader gave up.

    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{server.getsockname()[1]}/"


def test_deadline_applies_to_a_slowly_trickled_response():
    url = _serve_once("Content-Length: 100\r\n", [b" "] * 100, 0.1)
    started = time.monotonic()
    with requests.get(url, timeout=5, stream=True) as response:
        with pytest.raises(requests.exceptions.Timeout):
            _read_wsdot_text(response, started + 0.5)
    assert time.monotonic() - started < 4


def test_a_compressed_response_is_read_whole():
    text = json.dumps([{"ColliRptNum": str(n)} for n in range(20_000)])
    body = gzip.compress(text.encode())
    pieces = [body[i:i + 1000] for i in range(0, len(body), 1000)]
    url = _serve_once(f"Content-Encoding: gzip\r\nContent-Length: {len(body)}\r\n", pieces, 0)
    with requests.get(url, timeout=5, stream=True) as response:
        assert _read_wsdot_text(response, time.monotonic() + 30) == text


def test_a_truncated_response_is_a_connection_error():
    url = _serve_once("Content-Length: 100\r\n", [b"[]"], 0)
    with requests.get(url, timeout=5, stream=True) as response:
        with pytest.raises(requests.exceptions.ConnectionError):
            _read_wsdot_text(response, time.monotonic() + 30)


def test_fetch_rejects_start_after_end():
    result, mock_get = _post_fetch(start_date="20250102", end_date="20250101")
    assert result.status_code == 400
    assert result.json["error"] == "start_date must not be after end_date"
    mock_get.assert_not_called()


@pytest.mark.parametrize("start, end", [("20250101", "20250101"), ("20240229", "20240301")])
def test_fetch_accepts_boundary_dates(start, end):
    result, mock_get = _post_fetch(start_date=start, end_date=end)
    assert result.status_code == 200
    params = mock_get.call_args.kwargs["params"]
    assert (params["reportStartDate"], params["reportEndDate"]) == (start, end)


@pytest.mark.parametrize("value", [0, -1, 5001, 2.5, 500.0, True, "0", "-1", "5001", "abc", "1.5", "1_000", "9" * 5000, [500]])
def test_fetch_rejects_invalid_batch_size(value):
    result, mock_get = _post_fetch(batch_size=value)
    assert result.status_code == 400
    assert result.json["error"] == "Invalid batch_size: expected a whole number from 1 to 5000"
    mock_get.assert_not_called()


@pytest.mark.parametrize("value, parsed", [(None, 500), ("", 500), (1, 1), (5000, 5000), ("1", 1), ("5000", 5000)])
def test_fetch_accepts_batch_size_boundaries_and_default(value, parsed):
    with patch("app.generate_sql", wraps=generate_sql) as spy:
        result, _ = _post_fetch(batch_size=value)
    assert result.status_code == 200
    assert spy.call_args.args[2] == parsed


@pytest.mark.parametrize("value", ["0", "-1", "5001", "abc", "2.5"])
def test_upload_rejects_invalid_batch_size(value):
    result = _post_upload(value)
    assert result.status_code == 400
    assert result.json["error"] == "Invalid batch_size: expected a whole number from 1 to 5000"


@pytest.mark.parametrize("value, parsed, statements", [(None, 500, 1), ("", 500, 1), ("1", 1, 2), ("5000", 5000, 1)])
def test_upload_accepts_batch_size_boundaries_and_default(value, parsed, statements):
    with patch("app.generate_sql", wraps=generate_sql) as spy:
        result = _post_upload(value)
    assert result.status_code == 200
    assert spy.call_args.args[2] == parsed
    assert result.get_data(as_text=True).count("INSERT INTO crashdata") == statements


BAD_NUMBERS = [
    *[
        ("Latitude", value)
        for value in ["n/a", "47.6", "", True, [1], {"a": 1}, float("nan"), float("inf"), 10**400, 90.1, -90.1]
    ],
    *[("Longitude", value) for value in ["n/a", 180.1, -180.1]],
    *[("InvolvedPersons", value) for value in ["4", 2.0, False, -1, 32768]],
]


@pytest.mark.parametrize("field, value", BAD_NUMBERS)
def test_upload_rejects_invalid_numbers(field, value):
    records = [{"ColliRptNum": "1"}, {"ColliRptNum": "2", field: value}]
    result = _post_upload(batch_size="1", content=json.dumps(records).encode())
    assert result.status_code == 400
    assert result.json == {"error": f"Invalid {field} in record 2"}


def test_fetch_rejects_invalid_numbers(caplog):
    body = {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"}
    wsdot = _wsdot('[{"ColliRptNum": "1"}, {"ColliRptNum": "2", "Latitude": "bad-value"}]')
    with patch("app.requests.get", return_value=wsdot):
        result = app.test_client().post("/api/fetch-and-generate-sql", json=body)
    assert result.status_code == 502
    assert result.json == {"error": "Invalid Latitude in record 2 from WSDOT. Narrow the date range to leave it out."}
    assert "Invalid Latitude in record 2" in caplog.text
    assert "bad-value" not in caplog.text


def _invalid_record_with_other_text():
    """An InvalidRecordError whose own text must not reach the caller."""
    error = InvalidRecordError("Latitude", 2)
    error.args = ("internal detail",)
    return error


def test_upload_does_not_return_the_exception_text():
    with patch("app.generate_sql", side_effect=_invalid_record_with_other_text()):
        result = _post_upload(None)
    assert result.status_code == 400
    assert result.json == {"error": "Invalid Latitude in record 2"}


def test_fetch_does_not_return_the_exception_text():
    body = {"mode": "Pedestrian", "start_date": "20250101", "end_date": "20251231"}
    with patch("app.requests.get", return_value=_wsdot("[]")):
        with patch("app.generate_sql", side_effect=_invalid_record_with_other_text()):
            result = app.test_client().post("/api/fetch-and-generate-sql", json=body)
    assert result.status_code == 502
    assert result.json == {"error": "Invalid Latitude in record 2 from WSDOT. Narrow the date range to leave it out."}


@pytest.mark.parametrize(
    "field, value, literal",
    [
        ("Latitude", None, "NULL"),
        ("Latitude", 47, "47"),
        ("Latitude", 90, "90"),
        ("Latitude", -90, "-90"),
        ("Longitude", 180, "180"),
        ("Longitude", -180, "-180"),
        ("InvolvedPersons", 0, "0"),
        ("InvolvedPersons", 32767, "32767"),
    ],
)
def test_valid_numbers_are_written_unchanged(field, value, literal):
    record = {"ColliRptNum": "1", "InvolvedPersons": 1, "Latitude": 1.5, "Longitude": 2.5, field: value}
    expected = {"InvolvedPersons": "1", "Latitude": "1.5", "Longitude": "2.5", field: literal}
    row = f"{expected['InvolvedPersons']}, {expected['Latitude']}, {expected['Longitude']}, 'Pedestrian')"
    assert row in generate_sql([record], "Pedestrian")


# ---------------------------------------------------------------------------
# Entry point for direct execution
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        test_json_fixer,
        test_generate_sql_basic_mapping,
        test_generate_sql_null_coercion_region_placeholder,
        test_generate_sql_null_coercion_city_placeholder,
        test_generate_sql_null_coercion_age_group_empty,
        test_generate_sql_string_escaping,
        test_generate_sql_batch_splitting,
        test_generate_sql_single_batch,
        test_generate_sql_pedestrian_upsert_can_replace_existing_row,
        test_generate_sql_bicyclist_upsert_preserves_existing_pedestrian,
        test_generate_sql_duplicate_rows_remain_in_output,
        test_generate_sql_cross_report_duplicate_guarded_upsert,
    ]

    passed = 0
    failed = 0
    for test_fn in tests:
        try:
            test_fn()
            print(f"PASS  {test_fn.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"FAIL  {test_fn.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"ERROR {test_fn.__name__}: {e}")
            failed += 1

    print(f"\n{passed} passed, {failed} failed")


@pytest.mark.parametrize("value", [None, "", "0123456789abcdef0123456789abcdef01234567"])
def test_api_reports_its_commit_only_when_render_sets_it(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    else:
        monkeypatch.setenv("RENDER_GIT_COMMIT", value)
    result = app.test_client().get("/api")
    assert result.status_code == 200
    assert result.get_json().get("commit") == (value or None)
    assert ("commit" in result.get_json()) == bool(value)
