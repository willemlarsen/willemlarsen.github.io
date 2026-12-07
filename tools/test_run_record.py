import json
import tempfile
import unittest
from pathlib import Path

from run_record import SCHEMA_PATH, record_problems
from test_release import CRANE_BAD_DATE_POST, RELEASED_RECORD, _disk_full_when_writing, _recorded_run

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
FOUR_OUTCOMES = ["released", "nothing due", "invalid queue", "copy failed"]


def _without(record, field):
    return {name: value for name, value in record.items() if name != field}


def _real_record(cli_options):
    with tempfile.TemporaryDirectory() as temp:
        _, record = _recorded_run(Path(temp, "run.json"), **cli_options)
    return record


class RunRecordContractTest(unittest.TestCase):
    def test_records_from_all_four_outcomes_validate_against_the_schema_1_file_and_a_broken_record_fails_with_a_named_problem(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        real = [
            _real_record({}),
            _real_record({"now": "2026-12-07T05:17:00-08:00"}),
            _real_record({"add_to_queue": CRANE_BAD_DATE_POST}),
            _real_record({"copyfile": _disk_full_when_writing("a.jpg")}),
        ]
        broken = (
            ("missing errors", _without(RELEASED_RECORD, "errors"), ['record: missing "errors"']),
            (
                "outcome oops",
                RELEASED_RECORD | {"outcome": "oops"},
                ['record.outcome: "oops" is not one of "released", "nothing due", "invalid queue", "invalid input", "copy failed", "crashed"'],
            ),
            ("an extra field", RELEASED_RECORD | {"attempts": 2}, ['record: unexpected field "attempts"']),
            ("schema 2", RELEASED_RECORD | {"schema": 2}, ["record.schema: 2 is not 1"]),
            ("schema true, which Python counts as 1", RELEASED_RECORD | {"schema": True}, ["record.schema: expected integer, got bool"]),
            ("a released entry that is not a string", RELEASED_RECORD | {"released": [7]}, ["record.released[0]: expected string, got int"]),
            (
                "a held date that is not an extended YYYY-MM-DD date",
                RELEASED_RECORD | {"held": [{"path": "posts/a.txt", "date": "2026-13-01"}, {"path": "posts/b.txt", "date": "20261207"}]},
                ['record.held[0].date: "2026-13-01" is not a date', 'record.held[1].date: "20261207" is not a date'],
            ),
            (
                "a held entry naming its date by another key",
                RELEASED_RECORD | {"held": [{"path": "posts/a.txt", "when": "2026-11-07"}]},
                ['record.held[0]: missing "date"', 'record.held[0]: unexpected field "when"'],
            ),
            (
                "a start time with no offset",
                RELEASED_RECORD | {"started": "2026-12-07T06:17:00"},
                ['record.started: "2026-12-07T06:17:00" is not a date-time'],
            ),
            ("a negative duration", RELEASED_RECORD | {"duration_seconds": -1}, ["record.duration_seconds: -1 is below 0"]),
        )

        real_problems = [record_problems(record) for record in real]
        broken_problems = [record_problems(record) for _, record, _ in broken]

        with self.subTest("the schema file is draft 2020-12, schema 1, and requires every field c21 writes"):
            self.assertEqual(
                (schema["$schema"], schema["properties"]["schema"]["const"], schema["required"]),
                (DRAFT_2020_12, 1, list(RELEASED_RECORD)),
            )
        with self.subTest("a real record from each of the four outcomes validates"):
            self.assertEqual(([record["outcome"] for record in real], real_problems), (FOUR_OUTCOMES, [[]] * 4))
        for (label, _, problems), found in zip(broken, broken_problems):
            with self.subTest(label):
                self.assertEqual(found, problems)


if __name__ == "__main__":
    unittest.main()
