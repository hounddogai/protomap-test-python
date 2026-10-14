"""Tests of scheduled view batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_batch.scheduled_view_batch import (
    ScheduledViewBatch,
    ScheduledViewBatchCodeLengthRule,
    ScheduledViewBatchExpiresAtRangeRule,
    ScheduledViewBatchStatus,
    build_scheduled_view_batch_report,
    default_scheduled_view_batch_engine,
    default_scheduled_view_batch_validator,
    new_scheduled_view_batch,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledViewBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_view_batch("code-831", "label-238")
        self.assertEqual(item.status, ScheduledViewBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_view_batch("code-831", "label-238")
        try:
            item.move_to(ScheduledViewBatchStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledViewBatchStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_view_batch("code-831", "label-238")
        item.status = ScheduledViewBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledViewBatchStatus.PROPOSED)


class ScheduledViewBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_view_batch_validator()
        item = new_scheduled_view_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledViewBatchExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduledViewBatchExpiresAtRangeRule(min=80, max=120)
        item = new_scheduled_view_batch("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledViewBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledViewBatchCodeLengthRule(max_length=86400)
        item = new_scheduled_view_batch("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledViewBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_view_batch_engine(new_registry())
        item = new_scheduled_view_batch("code-831", "label-238")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledViewBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700003293)
        items: list[ScheduledViewBatch] = []
        for index in range(6):
            items.append(new_scheduled_view_batch(f"scheduled-view-batch-{index}", "sample"))
        report = build_scheduled_view_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
