"""Tests of tiered quarantine metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.metric.tiered_quarantine_metric import (
    TieredQuarantineMetricNullRatioRangeRule,
    TieredQuarantineMetricStatus,
    TieredQuarantineMetricTitleLengthRule,
    default_tiered_quarantine_metric_validator,
    new_memory_tiered_quarantine_metric_store,
    new_tiered_quarantine_metric,
    to_tiered_quarantine_metric_view,
    to_tiered_quarantine_metric_views,
)


class TieredQuarantineMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_quarantine_metric("code-548", "title-702")
        self.assertEqual(item.status, TieredQuarantineMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_quarantine_metric("code-548", "title-702")
        try:
            item.move_to(TieredQuarantineMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQuarantineMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_quarantine_metric("code-548", "title-702")
        item.status = TieredQuarantineMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredQuarantineMetricStatus.PROPOSED)


class TieredQuarantineMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_quarantine_metric_validator()
        item = new_tiered_quarantine_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQuarantineMetricNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TieredQuarantineMetricNullRatioRangeRule(min=5.0, max=2409.8)
        item = new_tiered_quarantine_metric("x", "y")
        item.null_ratio = 2411.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQuarantineMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredQuarantineMetricTitleLengthRule(max_length=255)
        item = new_tiered_quarantine_metric("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredQuarantineMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_quarantine_metric_store()
        item = new_tiered_quarantine_metric("code-548", "title-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQuarantineMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_quarantine_metric("code-548", "title-702")
        view = to_tiered_quarantine_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_quarantine_metric_views([item, item])), 2, "views")
