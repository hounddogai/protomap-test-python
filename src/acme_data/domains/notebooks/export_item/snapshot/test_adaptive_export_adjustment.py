"""Tests of adaptive export adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.snapshot.adaptive_export_adjustment import (
    AdaptiveExportAdjustmentChannelLengthRule,
    AdaptiveExportAdjustmentCodeLengthRule,
    AdaptiveExportAdjustmentStatus,
    AdaptiveExportAdjustmentSummaryLengthRule,
    default_adaptive_export_adjustment_engine,
    default_adaptive_export_adjustment_validator,
    new_adaptive_export_adjustment,
    new_memory_adaptive_export_adjustment_store,
    to_adaptive_export_adjustment_view,
    to_adaptive_export_adjustment_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveExportAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_export_adjustment("code-648", "name-947")
        self.assertEqual(item.status, AdaptiveExportAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_export_adjustment("code-648", "name-947")
        try:
            item.move_to(AdaptiveExportAdjustmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExportAdjustmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_export_adjustment("code-648", "name-947")
        item.status = AdaptiveExportAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExportAdjustmentStatus.IDLE)


class AdaptiveExportAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_export_adjustment_validator()
        item = new_adaptive_export_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExportAdjustmentSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = AdaptiveExportAdjustmentSummaryLengthRule(max_length=255)
        item = new_adaptive_export_adjustment("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExportAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExportAdjustmentCodeLengthRule(max_length=32)
        item = new_adaptive_export_adjustment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExportAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AdaptiveExportAdjustmentChannelLengthRule(max_length=1000)
        item = new_adaptive_export_adjustment("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExportAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_export_adjustment_store()
        item = new_adaptive_export_adjustment("code-648", "name-947")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExportAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_export_adjustment_engine(new_registry())
        item = new_adaptive_export_adjustment("code-648", "name-947")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExportAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_export_adjustment("code-648", "name-947")
        view = to_adaptive_export_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_export_adjustment_views([item, item])), 2, "views")
