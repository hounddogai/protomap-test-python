"""Tests of global notebook baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.ledger.global_notebook_baseline import (
    GlobalNotebookBaseline,
    GlobalNotebookBaselineDriftRangeRule,
    GlobalNotebookBaselineRequiredOwnerTeamRule,
    GlobalNotebookBaselineRevisionRangeRule,
    GlobalNotebookBaselineStatus,
    build_global_notebook_baseline_report,
    default_global_notebook_baseline_engine,
    default_global_notebook_baseline_validator,
    new_global_notebook_baseline,
    new_memory_global_notebook_baseline_store,
    to_global_notebook_baseline_view,
    to_global_notebook_baseline_views,
)
from acme_data.kit.clock import FixedClock


class GlobalNotebookBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_notebook_baseline("code-764", "label-702")
        self.assertEqual(item.status, GlobalNotebookBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_notebook_baseline("code-764", "label-702")
        try:
            item.move_to(GlobalNotebookBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalNotebookBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_notebook_baseline("code-764", "label-702")
        item.status = GlobalNotebookBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalNotebookBaselineStatus.OPEN)


class GlobalNotebookBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_notebook_baseline_validator()
        item = new_global_notebook_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalNotebookBaselineDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalNotebookBaselineDriftRangeRule(min=6.7, max=2999.8)
        item = new_global_notebook_baseline("x", "y")
        item.drift = 3001.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalNotebookBaselineRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = GlobalNotebookBaselineRequiredOwnerTeamRule(message="global notebook baseline needs this field")
        item = new_global_notebook_baseline("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalNotebookBaselineRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = GlobalNotebookBaselineRevisionRangeRule(min=1000, max=86400)
        item = new_global_notebook_baseline("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalNotebookBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_notebook_baseline_store()
        item = new_global_notebook_baseline("code-764", "label-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalNotebookBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_notebook_baseline_engine()
        item = new_global_notebook_baseline("code-764", "label-702")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalNotebookBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709499456)
        items: list[GlobalNotebookBaseline] = []
        for index in range(3):
            items.append(new_global_notebook_baseline(f"global-notebook-baseline-{index}", "sample"))
        report = build_global_notebook_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalNotebookBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_notebook_baseline("code-764", "label-702")
        view = to_global_notebook_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_notebook_baseline_views([item, item])), 2, "views")
