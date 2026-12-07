import json
from datetime import date, datetime
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("run_record.schema.json")
JSON_TYPES = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
}


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def record_problems(record, schema=None):
    return _problems(record, schema or load_schema(), "record")


def _problems(value, rules, path):
    if type(value) not in JSON_TYPES[rules["type"]]:
        return [f"{path}: expected {rules['type']}, got {type(value).__name__}"]
    return _keyword_problems(value, rules, path)


def _keyword_problems(value, rules, path):
    return [problem for check in _checks_named_in(rules) for problem in check(value, rules, path)]


def _checks_named_in(rules):
    return [check for keyword, check in CHECKS.items() if keyword in rules]


def _const(value, rules, path):
    return [] if value == rules["const"] else [f"{path}: {json.dumps(value)} is not {json.dumps(rules['const'])}"]


def _enum(value, rules, path):
    allowed = ", ".join(map(json.dumps, rules["enum"]))
    return [] if value in rules["enum"] else [f"{path}: {json.dumps(value)} is not one of {allowed}"]


def _required(value, rules, path):
    return [f"{path}: missing {json.dumps(name)}" for name in rules["required"] if name not in value]


def _no_additional(value, rules, path):
    extras = [] if rules["additionalProperties"] else sorted(set(value) - set(rules["properties"]))
    return [f"{path}: unexpected field {json.dumps(name)}" for name in extras]


def _properties(value, rules, path):
    named = rules["properties"]
    return [problem for name in named if name in value for problem in _problems(value[name], named[name], f"{path}.{name}")]


def _items(value, rules, path):
    return [problem for index, item in enumerate(value) for problem in _problems(item, rules["items"], f"{path}[{index}]")]


def _minimum(value, rules, path):
    return [] if value >= rules["minimum"] else [f"{path}: {value} is below {rules['minimum']}"]


def _format(value, rules, path):
    name = rules["format"]
    return [] if FORMATS[name](value) else [f"{path}: {json.dumps(value)} is not a {name}"]


def _is_date(text):
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _is_date_time(text):
    try:
        return datetime.fromisoformat(text).tzinfo is not None
    except ValueError:
        return False


FORMATS = {"date": _is_date, "date-time": _is_date_time}
CHECKS = {
    "const": _const,
    "enum": _enum,
    "required": _required,
    "additionalProperties": _no_additional,
    "properties": _properties,
    "items": _items,
    "minimum": _minimum,
    "format": _format,
}
