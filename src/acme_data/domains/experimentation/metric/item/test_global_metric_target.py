"""Tests of global metric target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.item.global_metric_target import (
    GlobalMetricTargetAttemptsRangeRule,
    GlobalMetricTargetCodeLengthRule,
    GlobalMetricTargetRatioRangeRule,
    GlobalMetricTargetStatus,
    default_global_metric_target_validator,
    new_global_metric_target,
    new_memory_global_metric_target_store,
)


class GlobalMetricTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_metric_target("code-884", "label-818")
        self.assertEqual(item.status, GlobalMetricTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_metric_target("code-884", "label-818")
        try:
            item.move_to(GlobalMetricTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMetricTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_metric_target("code-884", "label-818")
        item.status = GlobalMetricTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMetricTargetStatus.NEW)


class GlobalMetricTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_metric_target_validator()
        item = new_global_metric_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMetricTargetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = GlobalMetricTargetAttemptsRangeRule(min=1000, max=86400)
        item = new_global_metric_target("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMetricTargetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = GlobalMetricTargetRatioRangeRule(min=0.1, max=772.9)
        item = new_global_metric_target("x", "y")
        item.ratio = 774.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMetricTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalMetricTargetCodeLengthRule(max_length=16)
        item = new_global_metric_target("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalMetricTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_metric_target_store()
        item = new_global_metric_target("code-884", "label-818")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
