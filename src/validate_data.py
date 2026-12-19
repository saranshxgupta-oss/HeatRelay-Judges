"""Validate HeatRelay's simulated data without changing it.

Issue rows count data records from 1, excluding the header and ignoring
pandas index labels. None means a detail does not apply or is unavailable.
"""

import csv
import math
from datetime import date, datetime
from pathlib import Path

import pandas as pd


MACHINE_PROCESSES = {
    "A": "Process cooling",
    "B": "Hot water discharge",
    "C": "Cleaning preheat",
    "D": "Wash water preheat",
}
SHIFTS = ("Morning", "Evening", "Night")
MACHINE_ROLES = {"A": "source", "B": "source", "C": "consumer", "D": "consumer"}
MINUTES_PER_DAY = 24 * 60
WINDOW_STARTS = ("earliest_start_min", "planned_start_min", "latest_start_min")

HISTORICAL_COLUMNS = (
    "date",
    "machine_id",
    "process_type",
    "batch_volume_l",
    "shift",
    "starting_temp_c",
    "actual_duration_min",
)

SCHEDULE_COLUMNS = (
    "machine_id",
    "role",
    "process_type",
    "operation_start_min",
    "planned_start_min",
    "window_duration_min",
    "water_volume_l",
    "initial_temp_c",
    "target_temp_c",
    "earliest_start_min",
    "latest_start_min",
    "flexible",
)


def _issue(rule_id, message, *, row=None, machine_id=None, field=None):
    """Describe one problem using the same keys for errors and warnings."""
    return {
        "rule_id": rule_id,
        "row": row,
        "machine_id": machine_id,
        "field": field,
        "message": message,
    }


def check_required_columns(df, required_columns, rule_id):
    """Report each missing heading without trying to read the missing column."""
    errors = []
    for column in required_columns:
        if column not in df.columns:
            errors.append(
                _issue(rule_id, f"Required column '{column}' is missing.", field=column)
            )
    return errors


def _check_structure(df, required_columns, empty_rule, columns_rule):
    """Check row count and headings independently, even for a blank table."""
    errors = []
    if len(df) == 0:
        errors.append(_issue(empty_rule, "The dataset has no data rows."))
    errors.extend(check_required_columns(df, required_columns, columns_rule))
    return errors


def _build_report(dataset, rows_checked, errors, warnings):
    """Only blocking errors make the dataset invalid."""
    return {
        "dataset": dataset,
        "is_valid": not errors,
        "rows_checked": rows_checked,
        "errors": errors,
        "warnings": warnings,
    }


def _is_missing(value):
    """Include whitespace-only text alongside pandas missing values."""
    if isinstance(value, str):
        return not value.strip()
    return pd.api.types.is_scalar(value) and pd.isna(value)


def _required_values(record, columns, rule_id, location, errors):
    """Keep usable cells. A missing column already has a table-wide error."""
    values = {}
    for field in columns:
        if field not in record:
            continue
        if _is_missing(record[field]):
            errors.append(_issue(
                rule_id, f"'{field}' is required.", field=field, **location
            ))
        else:
            values[field] = record[field]
    return values


def _check_historical_categories(values, location, errors):
    """Check the process only when the machine is recognized."""
    machine = location["machine_id"]
    if machine is not None:
        if machine not in MACHINE_PROCESSES:
            errors.append(_issue(
                "H05", "Expected machine A, B, C or D.", field="machine_id", **location
            ))
        elif "process_type" in values and values["process_type"] != MACHINE_PROCESSES[machine]:
            errors.append(_issue(
                "H06", f"Machine {machine} requires '{MACHINE_PROCESSES[machine]}'.",
                field="process_type", **location
            ))
    if "shift" in values and values["shift"] not in SHIFTS:
        errors.append(_issue(
            "H10", "Expected Morning, Evening or Night.", field="shift", **location
        ))


def _finite_number(value):
    """Return a finite number or None. True and False are not measurements."""
    if pd.api.types.is_bool(value):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _check_historical_quantities(values, location, errors):
    """Only volume and duration require a positive value."""
    for field, rule_id in (
        ("batch_volume_l", "H07"),
        ("actual_duration_min", "H08"),
        ("starting_temp_c", "H09"),
    ):
        if field not in values:
            continue
        number = _finite_number(values[field])
        if field == "starting_temp_c":
            if number is None:
                errors.append(_issue(
                    rule_id, "Starting temperature must be a finite number in degrees Celsius.",
                    field=field, **location
                ))
        elif number is None or number <= 0:
            errors.append(_issue(
                rule_id, f"'{field}' must be a positive, finite number.",
                field=field, **location
            ))


def _batch_date(value):
    """Use the CSV's YYYY-MM-DD format or the calendar day of a date object."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            day = date.fromisoformat(text)
        except ValueError:
            return None
        if day.isoformat() == text:
            return day
    return None


def _check_batch_day(values, location, first_rows, errors):
    """Only this simulation assumes one operation per machine per day."""
    if "date" not in values:
        return
    day = _batch_date(values["date"])
    if day is None:
        errors.append(_issue(
            "H04", "Expected a valid calendar date in YYYY-MM-DD format.",
            field="date", **location
        ))
        return

    machine = location["machine_id"]
    if machine not in MACHINE_PROCESSES:
        return
    key = (machine, day)
    if key in first_rows:
        errors.append(_issue(
            "H11", f"Machine {machine} already has a batch on {day} in row {first_rows[key]}.",
            field="date", **location
        ))
    else:
        first_rows[key] = location["row"]


def validate_historical_data(df: pd.DataFrame) -> dict:
    """Check the table and collect independent issues for each batch."""
    errors = _check_structure(df, HISTORICAL_COLUMNS, "H01", "H02")
    first_rows = {}
    for row, record in enumerate(df.to_dict("records"), start=1):
        machine = record.get("machine_id")
        location = {
            "row": row,
            "machine_id": None if _is_missing(machine) else str(machine),
        }
        values = _required_values(record, HISTORICAL_COLUMNS, "H03", location, errors)
        _check_batch_day(values, location, first_rows, errors)
        _check_historical_categories(values, location, errors)
        _check_historical_quantities(values, location, errors)
    return _build_report("historical_batches.csv", len(df), errors, [])


def _check_schedule_identity(values, location, errors):
    """Return a usable role for temperature checks, or None if ambiguous."""
    machine = location["machine_id"]
    role = values.get("role")
    if role is not None and role not in ("source", "consumer"):
        errors.append(_issue(
            "S05", "Expected 'source' or 'consumer'.", field="role", **location
        ))
        role = None

    if machine is None:
        return role
    if machine not in MACHINE_ROLES:
        errors.append(_issue(
            "S04", "Expected machine A, B, C or D.", field="machine_id", **location
        ))
        return role

    process = MACHINE_PROCESSES[machine]
    if "process_type" in values and values["process_type"] != process:
        errors.append(_issue(
            "S06", f"Machine {machine} requires '{process}'.", field="process_type", **location
        ))
    if role is not None and role != MACHINE_ROLES[machine]:
        errors.append(_issue(
            "S06", f"Machine {machine} must be a {MACHINE_ROLES[machine]}.",
            field="role", **location
        ))
        return None
    return role


def _check_water(values, role, location, errors):
    """Check thermal water volume and temperature direction, not heat transfer."""
    if "water_volume_l" in values:
        volume = _finite_number(values["water_volume_l"])
        if volume is None or volume <= 0:
            errors.append(_issue(
                "S07", "Water volume must be a positive, finite number of litres.",
                field="water_volume_l", **location
            ))

    temperatures = {}
    for field in ("initial_temp_c", "target_temp_c"):
        if field not in values:
            continue
        number = _finite_number(values[field])
        if number is None:
            errors.append(_issue(
                "S09", f"'{field}' must be a finite number in degrees Celsius.",
                field=field, **location
            ))
        else:
            temperatures[field] = number

    if len(temperatures) != 2:
        return
    initial = temperatures["initial_temp_c"]
    target = temperatures["target_temp_c"]
    if role == "source" and initial <= target:
        errors.append(_issue(
            "S10", "A source must cool to a lower target temperature.",
            field="target_temp_c", **location
        ))
    if role == "consumer" and initial >= target:
        errors.append(_issue(
            "S11", "A consumer must warm to a higher target temperature.",
            field="target_temp_c", **location
        ))


def _window_duration(values, location, errors):
    """Return a whole duration for checking window end times."""
    if "window_duration_min" not in values:
        return None
    duration = _finite_number(values["window_duration_min"])
    if duration is None or duration <= 0 or not duration.is_integer():
        errors.append(_issue(
            "S08", "A window must last a positive whole number of minutes.",
            field="window_duration_min", **location
        ))
        return None
    return int(duration)


def _start_times(values, location, errors):
    """Collect valid starts only, so one bad time does not hide other checks."""
    starts = {}
    for field in ("operation_start_min", *WINDOW_STARTS):
        if field not in values:
            continue
        minute = _finite_number(values[field])
        if minute is None or not minute.is_integer() or not 0 <= minute < MINUTES_PER_DAY:
            errors.append(_issue(
                "S12", f"'{field}' must be a whole minute from 0 to 1439.",
                field=field, **location
            ))
        else:
            starts[field] = int(minute)
    return starts


def _flexibility(values, location, errors):
    """Accept Boolean values and explicit CSV text, never numeric flags."""
    if "flexible" not in values:
        return None
    flag = values["flexible"]
    if pd.api.types.is_bool(flag):
        return bool(flag)
    if isinstance(flag, str):
        text = flag.strip().lower()
        if text in ("true", "false"):
            return text == "true"
    errors.append(_issue(
        "S15", "Flexible must be True or False.", field="flexible", **location
    ))
    return None


def _check_window(starts, duration, flexible, location, errors):
    """Keep production start separate from the permitted heat window."""
    times = [starts[field] for field in WINDOW_STARTS if field in starts]
    if times != sorted(times):
        errors.append(_issue(
            "S13", "Expected earliest start <= planned start <= latest start.",
            field="planned_start_min", **location
        ))
    if flexible is False and len(set(times)) > 1:
        errors.append(_issue(
            "S14", "Fixed windows require identical earliest, planned and latest starts.",
            field="flexible", **location
        ))

    if duration is None:
        return
    for field, label in (("planned_start_min", "Planned"), ("latest_start_min", "Latest")):
        if field not in starts:
            continue
        end = starts[field] + duration
        if end > MINUTES_PER_DAY:
            errors.append(_issue(
                "S16", f"{label} start {starts[field]} + {duration} minutes ends at "
                f"minute {end}, past midnight (1440).",
                field=field, **location
            ))


def validate_demo_schedule(df: pd.DataFrame) -> dict:
    """Check simulated operations without changing the supplied schedule."""
    errors = _check_structure(df, SCHEDULE_COLUMNS, "S01", "S02")
    warnings = []
    missing_shift = False
    for row, record in enumerate(df.to_dict("records"), start=1):
        machine = record.get("machine_id")
        location = {
            "row": row,
            "machine_id": None if _is_missing(machine) else str(machine),
        }
        values = _required_values(record, SCHEDULE_COLUMNS, "S03", location, errors)
        role = _check_schedule_identity(values, location, errors)
        _check_water(values, role, location, errors)
        duration = _window_duration(values, location, errors)
        starts = _start_times(values, location, errors)
        flexible = _flexibility(values, location, errors)
        _check_window(starts, duration, flexible, location, errors)

        earliest = starts.get("earliest_start_min")
        operation = starts.get("operation_start_min")
        if machine == "D" and earliest is not None and operation is not None and earliest < operation:
            warnings.append(_issue(
                "S17", f"Machine D permits heating at minute {earliest}, before its "
                f"operation at minute {operation}. Confirm whether preheating is intended.",
                field="earliest_start_min", **location
            ))
        if _is_missing(record.get("shift")):
            missing_shift = True

    if missing_shift:
        warnings.append(_issue(
            "S18", "Shift information is missing for one or more operations. "
            "Future predictions using shift will need this input.", field="shift"
        ))
    return _build_report("demo_schedule.csv", len(df), errors, warnings)


def _read_csv(path: Path) -> pd.DataFrame:
    """Keep cell text intact and reject malformed rows before building a table."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        records = (row for row in reader if row)
        header = next(records, None)
        if header is None:
            raise csv.Error("The file is empty.")
        if any(not name.strip() for name in header) or len(set(header)) != len(header):
            raise csv.Error("Column headings must be nonblank and unique.")

        rows = []
        for number, row in enumerate(records, start=1):
            if len(row) != len(header):
                raise csv.Error(
                    f"Data row {number} has {len(row)} fields. Expected {len(header)}."
                )
            rows.append(row)
    return pd.DataFrame(rows, columns=header)


def _validate_file(path: Path, validator) -> dict:
    """Turn expected file errors into reports so the other file can still run."""
    try:
        table = _read_csv(path)
    except FileNotFoundError:
        message = f"File not found at {path}."
    except UnicodeDecodeError:
        message = "Cannot decode the file. Save it as a UTF-8 CSV."
    except OSError as exc:
        message = f"Cannot read the file. {exc}"
    except csv.Error as exc:
        message = f"Invalid CSV. {exc}"
    else:
        return validator(table)
    return _build_report(path.name, 0, [_issue("FILE", message)], [])


def _status(reports):
    """A blocking error takes priority over warnings across all reports."""
    if any(not report["is_valid"] for report in reports):
        return "FAIL"
    if any(report["warnings"] for report in reports):
        return "PASS WITH WARNINGS"
    return "PASS"


def print_validation_report(report):
    """Print one dataset, keeping blocking errors separate from warnings."""
    print(f"\n{report['dataset']} | Rows checked: {report['rows_checked']} | {_status([report])}")
    for group in ("errors", "warnings"):
        issues = report[group]
        print(f"  {group.capitalize()}: {len(issues)}")
        for issue in issues:
            details = []
            if issue["row"] is not None:
                details.append(f"row {issue['row']}")
            if issue["machine_id"] is not None:
                details.append(f"machine {issue['machine_id']}")
            if issue["field"]:
                details.append(issue["field"])
            location = f" ({', '.join(details)})" if details else ""
            print(f"    [{issue['rule_id']}]{location} {issue['message']}")


def main() -> int:
    """Run both checks and return a process exit code for the terminal."""
    data_dir = Path(__file__).resolve().parent.parent / "data"
    print("HeatRelay validation")
    print("Data classification: SIMULATED")
    reports = [
        _validate_file(data_dir / "historical_batches.csv", validate_historical_data),
        _validate_file(data_dir / "demo_schedule.csv", validate_demo_schedule),
    ]
    for report in reports:
        print_validation_report(report)

    overall = _status(reports)
    print(f"\nOverall validation status: {overall}")
    return 1 if overall == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
