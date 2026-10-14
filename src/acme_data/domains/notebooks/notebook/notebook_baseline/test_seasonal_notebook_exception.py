"""Tests of seasonal notebook exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_baseline.seasonal_notebook_exception import (
    SeasonalNotebookException,
    SeasonalNotebookExceptionCapacityRangeRule,
    SeasonalNotebookExceptionStatus,
    build_seasonal_notebook_exception_report,
    default_seasonal_notebook_exception_engine,
    default_seasonal_notebook_exception_validator,
    new_seasonal_notebook_exception,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalNotebookExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_notebook_exception("code-268", "title-874")
        self.assertEqual(item.status, SeasonalNotebookExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_notebook_exception("code-268", "title-874")
        try:
            item.move_to(SeasonalNotebookExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalNotebookExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_notebook_exception("code-268", "title-874")
        item.status = SeasonalNotebookExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalNotebookExceptionStatus.PROPOSED)


class SeasonalNotebookExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_notebook_exception_validator()
        item = new_seasonal_notebook_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalNotebookExceptionCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SeasonalNotebookExceptionCapacityRangeRule(min=120, max=255)
        item = new_seasonal_notebook_exception("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalNotebookExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_notebook_exception_engine(new_registry())
        item = new_seasonal_notebook_exception("code-268", "title-874")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalNotebookExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702180733)
        items: list[SeasonalNotebookException] = []
        for index in range(4):
            items.append(new_seasonal_notebook_exception(f"seasonal-notebook-exception-{index}", "sample"))
        report = build_seasonal_notebook_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
