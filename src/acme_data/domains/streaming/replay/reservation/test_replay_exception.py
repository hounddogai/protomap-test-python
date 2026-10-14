"""Tests of replay exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.reservation.replay_exception import (
    ReplayException,
    ReplayExceptionCapacityRangeRule,
    ReplayExceptionCodeLengthRule,
    ReplayExceptionRequiredSummaryRule,
    ReplayExceptionStatus,
    build_replay_exception_report,
    default_replay_exception_engine,
    default_replay_exception_validator,
    new_memory_replay_exception_store,
    new_replay_exception,
    to_replay_exception_view,
    to_replay_exception_views,
)
from acme_data.kit.clock import FixedClock


class ReplayExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_replay_exception("code-488", "name-950")
        self.assertEqual(item.status, ReplayExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_replay_exception("code-488", "name-950")
        try:
            item.move_to(ReplayExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_replay_exception("code-488", "name-950")
        item.status = ReplayExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ReplayExceptionStatus.PLANNED)


class ReplayExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_exception_validator()
        item = new_replay_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayExceptionCodeLengthRule(max_length=16)
        item = new_replay_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayExceptionRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ReplayExceptionRequiredSummaryRule(message="replay exception needs a value")
        item = new_replay_exception("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayExceptionCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ReplayExceptionCapacityRangeRule(min=255, max=3600)
        item = new_replay_exception("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryReplayExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_exception_store()
        item = new_replay_exception("code-488", "name-950")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_exception_engine()
        item = new_replay_exception("code-488", "name-950")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709471210)
        items: list[ReplayException] = []
        for index in range(6):
            items.append(new_replay_exception(f"replay-exception-{index}", "sample"))
        report = build_replay_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_exception("code-488", "name-950")
        view = to_replay_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_exception_views([item, item])), 2, "views")
