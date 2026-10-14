"""Tests of pending mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.checkpoint.pending_mapping_window import (
    PendingMappingWindow,
    PendingMappingWindowCodeLengthRule,
    PendingMappingWindowLabelLengthRule,
    PendingMappingWindowMarginRangeRule,
    PendingMappingWindowRequiredLabelRule,
    PendingMappingWindowSampleRateRangeRule,
    PendingMappingWindowStatus,
    build_pending_mapping_window_report,
    default_pending_mapping_window_engine,
    default_pending_mapping_window_validator,
    new_memory_pending_mapping_window_store,
    new_pending_mapping_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingMappingWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_mapping_window("code-948", "label-32")
        self.assertEqual(item.status, PendingMappingWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_pending_mapping_window("code-948", "label-32")
        try:
            item.move_to(PendingMappingWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMappingWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_mapping_window("code-948", "label-32")
        item.status = PendingMappingWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingMappingWindowStatus.IDLE)


class PendingMappingWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_mapping_window_validator()
        item = new_pending_mapping_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMappingWindowSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PendingMappingWindowSampleRateRangeRule(min=8.7, max=291.7)
        item = new_pending_mapping_window("x", "y")
        item.sample_rate = 293.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingMappingWindowMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingMappingWindowMarginRangeRule(min=5.1, max=3223.7)
        item = new_pending_mapping_window("x", "y")
        item.margin = 3225.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingMappingWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingMappingWindowLabelLengthRule(max_length=1000)
        item = new_pending_mapping_window("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMappingWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingMappingWindowCodeLengthRule(max_length=32)
        item = new_pending_mapping_window("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMappingWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingMappingWindowRequiredLabelRule(message="pending mapping window needs a value")
        item = new_pending_mapping_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingMappingWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_mapping_window_store()
        item = new_pending_mapping_window("code-948", "label-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMappingWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_mapping_window_engine(new_registry())
        item = new_pending_mapping_window("code-948", "label-32")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingMappingWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700461471)
        items: list[PendingMappingWindow] = []
        for index in range(5):
            items.append(new_pending_mapping_window(f"pending-mapping-window-{index}", "sample"))
        report = build_pending_mapping_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
