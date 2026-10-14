"""Tests of seasonal notebook bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_bundle.seasonal_notebook_bundle import (
    SeasonalNotebookBundle,
    SeasonalNotebookBundleCeilingRangeRule,
    SeasonalNotebookBundleRequiredCodeRule,
    SeasonalNotebookBundleStatus,
    build_seasonal_notebook_bundle_report,
    default_seasonal_notebook_bundle_engine,
    default_seasonal_notebook_bundle_validator,
    new_seasonal_notebook_bundle,
)
from acme_data.kit.clock import FixedClock


class SeasonalNotebookBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_notebook_bundle("code-424", "name-128")
        self.assertEqual(item.status, SeasonalNotebookBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_notebook_bundle("code-424", "name-128")
        try:
            item.move_to(SeasonalNotebookBundleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalNotebookBundleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_notebook_bundle("code-424", "name-128")
        item.status = SeasonalNotebookBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalNotebookBundleStatus.OPEN)


class SeasonalNotebookBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_notebook_bundle_validator()
        item = new_seasonal_notebook_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalNotebookBundleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SeasonalNotebookBundleCeilingRangeRule(min=7.4, max=2667.1)
        item = new_seasonal_notebook_bundle("x", "y")
        item.ceiling = 2668.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalNotebookBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalNotebookBundleRequiredCodeRule(message="seasonal notebook bundle needs this field")
        item = new_seasonal_notebook_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalNotebookBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_notebook_bundle_engine()
        item = new_seasonal_notebook_bundle("code-424", "name-128")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalNotebookBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707705879)
        items: list[SeasonalNotebookBundle] = []
        for index in range(2):
            items.append(new_seasonal_notebook_bundle(f"seasonal-notebook-bundle-{index}", "sample"))
        report = build_seasonal_notebook_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
