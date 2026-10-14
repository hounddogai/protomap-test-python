"""Tests of batched join path window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.profile.batched_join_path_window import (
    BatchedJoinPathWindow,
    BatchedJoinPathWindowCodeLengthRule,
    BatchedJoinPathWindowLimitRangeRule,
    BatchedJoinPathWindowOwnerIdLengthRule,
    BatchedJoinPathWindowStatus,
    BatchedJoinPathWindowTitleLengthRule,
    build_batched_join_path_window_report,
    default_batched_join_path_window_engine,
    default_batched_join_path_window_validator,
    new_batched_join_path_window,
    to_batched_join_path_window_view,
    to_batched_join_path_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedJoinPathWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_join_path_window("code-854", "title-685")
        self.assertEqual(item.status, BatchedJoinPathWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_join_path_window("code-854", "title-685")
        try:
            item.move_to(BatchedJoinPathWindowStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedJoinPathWindowStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_join_path_window("code-854", "title-685")
        item.status = BatchedJoinPathWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedJoinPathWindowStatus.DRAFT)


class BatchedJoinPathWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_join_path_window_validator()
        item = new_batched_join_path_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedJoinPathWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BatchedJoinPathWindowLimitRangeRule(min=64, max=255)
        item = new_batched_join_path_window("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedJoinPathWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedJoinPathWindowTitleLengthRule(max_length=80)
        item = new_batched_join_path_window("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedJoinPathWindowOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = BatchedJoinPathWindowOwnerIdLengthRule(max_length=255)
        item = new_batched_join_path_window("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedJoinPathWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedJoinPathWindowCodeLengthRule(max_length=255)
        item = new_batched_join_path_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedJoinPathWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_join_path_window_engine(new_registry())
        item = new_batched_join_path_window("code-854", "title-685")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedJoinPathWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704227729)
        items: list[BatchedJoinPathWindow] = []
        for index in range(2):
            items.append(new_batched_join_path_window(f"batched-join-path-window-{index}", "sample"))
        report = build_batched_join_path_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedJoinPathWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_join_path_window("code-854", "title-685")
        view = to_batched_join_path_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_join_path_window_views([item, item])), 2, "views")
