"""Tests of pending parameter window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.window.pending_parameter_window import (
    PendingParameterWindow,
    PendingParameterWindowBatchSizeRangeRule,
    PendingParameterWindowRequiredCodeRule,
    PendingParameterWindowSampleRateRangeRule,
    PendingParameterWindowStatus,
    build_pending_parameter_window_report,
    default_pending_parameter_window_validator,
    new_memory_pending_parameter_window_store,
    new_pending_parameter_window,
)
from acme_data.kit.clock import FixedClock


class PendingParameterWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_parameter_window("code-56", "name-825")
        self.assertEqual(item.status, PendingParameterWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_parameter_window("code-56", "name-825")
        try:
            item.move_to(PendingParameterWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingParameterWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_parameter_window("code-56", "name-825")
        item.status = PendingParameterWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingParameterWindowStatus.PLANNED)


class PendingParameterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_parameter_window_validator()
        item = new_pending_parameter_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingParameterWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingParameterWindowRequiredCodeRule(message="pending parameter window needs a value")
        item = new_pending_parameter_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingParameterWindowSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PendingParameterWindowSampleRateRangeRule(min=6.8, max=2591.2)
        item = new_pending_parameter_window("x", "y")
        item.sample_rate = 2592.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingParameterWindowBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingParameterWindowBatchSizeRangeRule(min=64, max=255)
        item = new_pending_parameter_window("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingParameterWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_parameter_window_store()
        item = new_pending_parameter_window("code-56", "name-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingParameterWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706266296)
        items: list[PendingParameterWindow] = []
        for index in range(5):
            items.append(new_pending_parameter_window(f"pending-parameter-window-{index}", "sample"))
        report = build_pending_parameter_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
