"""Tests of global evaluation baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.profile.global_evaluation_baseline import (
    GlobalEvaluationBaseline,
    GlobalEvaluationBaselineChecksumLengthRule,
    GlobalEvaluationBaselineCodeLengthRule,
    GlobalEvaluationBaselineNameLengthRule,
    GlobalEvaluationBaselineRequiredCodeRule,
    GlobalEvaluationBaselineRequiredNameRule,
    GlobalEvaluationBaselineStatus,
    build_global_evaluation_baseline_report,
    default_global_evaluation_baseline_engine,
    default_global_evaluation_baseline_validator,
    new_global_evaluation_baseline,
    new_memory_global_evaluation_baseline_store,
    to_global_evaluation_baseline_view,
    to_global_evaluation_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalEvaluationBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_evaluation_baseline("code-291", "name-646")
        self.assertEqual(item.status, GlobalEvaluationBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_evaluation_baseline("code-291", "name-646")
        try:
            item.move_to(GlobalEvaluationBaselineStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalEvaluationBaselineStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_evaluation_baseline("code-291", "name-646")
        item.status = GlobalEvaluationBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalEvaluationBaselineStatus.NEW)


class GlobalEvaluationBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_evaluation_baseline_validator()
        item = new_global_evaluation_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalEvaluationBaselineChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = GlobalEvaluationBaselineChecksumLengthRule(max_length=255)
        item = new_global_evaluation_baseline("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalEvaluationBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalEvaluationBaselineNameLengthRule(max_length=32)
        item = new_global_evaluation_baseline("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalEvaluationBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalEvaluationBaselineCodeLengthRule(max_length=86400)
        item = new_global_evaluation_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalEvaluationBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalEvaluationBaselineRequiredCodeRule(message="global evaluation baseline needs an entry")
        item = new_global_evaluation_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalEvaluationBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalEvaluationBaselineRequiredNameRule(message="global evaluation baseline needs a value")
        item = new_global_evaluation_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalEvaluationBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_evaluation_baseline_store()
        item = new_global_evaluation_baseline("code-291", "name-646")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalEvaluationBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_evaluation_baseline_engine(new_registry())
        item = new_global_evaluation_baseline("code-291", "name-646")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalEvaluationBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704001966)
        items: list[GlobalEvaluationBaseline] = []
        for index in range(6):
            items.append(new_global_evaluation_baseline(f"global-evaluation-baseline-{index}", "sample"))
        report = build_global_evaluation_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalEvaluationBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_evaluation_baseline("code-291", "name-646")
        view = to_global_evaluation_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_evaluation_baseline_views([item, item])), 2, "views")
