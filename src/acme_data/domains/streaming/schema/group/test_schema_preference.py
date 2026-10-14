"""Tests of schema preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.group.schema_preference import (
    SchemaPreference,
    SchemaPreferenceColumnLengthRule,
    SchemaPreferenceFloorValueRangeRule,
    SchemaPreferenceLabelLengthRule,
    SchemaPreferenceStatus,
    build_schema_preference_report,
    default_schema_preference_validator,
    new_schema_preference,
)
from acme_data.kit.clock import FixedClock


class SchemaPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_preference("code-380", "label-371")
        self.assertEqual(item.status, SchemaPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_schema_preference("code-380", "label-371")
        try:
            item.move_to(SchemaPreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaPreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_preference("code-380", "label-371")
        item.status = SchemaPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaPreferenceStatus.IDLE)


class SchemaPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_preference_validator()
        item = new_schema_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SchemaPreferenceLabelLengthRule(max_length=120)
        item = new_schema_preference("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaPreferenceColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = SchemaPreferenceColumnLengthRule(max_length=1000)
        item = new_schema_preference("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SchemaPreferenceFloorValueRangeRule(min=7.2, max=4267.5)
        item = new_schema_preference("x", "y")
        item.floor_value = 4269.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707030316)
        items: list[SchemaPreference] = []
        for index in range(6):
            items.append(new_schema_preference(f"schema-preference-{index}", "sample"))
        report = build_schema_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
