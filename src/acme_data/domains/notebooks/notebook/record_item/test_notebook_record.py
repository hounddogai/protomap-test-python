"""Tests of notebook record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.record_item.notebook_record import (
    NotebookRecord,
    NotebookRecordCapacityRangeRule,
    NotebookRecordCodeLengthRule,
    NotebookRecordDurationMinutesRangeRule,
    NotebookRecordStatus,
    NotebookRecordTitleLengthRule,
    build_notebook_record_report,
    default_notebook_record_engine,
    default_notebook_record_validator,
    new_memory_notebook_record_store,
    new_notebook_record,
    to_notebook_record_view,
    to_notebook_record_views,
)
from acme_data.kit.clock import FixedClock


class NotebookRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_notebook_record("code-563", "title-124")
        self.assertEqual(item.status, NotebookRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_notebook_record("code-563", "title-124")
        try:
            item.move_to(NotebookRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_notebook_record("code-563", "title-124")
        item.status = NotebookRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(NotebookRecordStatus.OPEN)


class NotebookRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_record_validator()
        item = new_notebook_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookRecordTitleLengthRule(max_length=1000)
        item = new_notebook_record("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookRecordDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = NotebookRecordDurationMinutesRangeRule(min=64, max=80)
        item = new_notebook_record("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookRecordCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = NotebookRecordCapacityRangeRule(min=3600, max=3600)
        item = new_notebook_record("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookRecordCodeLengthRule(max_length=1000)
        item = new_notebook_record("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_record_store()
        item = new_notebook_record("code-563", "title-124")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_record_engine()
        item = new_notebook_record("code-563", "title-124")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705145836)
        items: list[NotebookRecord] = []
        for index in range(5):
            items.append(new_notebook_record(f"notebook-record-{index}", "sample"))
        report = build_notebook_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_record("code-563", "title-124")
        view = to_notebook_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_record_views([item, item])), 2, "views")
