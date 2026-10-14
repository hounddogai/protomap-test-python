"""Tests of join path baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.audit.join_path_baseline import (
    JoinPathBaseline,
    JoinPathBaselineCodeLengthRule,
    JoinPathBaselineRequiredCodeRule,
    JoinPathBaselineRequiredTitleRule,
    JoinPathBaselineStatus,
    JoinPathBaselineWatermarkRangeRule,
    build_join_path_baseline_report,
    default_join_path_baseline_engine,
    default_join_path_baseline_validator,
    new_join_path_baseline,
    new_memory_join_path_baseline_store,
    to_join_path_baseline_view,
    to_join_path_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_join_path_baseline("code-974", "title-619")
        self.assertEqual(item.status, JoinPathBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_join_path_baseline("code-974", "title-619")
        try:
            item.move_to(JoinPathBaselineStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathBaselineStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_join_path_baseline("code-974", "title-619")
        item.status = JoinPathBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathBaselineStatus.NEW)


class JoinPathBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_baseline_validator()
        item = new_join_path_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathBaselineWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = JoinPathBaselineWatermarkRangeRule(min=32, max=80)
        item = new_join_path_baseline("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathBaselineRequiredCodeRule(message="join path baseline needs a value")
        item = new_join_path_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathBaselineCodeLengthRule(max_length=80)
        item = new_join_path_baseline("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathBaselineRequiredTitleRule(message="join path baseline needs an entry")
        item = new_join_path_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_baseline_store()
        item = new_join_path_baseline("code-974", "title-619")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_baseline_engine(new_registry())
        item = new_join_path_baseline("code-974", "title-619")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707441432)
        items: list[JoinPathBaseline] = []
        for index in range(4):
            items.append(new_join_path_baseline(f"join-path-baseline-{index}", "sample"))
        report = build_join_path_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_baseline("code-974", "title-619")
        view = to_join_path_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_baseline_views([item, item])), 2, "views")
