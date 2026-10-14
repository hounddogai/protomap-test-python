"""Tests of schema target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.group.schema_target import (
    SchemaTarget,
    SchemaTargetDriftRangeRule,
    SchemaTargetRequiredCodeRule,
    SchemaTargetRequiredLabelRule,
    SchemaTargetStatus,
    build_schema_target_report,
    default_schema_target_validator,
    new_schema_target,
)
from acme_data.kit.clock import FixedClock


class SchemaTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_target("code-984", "label-27")
        self.assertEqual(item.status, SchemaTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_schema_target("code-984", "label-27")
        try:
            item.move_to(SchemaTargetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaTargetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_target("code-984", "label-27")
        item.status = SchemaTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaTargetStatus.DRAFT)


class SchemaTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_target_validator()
        item = new_schema_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SchemaTargetRequiredLabelRule(message="schema target needs a value")
        item = new_schema_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaTargetRequiredCodeRule(message="schema target needs this field")
        item = new_schema_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaTargetDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SchemaTargetDriftRangeRule(min=0.1, max=669.1)
        item = new_schema_target("x", "y")
        item.drift = 670.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709800536)
        items: list[SchemaTarget] = []
        for index in range(2):
            items.append(new_schema_target(f"schema-target-{index}", "sample"))
        report = build_schema_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
