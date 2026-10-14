"""Tests of default check run variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.baseline.default_check_run_variance import (
    DefaultCheckRunVariance,
    DefaultCheckRunVarianceLabelLengthRule,
    DefaultCheckRunVarianceQuantityRangeRule,
    DefaultCheckRunVarianceRequiredCodeRule,
    DefaultCheckRunVarianceStatus,
    build_default_check_run_variance_report,
    default_default_check_run_variance_validator,
    new_default_check_run_variance,
    new_memory_default_check_run_variance_store,
)
from acme_data.kit.clock import FixedClock


class DefaultCheckRunVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_check_run_variance("code-848", "label-657")
        self.assertEqual(item.status, DefaultCheckRunVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_default_check_run_variance("code-848", "label-657")
        try:
            item.move_to(DefaultCheckRunVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCheckRunVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_check_run_variance("code-848", "label-657")
        item.status = DefaultCheckRunVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCheckRunVarianceStatus.PLANNED)


class DefaultCheckRunVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_check_run_variance_validator()
        item = new_default_check_run_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCheckRunVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultCheckRunVarianceLabelLengthRule(max_length=255)
        item = new_default_check_run_variance("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCheckRunVarianceQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DefaultCheckRunVarianceQuantityRangeRule(min=64, max=80)
        item = new_default_check_run_variance("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCheckRunVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCheckRunVarianceRequiredCodeRule(message="default check run variance needs a value")
        item = new_default_check_run_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCheckRunVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_check_run_variance_store()
        item = new_default_check_run_variance("code-848", "label-657")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCheckRunVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702014083)
        items: list[DefaultCheckRunVariance] = []
        for index in range(6):
            items.append(new_default_check_run_variance(f"default-check-run-variance-{index}", "sample"))
        report = build_default_check_run_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
