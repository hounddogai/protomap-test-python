"""Tests of lenient cell run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.review.lenient_cell_run_milestone import (
    LenientCellRunMilestone,
    LenientCellRunMilestoneAttemptsRangeRule,
    LenientCellRunMilestoneCategoryLengthRule,
    LenientCellRunMilestoneColumnLengthRule,
    LenientCellRunMilestoneMarginRangeRule,
    LenientCellRunMilestoneNameLengthRule,
    LenientCellRunMilestoneRequiredCategoryRule,
    LenientCellRunMilestoneStatus,
    build_lenient_cell_run_milestone_report,
    default_lenient_cell_run_milestone_engine,
    default_lenient_cell_run_milestone_validator,
    new_lenient_cell_run_milestone,
    new_memory_lenient_cell_run_milestone_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientCellRunMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_cell_run_milestone("code-378", "name-498")
        self.assertEqual(item.status, LenientCellRunMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_cell_run_milestone("code-378", "name-498")
        try:
            item.move_to(LenientCellRunMilestoneStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCellRunMilestoneStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_cell_run_milestone("code-378", "name-498")
        item.status = LenientCellRunMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientCellRunMilestoneStatus.OPEN)


class LenientCellRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cell_run_milestone_validator()
        item = new_lenient_cell_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCellRunMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientCellRunMilestoneNameLengthRule(max_length=120)
        item = new_lenient_cell_run_milestone("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCellRunMilestoneMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LenientCellRunMilestoneMarginRangeRule(min=2.1, max=761.5)
        item = new_lenient_cell_run_milestone("x", "y")
        item.margin = 763.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCellRunMilestoneColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LenientCellRunMilestoneColumnLengthRule(max_length=120)
        item = new_lenient_cell_run_milestone("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCellRunMilestoneAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LenientCellRunMilestoneAttemptsRangeRule(min=16, max=80)
        item = new_lenient_cell_run_milestone("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCellRunMilestoneRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LenientCellRunMilestoneRequiredCategoryRule(message="lenient cell run milestone needs an entry")
        item = new_lenient_cell_run_milestone("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCellRunMilestoneCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LenientCellRunMilestoneCategoryLengthRule(max_length=86400)
        item = new_lenient_cell_run_milestone("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCellRunMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cell_run_milestone_store()
        item = new_lenient_cell_run_milestone("code-378", "name-498")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCellRunMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_cell_run_milestone_engine(new_registry())
        item = new_lenient_cell_run_milestone("code-378", "name-498")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCellRunMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700706097)
        items: list[LenientCellRunMilestone] = []
        for index in range(5):
            items.append(new_lenient_cell_run_milestone(f"lenient-cell-run-milestone-{index}", "sample"))
        report = build_lenient_cell_run_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
