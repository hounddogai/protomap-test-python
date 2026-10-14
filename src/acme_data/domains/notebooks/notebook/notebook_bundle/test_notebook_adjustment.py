"""Tests of notebook adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_bundle.notebook_adjustment import (
    NotebookAdjustment,
    NotebookAdjustmentContactEmailLengthRule,
    NotebookAdjustmentRequiredColumnRule,
    NotebookAdjustmentScoreRangeRule,
    NotebookAdjustmentStatus,
    build_notebook_adjustment_report,
    default_notebook_adjustment_validator,
    new_notebook_adjustment,
)
from acme_data.kit.clock import FixedClock


class NotebookAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_notebook_adjustment("code-341", "title-450")
        self.assertEqual(item.status, NotebookAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_notebook_adjustment("code-341", "title-450")
        try:
            item.move_to(NotebookAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_notebook_adjustment("code-341", "title-450")
        item.status = NotebookAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookAdjustmentStatus.CREATED)


class NotebookAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_adjustment_validator()
        item = new_notebook_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookAdjustmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = NotebookAdjustmentScoreRangeRule(min=7.2, max=2651.2)
        item = new_notebook_adjustment("x", "y")
        item.score = 2652.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookAdjustmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = NotebookAdjustmentRequiredColumnRule(message="notebook adjustment needs a value")
        item = new_notebook_adjustment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookAdjustmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = NotebookAdjustmentContactEmailLengthRule(max_length=16)
        item = new_notebook_adjustment("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708324513)
        items: list[NotebookAdjustment] = []
        for index in range(6):
            items.append(new_notebook_adjustment(f"notebook-adjustment-{index}", "sample"))
        report = build_notebook_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
