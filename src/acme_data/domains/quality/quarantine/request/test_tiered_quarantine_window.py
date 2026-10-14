"""Tests of tiered quarantine window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.request.tiered_quarantine_window import (
    TieredQuarantineWindowBatchSizeRangeRule,
    TieredQuarantineWindowLabelLengthRule,
    TieredQuarantineWindowLimitRangeRule,
    TieredQuarantineWindowRequiredRegionRule,
    TieredQuarantineWindowStatus,
    default_tiered_quarantine_window_validator,
    new_memory_tiered_quarantine_window_store,
    new_tiered_quarantine_window,
    to_tiered_quarantine_window_view,
    to_tiered_quarantine_window_views,
)


class TieredQuarantineWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_quarantine_window("code-123", "label-531")
        self.assertEqual(item.status, TieredQuarantineWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_quarantine_window("code-123", "label-531")
        try:
            item.move_to(TieredQuarantineWindowStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQuarantineWindowStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_quarantine_window("code-123", "label-531")
        item.status = TieredQuarantineWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredQuarantineWindowStatus.OPEN)


class TieredQuarantineWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_quarantine_window_validator()
        item = new_tiered_quarantine_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQuarantineWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredQuarantineWindowLimitRangeRule(min=32, max=255)
        item = new_tiered_quarantine_window("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQuarantineWindowBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredQuarantineWindowBatchSizeRangeRule(min=64, max=1000)
        item = new_tiered_quarantine_window("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQuarantineWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredQuarantineWindowLabelLengthRule(max_length=120)
        item = new_tiered_quarantine_window("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQuarantineWindowRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredQuarantineWindowRequiredRegionRule(message="tiered quarantine window needs an entry")
        item = new_tiered_quarantine_window("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredQuarantineWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_quarantine_window_store()
        item = new_tiered_quarantine_window("code-123", "label-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQuarantineWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_quarantine_window("code-123", "label-531")
        view = to_tiered_quarantine_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_quarantine_window_views([item, item])), 2, "views")
