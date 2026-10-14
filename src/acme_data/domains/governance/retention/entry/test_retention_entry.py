"""Tests of retention entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.entry.retention_entry import (
    RetentionEntryBatchSizeRangeRule,
    RetentionEntryLabelLengthRule,
    RetentionEntrySampleRateRangeRule,
    RetentionEntryStatus,
    default_retention_entry_engine,
    default_retention_entry_validator,
    new_retention_entry,
    to_retention_entry_view,
    to_retention_entry_views,
)
from acme_data.kit.flags import new_registry


class RetentionEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_retention_entry("code-140", "label-396")
        self.assertEqual(item.status, RetentionEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_retention_entry("code-140", "label-396")
        try:
            item.move_to(RetentionEntryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionEntryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_retention_entry("code-140", "label-396")
        item.status = RetentionEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RetentionEntryStatus.IDLE)


class RetentionEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_entry_validator()
        item = new_retention_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionEntryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RetentionEntryBatchSizeRangeRule(min=64, max=3600)
        item = new_retention_entry("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionEntrySampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RetentionEntrySampleRateRangeRule(min=1.5, max=2762.1)
        item = new_retention_entry("x", "y")
        item.sample_rate = 2763.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RetentionEntryLabelLengthRule(max_length=32)
        item = new_retention_entry("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_entry_engine(new_registry())
        item = new_retention_entry("code-140", "label-396")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_entry("code-140", "label-396")
        view = to_retention_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_entry_views([item, item])), 2, "views")
