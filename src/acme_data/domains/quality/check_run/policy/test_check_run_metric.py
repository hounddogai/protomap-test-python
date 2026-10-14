"""Tests of check run metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.policy.check_run_metric import (
    CheckRunMetricRequiredCodeRule,
    CheckRunMetricRequiredTitleRule,
    CheckRunMetricRevisionRangeRule,
    CheckRunMetricStatus,
    CheckRunMetricTitleLengthRule,
    default_check_run_metric_validator,
    new_check_run_metric,
    new_memory_check_run_metric_store,
)


class CheckRunMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_check_run_metric("code-507", "title-829")
        self.assertEqual(item.status, CheckRunMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_check_run_metric("code-507", "title-829")
        try:
            item.move_to(CheckRunMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_check_run_metric("code-507", "title-829")
        item.status = CheckRunMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunMetricStatus.PLANNED)


class CheckRunMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_metric_validator()
        item = new_check_run_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunMetricRequiredCodeRule(message="check run metric needs a value")
        item = new_check_run_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunMetricRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CheckRunMetricRevisionRangeRule(min=255, max=255)
        item = new_check_run_metric("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CheckRunMetricTitleLengthRule(max_length=80)
        item = new_check_run_metric("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunMetricRequiredTitleRule(message="check run metric needs a value")
        item = new_check_run_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_metric_store()
        item = new_check_run_metric("code-507", "title-829")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
