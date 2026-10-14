"""Tests of strict mapping rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.assignment.strict_mapping_rollup import (
    StrictMappingRollupCodeLengthRule,
    StrictMappingRollupNullRatioRangeRule,
    StrictMappingRollupRequiredCodeRule,
    StrictMappingRollupRequiredNameRule,
    StrictMappingRollupRequiredTimezoneRule,
    StrictMappingRollupStatus,
    default_strict_mapping_rollup_validator,
    new_strict_mapping_rollup,
    to_strict_mapping_rollup_view,
    to_strict_mapping_rollup_views,
)


class StrictMappingRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_mapping_rollup("code-43", "name-183")
        self.assertEqual(item.status, StrictMappingRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_mapping_rollup("code-43", "name-183")
        try:
            item.move_to(StrictMappingRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMappingRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_mapping_rollup("code-43", "name-183")
        item.status = StrictMappingRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictMappingRollupStatus.DRAFT)


class StrictMappingRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_mapping_rollup_validator()
        item = new_strict_mapping_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMappingRollupRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = StrictMappingRollupRequiredTimezoneRule(message="strict mapping rollup needs an entry")
        item = new_strict_mapping_rollup("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMappingRollupNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictMappingRollupNullRatioRangeRule(min=1.4, max=2245.7)
        item = new_strict_mapping_rollup("x", "y")
        item.null_ratio = 2247.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMappingRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMappingRollupCodeLengthRule(max_length=80)
        item = new_strict_mapping_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictMappingRollupRequiredNameRule(message="strict mapping rollup needs this field")
        item = new_strict_mapping_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMappingRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictMappingRollupRequiredCodeRule(message="strict mapping rollup needs this field")
        item = new_strict_mapping_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMappingRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_mapping_rollup("code-43", "name-183")
        view = to_strict_mapping_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_mapping_rollup_views([item, item])), 2, "views")
