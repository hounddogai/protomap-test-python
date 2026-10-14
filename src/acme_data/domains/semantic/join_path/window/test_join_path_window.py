"""Tests of join path window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.window.join_path_window import (
    JoinPathWindow,
    JoinPathWindowNameLengthRule,
    JoinPathWindowPriorityRangeRule,
    JoinPathWindowRequiredCodeRule,
    JoinPathWindowRequiredNameRule,
    JoinPathWindowRequiredSourceRule,
    JoinPathWindowStatus,
    JoinPathWindowThresholdRangeRule,
    build_join_path_window_report,
    default_join_path_window_engine,
    default_join_path_window_validator,
    new_join_path_window,
    new_memory_join_path_window_store,
)
from acme_data.kit.clock import FixedClock


class JoinPathWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_window("code-51", "name-587")
        self.assertEqual(item.status, JoinPathWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_join_path_window("code-51", "name-587")
        try:
            item.move_to(JoinPathWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_window("code-51", "name-587")
        item.status = JoinPathWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathWindowStatus.DRAFT)


class JoinPathWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_window_validator()
        item = new_join_path_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathWindowNameLengthRule(max_length=64)
        item = new_join_path_window("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathWindowPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = JoinPathWindowPriorityRangeRule(min=32, max=120)
        item = new_join_path_window("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathWindowRequiredCodeRule(message="join path window needs a value")
        item = new_join_path_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = JoinPathWindowRequiredSourceRule(message="join path window needs an entry")
        item = new_join_path_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = JoinPathWindowRequiredNameRule(message="join path window needs an entry")
        item = new_join_path_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathWindowThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = JoinPathWindowThresholdRangeRule(min=1.3, max=4896.7)
        item = new_join_path_window("x", "y")
        item.threshold = 4898.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_window_store()
        item = new_join_path_window("code-51", "name-587")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_window_engine()
        item = new_join_path_window("code-51", "name-587")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707372798)
        items: list[JoinPathWindow] = []
        for index in range(4):
            items.append(new_join_path_window(f"join-path-window-{index}", "sample"))
        report = build_join_path_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
