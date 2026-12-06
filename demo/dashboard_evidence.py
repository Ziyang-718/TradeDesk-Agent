"""Project the public fields of linked evidence into dashboard citations."""

from __future__ import annotations

import json
import math
from urllib.parse import urlsplit


ENTITY_FIELDS = {
    "id": ("entity_id", "matched_entity_id", "id"),
    "name": ("matched_name", "entity_name", "name"),
    "aliases": ("aliases",),
    "countries": ("countries",),
    "type": ("entity_type", "schema", "type"),
    "programs": ("program_ids", "programs"),
    "datasets": ("datasets", "dataset"),
    "keywords": ("matched_keywords", "keywords"),
    "url": ("entity_url", "url"),
    "lastChange": ("last_change", "lastChange"),
}
ENTITY_LISTS = {"aliases", "countries", "programs", "datasets", "keywords"}
TRADE_FIELDS = {
    "reporter": ("reporter", "reporterISO", "reporterCode"),
    "partner": ("partner", "partnerISO", "partnerCode", "partner_code", "partner_name"),
    "flow": ("flow", "flowCode"),
    "hs": ("hs_code", "hs", "cmdCode", "product"),
    "frequency": ("frequency", "freq", "freqCode"),
    "metric": ("metric",),
    "unit": ("unit", "currency"),
    "coverage": ("trade_coverage", "coverage"),
}
PROVENANCE_FIELDS = {
    "batchId": ("batch_id", "batchId"),
    "locator": ("locator",),
    "sourceUpdatedAt": ("source_updated_at", "sourceUpdatedAt"),
    "coverage": ("provenance_coverage", "source_coverage", "coverage"),
    "method": ("method",),
}
OBSERVATION_UNITS = {
    "primaryValue": "USD",
    "value_in_euros": "EUR",
    "quantity_in_100kg": "100 kg",
    "value_usd": "USD",
    "value_cny": "CNY",
}


def first(data: dict, *keys: str):
    for key in keys:
        value = data.get(key)
        if value is not None and value != "" and value != []:
            return value
    return None


def text(value) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if type(value) is int:
        return str(value)
    return None


def text_list(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(";")
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(item for raw in value if isinstance(raw, str) and (item := text(raw))))


def explicit_url(value) -> str | None:
    if not isinstance(value, str) or "\\" in value or any(ord(char) <= 32 for char in value):
        return None
    try:
        address = urlsplit(value)
        if address.scheme in {"http", "https"} and address.hostname and address.username is None:
            return value
    except ValueError:
        pass
    return None


def point(period, value) -> dict | None:
    period = text(period)
    if period is None:
        return None
    if value is None:
        return {"period": period, "value": None}
    if type(value) not in {int, float, str}:
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return {"period": period, "value": value} if math.isfinite(value) else None


def single_observation(data: dict, trade: dict) -> dict | None:
    period = first(data, "period", "latest_period", "time")
    indicator = text(data.get("indicators"))
    if "value" in data or "latest_value" in data:
        key = "value" if "value" in data else "latest_value"
        metric = indicator.lower() if indicator else None
    else:
        options = [key for key, unit in OBSERVATION_UNITS.items()
                   if key in data and (not trade.get("unit") or unit == trade["unit"])]
        if trade.get("metric") in options:
            options = [trade["metric"]]
        populated = [key for key in options if data[key] is not None]
        options = populated or options
        if len(options) != 1:
            return None
        key = metric = options[0]
    unit = OBSERVATION_UNITS.get(metric)
    if unit and trade.get("unit", unit) != unit:
        return None
    observation = point(period, data[key])
    if observation and unit:
        trade.setdefault("metric", metric)
        trade.setdefault("unit", unit)
    return observation


def trade_points(data: dict, trade: dict) -> list[dict]:
    points = data.get("points")
    if isinstance(points, list):
        candidates = (point(row.get("period"), row["value"])
                      for row in points if isinstance(row, dict) and "value" in row)
    else:
        periods = first(data, "trade_periods", "periods")
        values = first(data, "trade_values", "values")
        if isinstance(periods, list) and isinstance(values, list) and len(periods) == len(values):
            candidates = (point(period, value) for period, value in zip(periods, values))
        else:
            candidates = [single_observation(data, trade)]
    return [observation for observation in candidates if observation is not None]


def section(data: dict, name: str) -> dict:
    nested = data.get(name)
    return nested if isinstance(nested, dict) else data


def structured_citation(kind: str, facts_json: str | None) -> dict:
    if kind not in {"sanctions_screen", "trade_flow"}:
        return {}
    try:
        payload = json.loads(facts_json or "{}")
    except (ValueError, RecursionError):
        return {}
    if not isinstance(payload, dict):
        return {}
    facts = payload.get("facts", payload)
    if not isinstance(facts, dict):
        return {}

    result = {}
    if kind == "sanctions_screen":
        data = section(facts, "entity")
        entity = {}
        for name, keys in ENTITY_FIELDS.items():
            value = first(data, *keys)
            if name in ENTITY_LISTS:
                value = text_list(value)
            elif name == "url":
                value = explicit_url(value)
            else:
                value = text(value)
            if value:
                entity[name] = value
        if entity:
            result["entity"] = entity
    else:
        data = section(facts, "trade")
        trade = {name: value for name, keys in TRADE_FIELDS.items() if (value := text(first(data, *keys)))}
        points = trade_points(data, trade)
        if points:
            trade["points"] = points
        if trade:
            result["trade"] = trade

    data = section(facts, "provenance")
    provenance = {name: value for name, keys in PROVENANCE_FIELDS.items() if (value := text(first(data, *keys)))}
    if kind == "trade_flow" and data is facts and not first(facts, "provenance_coverage", "source_coverage"):
        provenance.pop("coverage", None)
    if provenance:
        result["provenance"] = provenance
    return result
