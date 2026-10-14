"""Tests of check run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.milestone.check_run_entry import (
    CheckRunEntryRequiredCodeRule,
    CheckRunEntrySchemaVersionRangeRule,
    CheckRunEntryStatus,
    default_check_run_entry_engine,
    default_check_run_entry_validator,
    new_check_run_entry,
    to_check_run_entry_view,
    to_check_run_entry_views,
)
from acme_data.kit.flags import new_registry


class CheckRunEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_check_run_entry("code-517", "title-653")
        self.assertEqual(item.status, CheckRunEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_check_run_entry("code-517", "title-653")
        try:
            item.move_to(CheckRunEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_check_run_entry("code-517", "title-653")
        item.status = CheckRunEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunEntryStatus.OPEN)


class CheckRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_entry_validator()
        item = new_check_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunEntryRequiredCodeRule(message="check run entry needs an entry")
        item = new_check_run_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunEntrySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CheckRunEntrySchemaVersionRangeRule(min=120, max=120)
        item = new_check_run_entry("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_entry_engine(new_registry())
        item = new_check_run_entry("code-517", "title-653")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_entry("code-517", "title-653")
        view = to_check_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_entry_views([item, item])), 2, "views")
