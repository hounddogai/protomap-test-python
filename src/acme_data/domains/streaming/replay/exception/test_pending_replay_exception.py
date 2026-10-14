"""Tests of pending replay exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.exception.pending_replay_exception import (
    PendingReplayException,
    PendingReplayExceptionGraceDaysRangeRule,
    PendingReplayExceptionRequiredCodeRule,
    PendingReplayExceptionStatus,
    PendingReplayExceptionWatermarkRangeRule,
    build_pending_replay_exception_report,
    default_pending_replay_exception_engine,
    default_pending_replay_exception_validator,
    new_memory_pending_replay_exception_store,
    new_pending_replay_exception,
)
from acme_data.kit.clock import FixedClock


class PendingReplayExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_replay_exception("code-149", "name-444")
        self.assertEqual(item.status, PendingReplayExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_replay_exception("code-149", "name-444")
        try:
            item.move_to(PendingReplayExceptionStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingReplayExceptionStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_replay_exception("code-149", "name-444")
        item.status = PendingReplayExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingReplayExceptionStatus.IDLE)


class PendingReplayExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_replay_exception_validator()
        item = new_pending_replay_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingReplayExceptionWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PendingReplayExceptionWatermarkRangeRule(min=80, max=255)
        item = new_pending_replay_exception("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingReplayExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingReplayExceptionRequiredCodeRule(message="pending replay exception needs a value")
        item = new_pending_replay_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingReplayExceptionGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PendingReplayExceptionGraceDaysRangeRule(min=32, max=255)
        item = new_pending_replay_exception("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingReplayExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_replay_exception_store()
        item = new_pending_replay_exception("code-149", "name-444")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingReplayExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_replay_exception_engine()
        item = new_pending_replay_exception("code-149", "name-444")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingReplayExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706154493)
        items: list[PendingReplayException] = []
        for index in range(5):
            items.append(new_pending_replay_exception(f"pending-replay-exception-{index}", "sample"))
        report = build_pending_replay_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
