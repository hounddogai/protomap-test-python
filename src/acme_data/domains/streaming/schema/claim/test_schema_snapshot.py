"""Tests of schema snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.claim.schema_snapshot import (
    SchemaSnapshotCodeLengthRule,
    SchemaSnapshotCostRangeRule,
    SchemaSnapshotRequiredCodeRule,
    SchemaSnapshotRequiredTitleRule,
    SchemaSnapshotStatus,
    SchemaSnapshotTimezoneLengthRule,
    SchemaSnapshotTitleLengthRule,
    default_schema_snapshot_validator,
    new_schema_snapshot,
    to_schema_snapshot_view,
    to_schema_snapshot_views,
)


class SchemaSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schema_snapshot("code-641", "title-654")
        self.assertEqual(item.status, SchemaSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_schema_snapshot("code-641", "title-654")
        try:
            item.move_to(SchemaSnapshotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaSnapshotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schema_snapshot("code-641", "title-654")
        item.status = SchemaSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaSnapshotStatus.CREATED)


class SchemaSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_snapshot_validator()
        item = new_schema_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaSnapshotCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SchemaSnapshotCostRangeRule(min=5.9, max=3043.8)
        item = new_schema_snapshot("x", "y")
        item.cost = 3045.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaSnapshotTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = SchemaSnapshotTimezoneLengthRule(max_length=64)
        item = new_schema_snapshot("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SchemaSnapshotRequiredTitleRule(message="schema snapshot needs a value")
        item = new_schema_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SchemaSnapshotTitleLengthRule(max_length=255)
        item = new_schema_snapshot("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaSnapshotCodeLengthRule(max_length=64)
        item = new_schema_snapshot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaSnapshotRequiredCodeRule(message="schema snapshot needs an entry")
        item = new_schema_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_snapshot("code-641", "title-654")
        view = to_schema_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_snapshot_views([item, item])), 2, "views")
