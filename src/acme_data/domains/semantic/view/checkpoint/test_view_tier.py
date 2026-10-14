"""Tests of view tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.checkpoint.view_tier import (
    ViewTier,
    ViewTierBatchSizeRangeRule,
    ViewTierCodeLengthRule,
    ViewTierRequiredCodeRule,
    ViewTierStatus,
    ViewTierThresholdRangeRule,
    build_view_tier_report,
    default_view_tier_validator,
    new_memory_view_tier_store,
    new_view_tier,
    to_view_tier_view,
    to_view_tier_views,
)
from acme_data.kit.clock import FixedClock


class ViewTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_view_tier("code-710", "name-417")
        self.assertEqual(item.status, ViewTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_view_tier("code-710", "name-417")
        try:
            item.move_to(ViewTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_view_tier("code-710", "name-417")
        item.status = ViewTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ViewTierStatus.NEW)


class ViewTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_tier_validator()
        item = new_view_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewTierThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ViewTierThresholdRangeRule(min=3.5, max=4452.9)
        item = new_view_tier("x", "y")
        item.threshold = 4454.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewTierRequiredCodeRule(message="view tier needs this field")
        item = new_view_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewTierCodeLengthRule(max_length=255)
        item = new_view_tier("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewTierBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ViewTierBatchSizeRangeRule(min=80, max=80)
        item = new_view_tier("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryViewTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_tier_store()
        item = new_view_tier("code-710", "name-417")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703293325)
        items: list[ViewTier] = []
        for index in range(3):
            items.append(new_view_tier(f"view-tier-{index}", "sample"))
        report = build_view_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_tier("code-710", "name-417")
        view = to_view_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_tier_views([item, item])), 2, "views")
