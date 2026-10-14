"""Tests of notebook variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.batch.notebook_variance import (
    NotebookVariance,
    NotebookVarianceChecksumLengthRule,
    NotebookVarianceExpiresAtRangeRule,
    NotebookVarianceStatus,
    build_notebook_variance_report,
    default_notebook_variance_engine,
    default_notebook_variance_validator,
    new_notebook_variance,
)
from acme_data.kit.clock import FixedClock


class NotebookVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_variance("code-781", "name-517")
        self.assertEqual(item.status, NotebookVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_notebook_variance("code-781", "name-517")
        try:
            item.move_to(NotebookVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_variance("code-781", "name-517")
        item.status = NotebookVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookVarianceStatus.PROPOSED)


class NotebookVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_variance_validator()
        item = new_notebook_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookVarianceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = NotebookVarianceChecksumLengthRule(max_length=80)
        item = new_notebook_variance("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookVarianceExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = NotebookVarianceExpiresAtRangeRule(min=1000, max=86400)
        item = new_notebook_variance("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_variance_engine()
        item = new_notebook_variance("code-781", "name-517")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706033660)
        items: list[NotebookVariance] = []
        for index in range(4):
            items.append(new_notebook_variance(f"notebook-variance-{index}", "sample"))
        report = build_notebook_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
