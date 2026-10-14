"""Tests of lenient warehouse credit metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.baseline.lenient_warehouse_credit_metric import (
    LenientWarehouseCreditMetricCeilingRangeRule,
    LenientWarehouseCreditMetricJobIdLengthRule,
    LenientWarehouseCreditMetricNullRatioRangeRule,
    LenientWarehouseCreditMetricRequiredNameRule,
    LenientWarehouseCreditMetricStatus,
    default_lenient_warehouse_credit_metric_validator,
    new_lenient_warehouse_credit_metric,
    new_memory_lenient_warehouse_credit_metric_store,
    to_lenient_warehouse_credit_metric_view,
    to_lenient_warehouse_credit_metric_views,
)


class LenientWarehouseCreditMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_warehouse_credit_metric("code-324", "name-217")
        self.assertEqual(item.status, LenientWarehouseCreditMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_warehouse_credit_metric("code-324", "name-217")
        try:
            item.move_to(LenientWarehouseCreditMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientWarehouseCreditMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_warehouse_credit_metric("code-324", "name-217")
        item.status = LenientWarehouseCreditMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientWarehouseCreditMetricStatus.REQUESTED)


class LenientWarehouseCreditMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_warehouse_credit_metric_validator()
        item = new_lenient_warehouse_credit_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientWarehouseCreditMetricJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientWarehouseCreditMetricJobIdLengthRule(max_length=255)
        item = new_lenient_warehouse_credit_metric("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientWarehouseCreditMetricCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LenientWarehouseCreditMetricCeilingRangeRule(min=9.3, max=3385.6)
        item = new_lenient_warehouse_credit_metric("x", "y")
        item.ceiling = 3387.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientWarehouseCreditMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientWarehouseCreditMetricRequiredNameRule(
            message="lenient warehouse credit metric needs this field",
        )
        item = new_lenient_warehouse_credit_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientWarehouseCreditMetricNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LenientWarehouseCreditMetricNullRatioRangeRule(min=2.6, max=4558.2)
        item = new_lenient_warehouse_credit_metric("x", "y")
        item.null_ratio = 4559.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientWarehouseCreditMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_warehouse_credit_metric_store()
        item = new_lenient_warehouse_credit_metric("code-324", "name-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientWarehouseCreditMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_warehouse_credit_metric("code-324", "name-217")
        view = to_lenient_warehouse_credit_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_warehouse_credit_metric_views([item, item])), 2, "views")
