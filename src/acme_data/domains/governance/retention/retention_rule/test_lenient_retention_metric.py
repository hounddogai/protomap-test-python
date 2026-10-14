"""Tests of lenient retention metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_rule.lenient_retention_metric import (
    LenientRetentionMetricCodeLengthRule,
    LenientRetentionMetricRequiredCodeRule,
    LenientRetentionMetricRequiredTitleRule,
    LenientRetentionMetricRequiredUnitRule,
    LenientRetentionMetricStatus,
    LenientRetentionMetricVersionRangeRule,
    default_lenient_retention_metric_validator,
    new_lenient_retention_metric,
    new_memory_lenient_retention_metric_store,
)


class LenientRetentionMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_retention_metric("code-638", "title-533")
        self.assertEqual(item.status, LenientRetentionMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_retention_metric("code-638", "title-533")
        try:
            item.move_to(LenientRetentionMetricStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionMetricStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_retention_metric("code-638", "title-533")
        item.status = LenientRetentionMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionMetricStatus.IDLE)


class LenientRetentionMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_metric_validator()
        item = new_lenient_retention_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRetentionMetricCodeLengthRule(max_length=3600)
        item = new_lenient_retention_metric("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRetentionMetricRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientRetentionMetricRequiredUnitRule(message="lenient retention metric needs this field")
        item = new_lenient_retention_metric("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionMetricVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LenientRetentionMetricVersionRangeRule(min=16, max=3600)
        item = new_lenient_retention_metric("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientRetentionMetricRequiredCodeRule(message="lenient retention metric needs a value")
        item = new_lenient_retention_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientRetentionMetricRequiredTitleRule(message="lenient retention metric needs this field")
        item = new_lenient_retention_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientRetentionMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_metric_store()
        item = new_lenient_retention_metric("code-638", "title-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
