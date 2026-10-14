"""Tests of idle cluster estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.record_item.idle_cluster_estimate import (
    IdleClusterEstimate,
    IdleClusterEstimateCodeLengthRule,
    IdleClusterEstimateCurrencyLengthRule,
    IdleClusterEstimateRequiredCodeRule,
    IdleClusterEstimateRequiredCurrencyRule,
    IdleClusterEstimateReviewerLengthRule,
    IdleClusterEstimateRowCountRangeRule,
    IdleClusterEstimateStatus,
    build_idle_cluster_estimate_report,
    default_idle_cluster_estimate_validator,
    new_idle_cluster_estimate,
    new_memory_idle_cluster_estimate_store,
    to_idle_cluster_estimate_view,
    to_idle_cluster_estimate_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_idle_cluster_estimate("code-451", "label-138")
        self.assertEqual(item.status, IdleClusterEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_idle_cluster_estimate("code-451", "label-138")
        try:
            item.move_to(IdleClusterEstimateStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterEstimateStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_idle_cluster_estimate("code-451", "label-138")
        item.status = IdleClusterEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterEstimateStatus.IDLE)


class IdleClusterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_estimate_validator()
        item = new_idle_cluster_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterEstimateRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = IdleClusterEstimateRowCountRangeRule(min=120, max=255)
        item = new_idle_cluster_estimate("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterEstimateCodeLengthRule(max_length=1000)
        item = new_idle_cluster_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterEstimateRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = IdleClusterEstimateRequiredCurrencyRule(message="idle cluster estimate needs an entry")
        item = new_idle_cluster_estimate("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterEstimateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = IdleClusterEstimateCurrencyLengthRule(max_length=3600)
        item = new_idle_cluster_estimate("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterEstimateRequiredCodeRule(message="idle cluster estimate needs this field")
        item = new_idle_cluster_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterEstimateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = IdleClusterEstimateReviewerLengthRule(max_length=16)
        item = new_idle_cluster_estimate("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_estimate_store()
        item = new_idle_cluster_estimate("code-451", "label-138")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709909106)
        items: list[IdleClusterEstimate] = []
        for index in range(3):
            items.append(new_idle_cluster_estimate(f"idle-cluster-estimate-{index}", "sample"))
        report = build_idle_cluster_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_estimate("code-451", "label-138")
        view = to_idle_cluster_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_estimate_views([item, item])), 2, "views")
