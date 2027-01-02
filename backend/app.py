try:
    from flask import Flask, jsonify, request
    from flask_cors import CORS
    from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, UnsupportedMediaType
    import requests
    import urllib3

    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False
    print("Flask not available. Install with: pip install flask flask-cors requests")

import json
import os
import re
import time
from datetime import datetime, timezone

def fix_malformed_json(malformed_json_string):
    """
    Converts malformed/double-encoded JSON string to properly formatted JSON string.

    This function handles common JSON malformation issues:
    - Double-encoded JSON (JSON stored as a string within JSON)
    - Extra quote wrapping around JSON
    - Excessive escaping of quotes
    - Multiple layers of quote wrapping

    Args:
        malformed_json_string (str): The malformed JSON string with excessive escaping

    Returns:
        str: Properly formatted JSON string with 2-space indentation

    Raises:
        ValueError: If the JSON cannot be parsed or fixed
    """
    try:
        original_string = malformed_json_string.strip()
        
        # Handle multiple layers of quote wrapping
        # Keep removing outer quotes and unescaping until we get valid JSON
        current_string = original_string
        max_iterations = 5  # Prevent infinite loops
        
        for _ in range(max_iterations):
            # Handle case where JSON is wrapped in extra quotes
            if current_string.startswith('"') and current_string.endswith('"'):
                # Remove outer quotes and unescape
                current_string = current_string[1:-1].replace('\\"', '"').replace('\\\\', '\\')
            
            # Try to parse the current string
            try:
                # First parsing attempt
                first_parse = json.loads(current_string)
                
                # If first parse returns a string, parse again (double-encoded)
                if isinstance(first_parse, str):
                    data = json.loads(first_parse)
                else:
                    data = first_parse
                
                # If we get here, parsing succeeded
                break
                    
            except json.JSONDecodeError:
                # If parsing failed and we haven't modified the string, try direct parsing
                if current_string == original_string:
                    # Try direct parsing as last resort
                    data = json.loads(current_string)
                    break
                else:
                    # Continue the loop to try further unwrapping
                    continue
        else:
            # If we exhausted all iterations, try one final direct parse
            data = json.loads(current_string)

        # Return properly formatted JSON string
        return json.dumps(data, indent=2, ensure_ascii=False)

    except json.JSONDecodeError as e:
        raise ValueError(f"Unable to parse JSON: {str(e)}") from e
    except Exception as e:
        raise ValueError(f"Error processing JSON: {str(e)}") from e


# WSDOT responses are a list of flat objects: two levels.
MAX_JSON_DEPTH = 10
# One object per record: about 22,400 for all pedestrian records from 2015 to 2025.
MAX_JSON_CONTAINERS = 100_000
# Numbers, strings and other single values take memory too. Counted by their commas: about 15 per record.
MAX_JSON_VALUES = 1_000_000
_JSON_LIMIT_ERROR = (
    f"over the limit of {MAX_JSON_DEPTH} levels, {MAX_JSON_CONTAINERS} lists and objects or {MAX_JSON_VALUES} values"
)


class JsonLimitError(ValueError):
    """The JSON is over MAX_JSON_DEPTH, MAX_JSON_CONTAINERS or MAX_JSON_VALUES."""


def _is_too_deep(data):
    """Return whether parsed JSON has more than MAX_JSON_DEPTH levels of lists and objects."""
    level = [data]
    for _ in range(MAX_JSON_DEPTH):
        level = [
            child
            for parent in level
            if isinstance(parent, (dict, list))
            for child in (parent.values() if isinstance(parent, dict) else parent)
            if isinstance(child, (dict, list))
        ]
    return bool(level)


def parse_malformed_json(malformed_json_string):
    """
    Parse malformed/double-encoded JSON and check its limits.

    Reads the same input as fix_malformed_json() but returns the data, without building indented text
    that can be many times larger than the input.

    Raises:
        JsonLimitError: If the JSON is over MAX_JSON_DEPTH or MAX_JSON_CONTAINERS
        ValueError: If the JSON cannot be parsed; the cause is the original exception
    """
    try:
        data = _unwrap_json(malformed_json_string.strip())
    except JsonLimitError:
        raise
    except RecursionError as e:
        raise JsonLimitError(_JSON_LIMIT_ERROR) from e
    except json.JSONDecodeError as e:
        raise ValueError(f"Unable to parse JSON: {str(e)}") from e
    except Exception as e:
        raise ValueError(f"Error processing JSON: {str(e)}") from e
    if _is_too_deep(data):
        raise JsonLimitError(_JSON_LIMIT_ERROR)
    return data


def _load_json(text):
    """Parse text, unless it has too many brackets or commas. Counts first: parsed data takes many times the space."""
    if text.count("[") + text.count("{") > MAX_JSON_CONTAINERS or text.count(",") > MAX_JSON_VALUES:
        raise JsonLimitError(_JSON_LIMIT_ERROR)
    return json.loads(text)


def read_request_json():
    """
    Return the JSON body of the current request, checking the same limits as parse_malformed_json().

    Raises:
        JsonLimitError: If the body is over MAX_JSON_DEPTH or MAX_JSON_CONTAINERS
        RequestEntityTooLarge, BadRequest, UnsupportedMediaType: As Flask's request.get_json() does
    """
    if request.is_json:
        body = request.get_data()
        # A chunked body has no length to check up front, and Werkzeug cuts it off at the limit without an error.
        if request.content_length is None and len(body) >= request.max_content_length:
            raise RequestEntityTooLarge()
        # One more than the limit, for the request's own object around malformed_json.
        if body.count(b"[") + body.count(b"{") > MAX_JSON_CONTAINERS + 1 or body.count(b",") > MAX_JSON_VALUES:
            raise JsonLimitError(_JSON_LIMIT_ERROR)
    try:
        data = request.get_json()
    except RecursionError as e:
        raise JsonLimitError(_JSON_LIMIT_ERROR) from e
    if _is_too_deep(data):
        raise JsonLimitError(_JSON_LIMIT_ERROR)
    return data


def _unwrap_json(text):
    """Parse text, removing layers of quote wrapping in the same order as fix_malformed_json()."""
    original = text
    for _ in range(5):
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        try:
            data = _load_json(text)
            return _load_json(data) if isinstance(data, str) else data
        except json.JSONDecodeError:
            if text == original:
                raise
    return _load_json(text)


def _invalid_record_message(field, number):
    return f"Invalid {field} in record {number}"


_TEXT_FIELDS = (
    "ColliRptNum",
    "Jurisdiction",
    "RegionName",
    "CountyName",
    "CityName",
    "FullDate",
    "FullTime",
    "MostSevereInjuryType",
    "AgeGroup",
)


_UNSTORABLE_TEXT = re.compile("[\0\ud800-\udfff]")


class InvalidRecordError(ValueError):
    """
    A record has a value its column can't hold.

    Endpoints build their response from field and number, never from the exception's text.
    """

    def __init__(self, field, number):
        super().__init__(_invalid_record_message(field, number))
        self.field = field
        self.number = number


def generate_sql(records, mode, batch_size=500):
    """
    Generates a SQL INSERT script for importing crash records into CrashMap's crashdata table.

    Args:
        records (list): List of dicts parsed from the WSDOT API response.
        mode (str): The transport mode stamped on every record ('Pedestrian', 'Bicyclist', etc.).
        batch_size (int): Number of rows per INSERT statement (default 500).

    Returns:
        str: A SQL script with batched INSERT ... guarded ON CONFLICT DO UPDATE statements.

    Raises:
        InvalidRecordError: If a numeric field isn't a number within its column's range, or a text field has a NUL,
            an unpaired surrogate, a list or an object.
    """

    def sql_str(value):
        """Wrap a value in single quotes, doubling any internal single quotes. Returns NULL for None."""
        if value is None:
            return "NULL"
        return "'" + str(value).replace("'", "''") + "'"

    def sql_num(rec, number, field, low, high, kinds=(int, float)):
        """Return a number as SQL, or NULL for None. Anything else is rejected."""
        value = rec.get(field)
        if value is None:
            return "NULL"
        # type(), not isinstance(): a bool is an int. NaN fails the range check.
        if type(value) not in kinds or not low <= value <= high:
            raise InvalidRecordError(field, number)
        return str(value)

    def map_placeholder(value):
        """WSDOT uses a bare apostrophe as a placeholder for missing text fields — coerce to NULL."""
        if value is None or str(value).strip() == "'":
            return "NULL"
        return sql_str(value)

    def map_age_group(value):
        """Empty AgeGroup strings from WSDOT are coerced to NULL."""
        if value is None or str(value).strip() == "":
            return "NULL"
        return sql_str(value)

    def crash_date(full_date):
        """Extract the date portion (YYYY-MM-DD) from a WSDOT ISO 8601 datetime string."""
        if not full_date:
            return "NULL"
        try:
            return sql_str(str(full_date)[:10])
        except Exception:
            return "NULL"

    def row_values(number, rec):
        # A text column holds one value. PostgreSQL text can't hold a NUL, and an unpaired
        # surrogate can't be written as UTF-8.
        for field in _TEXT_FIELDS:
            value = rec.get(field)
            if value is not None and (isinstance(value, (list, dict)) or _UNSTORABLE_TEXT.search(str(value))):
                raise InvalidRecordError(field, number)
        involved_persons = sql_num(rec, number, "InvolvedPersons", 0, 32767, (int,))
        lat = sql_num(rec, number, "Latitude", -90, 90)
        lng = sql_num(rec, number, "Longitude", -180, 180)
        return (
            f"  ({sql_str(rec.get('ColliRptNum'))}, "
            f"{sql_str(rec.get('Jurisdiction'))}, "
            f"'Washington', "
            f"{map_placeholder(rec.get('RegionName'))}, "
            f"{sql_str(rec.get('CountyName'))}, "
            f"{map_placeholder(rec.get('CityName'))}, "
            f"{sql_str(rec.get('FullDate'))}, "
            f"{crash_date(rec.get('FullDate'))}, "
            f"{sql_str(rec.get('FullTime'))}, "
            f"{sql_str(rec.get('MostSevereInjuryType'))}, "
            f"{map_age_group(rec.get('AgeGroup'))}, "
            f"{involved_persons}, "
            f"{lat}, "
            f"{lng}, "
            f"{sql_str(mode)})"
        )

    insert_columns = (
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
    )
    columns = ",\n".join(
        "  " + ", ".join(f'"{column}"' for column in insert_columns[i : i + 4])
        for i in range(0, len(insert_columns), 4)
    )
    update_columns = ",\n".join(
        f'  "{column}" = EXCLUDED."{column}"' for column in insert_columns
    )

    generated_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    header = (
        f"-- CrashMap Data Import\n"
        f"-- Mode: {mode}\n"
        f"-- Generated: {generated_date}\n"
        f"-- Records: {len(records)}\n\n"
        # The quoting in sql_str() counts on backslashes being ordinary characters.
        f"SET standard_conforming_strings = on;\n\n"
    )

    parts = [header]

    batches = []
    batch = []
    batch_keys = set()
    for number, rec in enumerate(records, 1):
        key = rec.get("ColliRptNum")
        # A list or object can't go in the set of keys, and this runs before row_values() sees it.
        if isinstance(key, (list, dict)):
            raise InvalidRecordError("ColliRptNum", number)
        if batch and (len(batch) >= batch_size or key in batch_keys):
            batches.append(batch)
            batch = []
            batch_keys = set()
        batch.append((number, rec))
        batch_keys.add(key)
    if batch:
        batches.append(batch)

    for batch_index, batch in enumerate(batches):
        values = ",\n".join(row_values(number, rec) for number, rec in batch)
        stmt = (
            f"INSERT INTO crashdata (\n{columns}\n) VALUES\n"
            f"{values}\n"
            f'ON CONFLICT ("ColliRptNum") DO UPDATE SET\n{update_columns}\n'
            f"""WHERE crashdata."Mode" = EXCLUDED."Mode"
  OR EXCLUDED."Mode" = 'Pedestrian';\n"""
        )
        parts.append(stmt)
        if batch_index + 1 < len(batches):
            parts.append("\n")

    return "".join(parts)


DEFAULT_BATCH_SIZE = 500
MAX_BATCH_SIZE = 5000
MAX_SLUG_LENGTH = 50
MAX_MODE_LENGTH = 100
MAX_REQUEST_MB = 4
# All pedestrian records for 2015 to 2025 are about 12 MB as WSDOT sends them; one year is about 1.3 MB.
MAX_UPLOAD_MB = 16
_JSON_OBJECT_ERROR = "Request body must be a JSON object"
_INVALID_JSON_ERROR = "Request body must be valid JSON"
_CONTENT_TYPE_ERROR = "Content-Type must be application/json"
_BATCH_SIZE_ERROR = f"Invalid batch_size: expected a whole number from 1 to {MAX_BATCH_SIZE}"
# WSDOT's tool goes back 10 years; with the current year that is 11.
MAX_RANGE_YEARS = 11
MAX_WSDOT_MB = MAX_UPLOAD_MB
# Under gunicorn's --timeout 120, which kills the worker for a request that runs longer. A read that
# goes quiet near the deadline can still run into that, as requests allows it 60 seconds.
WSDOT_DEADLINE_SECONDS = 100


class WsdotResponseTooLarge(Exception):
    """The WSDOT response is over MAX_WSDOT_MB."""


def _read_wsdot_text(response, deadline):
    """
    Return the text of a streamed response, stopping at MAX_WSDOT_MB or the deadline.

    read1() returns what has arrived instead of waiting to fill a chunk, so a slow stream can't
    put off the deadline check. requests' own timeout covers each read. Reading response.raw
    raises urllib3's exceptions, which are turned into requests' here.
    """
    body = bytearray()
    while True:
        try:
            chunk = response.raw.read1(65536, decode_content=True)
        except urllib3.exceptions.ReadTimeoutError as e:
            raise requests.exceptions.Timeout() from e
        except urllib3.exceptions.HTTPError as e:
            raise requests.exceptions.ConnectionError() from e
        if not chunk:
            break
        body += chunk
        if len(body) > MAX_WSDOT_MB * 1_000_000:
            raise WsdotResponseTooLarge()
        if time.monotonic() > deadline:
            raise requests.exceptions.Timeout()
    try:
        return body.decode(response.encoding or "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def parse_batch_size(value):
    """
    Return the rows per INSERT from a request value; a missing or blank value means the default.

    Returns None for anything that is not a whole number from 1 to MAX_BATCH_SIZE.
    """
    if value is None or value == "":
        return DEFAULT_BATCH_SIZE
    # int() would also truncate 2.5, accept True and read "1_000", so check the type and digits first.
    # The length cap keeps int() away from huge digit strings, which it refuses to convert.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        value = int(value)
    if type(value) is not int or not 1 <= value <= MAX_BATCH_SIZE:
        return None
    return value


def parse_api_date(value):
    """Return a YYYYMMDD request value as a date, or None if it isn't one."""
    # strptime alone accepts short and non-ASCII digit strings, so require eight ASCII digits first.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{8}", value):
        try:
            return datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            return None
    return None


def sql_filename(mode):
    """
    Return the download filename for a mode, dated today (UTC).

    The mode becomes a short slug of a-z, 0-9 and hyphens, so no value can break the
    Content-Disposition header or put a path in the filename; "other" stands in when nothing is left.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", mode.lower()).strip("-")[:MAX_SLUG_LENGTH].rstrip("-") or "other"
    return f"crashmap_import_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.sql"


if FLASK_AVAILABLE:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_MB * 1_000_000
    
    # Enable CORS for all routes
    try:
        CORS(app)
    except Exception:
        # If CORS is not available, add basic CORS headers manually
        @app.after_request
        def after_request(response):
            response.headers.add('Access-Control-Allow-Origin', '*')
            response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
            response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
            return response

    @app.errorhandler(RequestEntityTooLarge)
    def request_too_large(_error):
        # A form field over Flask's own limit (MAX_FORM_MEMORY_SIZE) also ends up here, so name no size.
        return jsonify({"error": "Request is too large"}), 413

    @app.route("/api", methods=["GET"])
    def home():
        body = {"message": "Welcome to the Python-React Starter Kit!"}
        # Render sets this; smoke.yml waits for it after a push.
        commit = os.environ.get("RENDER_GIT_COMMIT")
        if commit:
            body["commit"] = commit
        return jsonify(body)

    @app.route("/api/fix-json", methods=["POST"])
    def fix_json():
        """
        Endpoint to fix malformed JSON.
        
        Expects JSON payload: {"malformed_json": "your_malformed_json_string_here"}
        Returns: {"fixed_json": "properly_formatted_json_string"}
        Returns 400 for invalid JSON or JSON over a limit, a body that isn't an object or a bad 'malformed_json'
        Returns 413 for a body over MAX_REQUEST_MB
        Returns 415 for a Content-Type that isn't JSON
        
        Example usage:
        curl -X POST http://localhost:5000/api/fix-json \
             -H "Content-Type: application/json" \
             -d '{"malformed_json": "\"[{\\\"name\\\": \\\"John\\\"}]\""}'
        """
        try:
            request_data = read_request_json()
            if not isinstance(request_data, dict):
                return jsonify({"error": _JSON_OBJECT_ERROR}), 400

            if "malformed_json" not in request_data:
                return (
                    jsonify(
                        {"error": "Missing 'malformed_json' field in request body"}
                    ),
                    400,
                )

            malformed_json = request_data["malformed_json"]

            if not isinstance(malformed_json, str):
                return jsonify({"error": "'malformed_json' must be a string"}), 400

            # Checks the limits first: the indented text of deeply nested JSON can be huge.
            parse_malformed_json(malformed_json)
            fixed_json = fix_malformed_json(malformed_json)

            return jsonify(
                {"fixed_json": fixed_json, "message": "JSON successfully formatted"}
            )

        except RequestEntityTooLarge:
            raise
        except BadRequest:
            return jsonify({"error": _INVALID_JSON_ERROR}), 400
        except UnsupportedMediaType:
            return jsonify({"error": _CONTENT_TYPE_ERROR}), 415
        except JsonLimitError:
            return jsonify({"error": f"JSON is {_JSON_LIMIT_ERROR}"}), 400
        except ValueError as e:
            # Both functions wrap every other exception; only parse errors have text meant for the caller
            if isinstance(e.__cause__, json.JSONDecodeError):
                return jsonify({"error": str(e)}), 400
            app.logger.warning("fix-json could not process the input: %s", type(e.__cause__).__name__)
            return jsonify({"error": "'malformed_json' could not be processed"}), 400
        except Exception:
            app.logger.exception("fix-json failed")
            return jsonify({"error": "Unexpected error"}), 500

    @app.route("/api/generate-sql", methods=["POST"])
    def generate_sql_endpoint():
        """
        Accepts a multipart/form-data upload of a raw WSDOT .txt response and returns
        a .sql file for import into CrashMap's PostgreSQL database.

        Form fields:
          file        - .txt file containing the raw WSDOT API response (required)
          mode        - "Pedestrian" | "Bicyclist" | <other> (required; a slug of it names the download)
          batch_size  - rows per INSERT statement, 1 to 5000 (optional, default 500)

        Returns 200: Content-Disposition attachment — .sql file download
        Returns 400: { "error": "Missing required field: <field>" }
        Returns 400: { "error": "Invalid <mode|batch_size>: ..." }
        Returns 400: { "error": "Failed to read file: expected UTF-8 text" }
        Returns 400: { "error": "Failed to parse JSON: <message>" }
        Returns 400: { "error": "Invalid <field> in record <number>" }
        Returns 413: { "error": "Request is too large" } for a request over MAX_UPLOAD_MB
        """
        request.max_content_length = MAX_UPLOAD_MB * 1_000_000
        mode = request.form.get("mode", "").strip()
        if not mode:
            return jsonify({"error": "Missing required field: mode"}), 400
        # The mode goes into a "--" SQL comment, which a newline would end.
        if "\n" in mode or "\r" in mode:
            return jsonify({"error": "Invalid mode: must not contain a newline"}), 400
        # PostgreSQL text can't hold a NUL, so the script could never import.
        if "\0" in mode:
            return jsonify({"error": "Invalid mode: must not contain a null character"}), 400
        if len(mode) > MAX_MODE_LENGTH:
            return jsonify({"error": f"Invalid mode: must be {MAX_MODE_LENGTH} characters or fewer"}), 400

        if "file" not in request.files or request.files["file"].filename == "":
            return jsonify({"error": "Missing required field: file"}), 400

        batch_size = parse_batch_size(request.form.get("batch_size"))
        if batch_size is None:
            return jsonify({"error": _BATCH_SIZE_ERROR}), 400

        uploaded_file = request.files["file"]
        try:
            raw_content = uploaded_file.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return jsonify({"error": "Failed to read file: expected UTF-8 text"}), 400

        try:
            records = parse_malformed_json(raw_content)
        except JsonLimitError:
            return jsonify({"error": f"Failed to parse JSON: {_JSON_LIMIT_ERROR}"}), 400
        except ValueError as e:
            # parse_malformed_json() wraps every other exception; only parse errors have text meant for the caller
            cause = e.__cause__
            if isinstance(cause, json.JSONDecodeError):
                return jsonify({"error": f"Failed to parse JSON: {str(e)}"}), 400
            app.logger.warning("generate-sql could not process the file: %s", type(cause).__name__)
            return jsonify({"error": "Failed to parse JSON: the file could not be processed"}), 400

        if not isinstance(records, list):
            return jsonify({"error": "Failed to parse JSON: expected a list of records"}), 400
        if not all(isinstance(rec, dict) for rec in records):
            return jsonify({"error": "Failed to parse JSON: expected every record to be an object"}), 400

        try:
            sql = generate_sql(records, mode, batch_size)
        except InvalidRecordError as e:
            return jsonify({"error": _invalid_record_message(e.field, e.number)}), 400

        response = app.make_response(sql)
        response.headers["Content-Type"] = "text/plain; charset=utf-8"
        response.headers["Content-Disposition"] = f'attachment; filename="{sql_filename(mode)}"'
        return response

    # Map UI mode values to WSDOT rptName parameter values.
    # rptCategory is the same for both modes.
    _WSDOT_BASE_URL = (
        "https://remoteapps.wsdot.wa.gov/highwaysafety/collision/data/portal/public/"
        "Api/CrashDataPortalService/GetPublicPortalData"
    )
    _WSDOT_RPT_NAME = {
        "Pedestrian": "Pedestrians by Injury Type",
        "Bicyclist":  "Bicyclists by Injury Type",
    }

    @app.route("/api/fetch-and-generate-sql", methods=["POST"])
    def fetch_and_generate_sql():
        """
        Calls the WSDOT API directly from the backend, then returns a .sql file.

        Request: application/json
          mode        - "Pedestrian" | "Bicyclist" (required)
          start_date  - "YYYYMMDD" (required)
          end_date    - "YYYYMMDD" (required, not before start_date, at most 11 years after it)
          batch_size  - rows per INSERT statement, 1 to 5000 (optional, default 500)

        Returns 200: Content-Disposition attachment — .sql file download
        Returns 400: { "error": "Request body must be valid JSON" } (also for an empty body)
        Returns 400: { "error": "Request body must be a JSON object" }
        Returns 400: { "error": "Missing required field: <field>" }
        Returns 400: { "error": "Unrecognized mode: ..." }
        Returns 400: { "error": "Invalid <mode|start_date|end_date|batch_size>: ..." }
        Returns 400: { "error": "start_date must not be after end_date" }
        Returns 400: { "error": "Date range must be 11 years or less" }
        Returns 400: { "error": "JSON is over the limit of ..." }
        Returns 413: { "error": "Request is too large" } for a body over MAX_REQUEST_MB
        Returns 415: { "error": "Content-Type must be application/json" }
        Returns 502: { "error": "WSDOT API request failed (HTTP <status>). Please retry." }
                     (HTTP status shown only when WSDOT answered; otherwise no suffix)
        Returns 502: { "error": "WSDOT returned an invalid response. Please retry or narrow the date range." }
        Returns 502: { "error": "Invalid <field> in record <number> from WSDOT. Narrow the date range to leave it out." }
        Returns 502: { "error": "WSDOT response is too large. Narrow the date range." }
        Returns 504: { "error": "WSDOT request timed out. Please retry or narrow the date range." }

        Exception details and upstream bodies are logged server-side, never returned.
        """
        try:
            data = read_request_json()
        except BadRequest:
            return jsonify({"error": _INVALID_JSON_ERROR}), 400
        except UnsupportedMediaType:
            return jsonify({"error": _CONTENT_TYPE_ERROR}), 415
        except JsonLimitError:
            return jsonify({"error": f"JSON is {_JSON_LIMIT_ERROR}"}), 400
        if not isinstance(data, dict):
            return jsonify({"error": _JSON_OBJECT_ERROR}), 400

        mode = data.get("mode")
        if mode is not None and not isinstance(mode, str):
            return jsonify({"error": "Invalid mode: expected a string"}), 400
        mode = (mode or "").strip()
        if not mode:
            return jsonify({"error": "Missing required field: mode"}), 400

        start_date = data.get("start_date")
        if isinstance(start_date, str):
            start_date = start_date.strip()
        if start_date is None or start_date == "":
            return jsonify({"error": "Missing required field: start_date"}), 400

        end_date = data.get("end_date")
        if isinstance(end_date, str):
            end_date = end_date.strip()
        if end_date is None or end_date == "":
            return jsonify({"error": "Missing required field: end_date"}), 400

        rpt_name = _WSDOT_RPT_NAME.get(mode)
        if rpt_name is None:
            return jsonify({"error": f"Unrecognized mode: '{mode}'. Must be 'Pedestrian' or 'Bicyclist'"}), 400

        first_day = parse_api_date(start_date)
        if first_day is None:
            return jsonify({"error": "Invalid start_date: expected a real date in YYYYMMDD format"}), 400

        last_day = parse_api_date(end_date)
        if last_day is None:
            return jsonify({"error": "Invalid end_date: expected a real date in YYYYMMDD format"}), 400

        batch_size = parse_batch_size(data.get("batch_size"))
        if batch_size is None:
            return jsonify({"error": _BATCH_SIZE_ERROR}), 400

        if first_day > last_day:
            return jsonify({"error": "start_date must not be after end_date"}), 400
        span = (last_day.year - first_day.year, last_day.month, last_day.day)
        if span > (MAX_RANGE_YEARS, first_day.month, first_day.day):
            return jsonify({"error": f"Date range must be {MAX_RANGE_YEARS} years or less"}), 400

        wsdot_params = {
            "rptCategory": "Pedestrians and Pedacyclists",
            "rptName": rpt_name,
            "locationType": "",
            "locationName": "",
            "jurisdiction": "",
            "reportStartDate": start_date,
            "reportEndDate": end_date,
        }

        deadline = time.monotonic() + WSDOT_DEADLINE_SECONDS
        wsdot_resp = None
        try:
            wsdot_resp = requests.get(_WSDOT_BASE_URL, params=wsdot_params, timeout=60, stream=True)
            wsdot_resp.raise_for_status()
            wsdot_text = _read_wsdot_text(wsdot_resp, deadline)
        except WsdotResponseTooLarge:
            app.logger.warning("WSDOT response over %s MB (rpt=%s)", MAX_WSDOT_MB, rpt_name)
            return jsonify({"error": "WSDOT response is too large. Narrow the date range."}), 502
        except requests.exceptions.Timeout:
            app.logger.warning("WSDOT request timed out (rpt=%s)", rpt_name)
            return jsonify({"error": "WSDOT request timed out. Please retry or narrow the date range."}), 504
        except requests.exceptions.RequestException as e:
            # Log the details (they include the full WSDOT URL); return only a fixed message.
            app.logger.warning("WSDOT request failed (rpt=%s): %r", rpt_name, e)
            status = getattr(getattr(e, "response", None), "status_code", None)
            suffix = f" (HTTP {status})" if status else ""
            return jsonify({"error": f"WSDOT API request failed{suffix}. Please retry."}), 502
        finally:
            # A streamed response holds its connection until closed.
            if wsdot_resp is not None:
                wsdot_resp.close()

        try:
            records = parse_malformed_json(wsdot_text)
        except ValueError as e:
            app.logger.warning("WSDOT response not parseable (rpt=%s): %r", rpt_name, e)
            records = None

        if not isinstance(records, list) or not all(isinstance(rec, dict) for rec in records):
            app.logger.warning(
                "WSDOT returned an unusable payload (rpt=%s, status=%s): %.200r",
                rpt_name, wsdot_resp.status_code, wsdot_text,
            )
            # WSDOT reports SQL timeouts as HTTP 200 with an exception string, so match the
            # text. Only reached after the payload failed to parse as a list of records.
            if "timeout expired" in wsdot_text.lower():
                return jsonify({"error": "WSDOT request timed out. Please retry or narrow the date range."}), 504
            return jsonify({"error": "WSDOT returned an invalid response. Please retry or narrow the date range."}), 502

        try:
            sql = generate_sql(records, mode, batch_size)
        except InvalidRecordError as e:
            app.logger.warning("WSDOT returned an invalid record (rpt=%s): %s", rpt_name, e)
            message = _invalid_record_message(e.field, e.number)
            return jsonify({"error": f"{message} from WSDOT. Narrow the date range to leave it out."}), 502

        response = app.make_response(sql)
        response.headers["Content-Type"] = "text/plain; charset=utf-8"
        response.headers["Content-Disposition"] = f'attachment; filename="{sql_filename(mode)}"'
        return response


if __name__ == "__main__":
    if FLASK_AVAILABLE:
        port = int(os.environ.get("PORT", 5000))
        # Off unless asked for: the debugger runs code, and this listens on every interface.
        debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
        app.run(host="0.0.0.0", port=port, debug=debug)
    else:
        # Standalone usage example if Flask is not available
        print("JSON Fixer - Standalone Mode")
        print("Flask not installed. Running standalone example...\n")

        # Example usage
        malformed = '"[{\\"ColliRptNum\\": \\"3838031\\", \\"Jurisdiction\\": \\"City Street\\"}]"'
        print("Input (malformed JSON):")
        print(malformed)
        print("\nOutput (fixed JSON):")
        print(fix_malformed_json(malformed))
