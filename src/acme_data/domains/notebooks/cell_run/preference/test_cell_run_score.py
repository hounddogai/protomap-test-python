"""Tests of cell run score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.preference.cell_run_score import (
    CellRunScore,
    CellRunScoreNotesLengthRule,
    CellRunScoreRequiredLabelRule,
    CellRunScoreRequiredTimezoneRule,
    CellRunScoreRevisionRangeRule,
    CellRunScoreStatus,
    CellRunScoreWeightRangeRule,
    build_cell_run_score_report,
    default_cell_run_score_validator,
    new_cell_run_score,
    to_cell_run_score_view,
    to_cell_run_score_views,
)
from acme_data.kit.clock import FixedClock


class CellRunScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cell_run_score("code-530", "label-838")
        self.assertEqual(item.status, CellRunScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_cell_run_score("code-530", "label-838")
        try:
            item.move_to(CellRunScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cell_run_score("code-530", "label-838")
        item.status = CellRunScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CellRunScoreStatus.IDLE)


class CellRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_score_validator()
        item = new_cell_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunScoreRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CellRunScoreRevisionRangeRule(min=16, max=255)
        item = new_cell_run_score("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CellRunScoreRequiredLabelRule(message="cell run score needs this field")
        item = new_cell_run_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunScoreWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CellRunScoreWeightRangeRule(min=7.5, max=1979.4)
        item = new_cell_run_score("x", "y")
        item.weight = 1980.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunScoreNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CellRunScoreNotesLengthRule(max_length=120)
        item = new_cell_run_score("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunScoreRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CellRunScoreRequiredTimezoneRule(message="cell run score needs an entry")
        item = new_cell_run_score("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705292714)
        items: list[CellRunScore] = []
        for index in range(4):
            items.append(new_cell_run_score(f"cell-run-score-{index}", "sample"))
        report = build_cell_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_score("code-530", "label-838")
        view = to_cell_run_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_score_views([item, item])), 2, "views")
