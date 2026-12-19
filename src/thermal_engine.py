"""Prepare liquid-water schedules and calculate theoretical sensible energy."""

from math import fsum, isfinite

import pandas as pd

from .validate_data import SCHEDULE_COLUMNS, _is_missing, validate_demo_schedule


WATER_DENSITY_KG_PER_L = 1.0
SPECIFIC_HEAT_KJ_PER_KG_K = 4.186
MIN_TEMP_C = 20.0
MAX_TEMP_C = 85.0
TEMPERATURES = ("initial_temp_c", "target_temp_c")


def _error(code, message, field=None, row=None, machine=None):
    return {"rule_id": code, "message": message, "field": field,
            "row": row, "machine_id": machine}


def _normalize(record):
    """Only called after every row has passed both validation layers."""
    result = {}
    for field in SCHEDULE_COLUMNS:
        value = record[field]
        if field in TEMPERATURES or field == "water_volume_l":
            value = float(value)
        elif field.endswith("_min"):
            value = int(float(value))
        elif field == "flexible":
            value = str(value).strip().lower() == "true"
        result[field] = value
    if not _is_missing(record.get("shift")):
        result["shift"] = record["shift"]
    return result


def prepare_thermal_inputs(df: pd.DataFrame) -> dict:
    """Return is_valid, errors, warnings and thermal_inputs in source row order.

    TI01 requires a DataFrame, TI02 unique columns, TI03 unique machines,
    TI04 supported temperatures and TI05 scalar cells. Rows start at one.
    """
    errors = []
    result = {"is_valid": False, "errors": errors, "warnings": [], "thermal_inputs": []}
    if not isinstance(df, pd.DataFrame):
        errors.append(_error("TI01", "Expected a pandas DataFrame."))
        return result

    duplicates = df.columns[df.columns.duplicated()].unique()
    for label in duplicates:
        errors.append(_error("TI02", f"Repeated column '{label}'.", str(label)))
    if errors:
        return result

    # Reject nested cells before pandas comparisons can produce ambiguous arrays.
    fields = [name for name in (*SCHEDULE_COLUMNS, "shift") if name in df.columns]
    table = df.loc[:, fields].astype(object)
    records = table.to_dict("records")
    malformed = set()
    for row, record in enumerate(records, 1):
        for index, (field, value) in enumerate(record.items()):
            if not pd.api.types.is_scalar(value) or isinstance(value, (bytes, complex)):
                errors.append(_error("TI05", f"Expected a scalar value for '{field}'.",
                                     field, row))
                malformed.add((row, field))
                table.iat[row - 1, index] = None

    report = validate_demo_schedule(table)
    result["warnings"] = report["warnings"]
    errors.extend(issue for issue in report["errors"]
                  if (issue["row"], issue["field"]) not in malformed)
    invalid = {(issue["row"], issue["field"]) for issue in errors
               if issue["rule_id"] in ("S03", "S09", "TI05")}
    first_rows = {}
    for row, record in enumerate(records, 1):
        machine = record.get("machine_id")
        if not isinstance(machine, str) or not machine.strip():
            machine = None
        elif machine in first_rows:
            errors.append(_error(
                "TI03", f"Machine {machine} already appears in row {first_rows[machine]}.",
                "machine_id", row, machine
            ))
        else:
            first_rows[machine] = row

        for field in TEMPERATURES:
            if field not in record or (row, field) in invalid:
                continue
            if not MIN_TEMP_C <= float(record[field]) <= MAX_TEMP_C:
                errors.append(_error(
                    "TI04", f"'{field}' must be between 20 and 85 degrees Celsius inclusive.",
                    field, row, machine
                ))

    if not errors:
        result["thermal_inputs"] = [_normalize(record) for record in records]
        result["is_valid"] = True
    return result


def _water_mass_kg(water_volume_l):
    return water_volume_l * WATER_DENSITY_KG_PER_L


def _delta_temp_k(role, initial_temp_c, target_temp_c):
    """A Celsius temperature interval has the same magnitude in kelvin."""
    if role == "source":
        return initial_temp_c - target_temp_c
    if role == "consumer":
        return target_temp_c - initial_temp_c
    raise ValueError("Expected a validated source or consumer.")


def calculate_mass_and_delta_temp(df: pd.DataFrame) -> dict:
    """Return all calculated operations in schedule order or none on failure."""
    prepared = prepare_thermal_inputs(df)
    errors = prepared["errors"].copy()
    operations = []
    if prepared["is_valid"]:
        for row, record in enumerate(prepared["thermal_inputs"], 1):
            quantities = {
                "water_mass_kg": _water_mass_kg(record["water_volume_l"]),
                "delta_temp_k": _delta_temp_k(
                    record["role"], record["initial_temp_c"], record["target_temp_c"]
                ),
            }
            for field, value in quantities.items():
                if not isfinite(value) or value <= 0:
                    errors.append(_error(
                        "TC01", f"Calculated {field} must be finite and positive.",
                        field, row, record["machine_id"]
                    ))
            operations.append({**record, **quantities})

    valid = prepared["is_valid"] and not errors
    return {
        "is_valid": valid,
        "errors": errors,
        "warnings": prepared["warnings"],
        "calculated_operations": operations if valid else [],
    }


def _sensible_heat_kj(water_mass_kg, delta_temp_k):
    return water_mass_kg * SPECIFIC_HEAT_KJ_PER_KG_K * delta_temp_k


def _kj_to_kwh(energy_kj):
    return energy_kj / 3600


def calculate_sensible_heat(df: pd.DataFrame) -> dict:
    """Return positive theoretical heat available (source) or demanded (consumer).

    Each operation reports kJ and kWh of thermal energy. Neither represents
    measured recovery. Any invalid result suppresses the entire schedule.
    """
    report = calculate_mass_and_delta_temp(df)
    if not report["is_valid"]:
        return report

    errors = []
    operations = []
    for row, record in enumerate(report["calculated_operations"], 1):
        kj = _sensible_heat_kj(record["water_mass_kg"], record["delta_temp_k"])
        kwh = _kj_to_kwh(kj)
        if not isfinite(kj) or kj <= 0:
            field = "thermal_energy_kj"
        elif not isfinite(kwh) or kwh <= 0:
            field = "thermal_energy_kwh"
        else:
            operations.append({**record, "thermal_energy_kj": kj, "thermal_energy_kwh": kwh})
            continue
        errors.append(_error(
            "TC02", f"Calculated {field} must be finite and positive.",
            field, row, record["machine_id"]
        ))

    return {
        "is_valid": not errors,
        "errors": errors,
        "warnings": report["warnings"],
        "calculated_operations": [] if errors else operations,
    }


def build_thermal_inventory(df: pd.DataFrame) -> dict:
    """Summarize theoretical energy by role without evaluating recoverability."""
    report = calculate_sensible_heat(df)
    result = {**report, "classification": "theoretical", "summary": None}
    if not report["is_valid"]:
        return result

    operations = report["calculated_operations"]
    energies = {"source": [], "consumer": []}
    for record in operations:
        energies[record["role"]].append(record["thermal_energy_kj"])

    summary = {
        "operation_count": len(operations),
        "source_count": len(energies["source"]),
        "consumer_count": len(energies["consumer"]),
    }
    for role, name in (("source", "total_available_heat"), ("consumer", "total_thermal_demand")):
        try:
            total = fsum(energies[role])
        except OverflowError:
            error = _error("TC03", f"Theoretical {role} energy exceeds the finite kJ range.",
                           field=f"{name}_kj")
            return {**result, "is_valid": False, "errors": [*report["errors"], error],
                    "calculated_operations": []}
        summary[f"{name}_kj"] = total
        summary[f"{name}_kwh"] = _kj_to_kwh(total)

    balance = summary["total_available_heat_kj"] - summary["total_thermal_demand_kj"]
    summary["net_thermal_balance_kj"] = balance
    summary["net_thermal_balance_kwh"] = _kj_to_kwh(balance)
    result["summary"] = summary
    return result
