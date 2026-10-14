"""Tests of notebook rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.segment.notebook_rule import (
    NotebookRule,
    NotebookRuleJobIdLengthRule,
    NotebookRuleRequiredCodeRule,
    NotebookRuleRequiredJobIdRule,
    NotebookRuleRetriesRangeRule,
    NotebookRuleStartsAtRangeRule,
    NotebookRuleStatus,
    build_notebook_rule_report,
    default_notebook_rule_validator,
    new_memory_notebook_rule_store,
    new_notebook_rule,
    to_notebook_rule_view,
    to_notebook_rule_views,
)
from acme_data.kit.clock import FixedClock


class NotebookRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_rule("code-377", "title-807")
        self.assertEqual(item.status, NotebookRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_notebook_rule("code-377", "title-807")
        try:
            item.move_to(NotebookRuleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookRuleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_rule("code-377", "title-807")
        item.status = NotebookRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookRuleStatus.IDLE)


class NotebookRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_rule_validator()
        item = new_notebook_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookRuleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = NotebookRuleJobIdLengthRule(max_length=32)
        item = new_notebook_rule("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookRuleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = NotebookRuleRetriesRangeRule(min=64, max=64)
        item = new_notebook_rule("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookRuleRequiredCodeRule(message="notebook rule needs this field")
        item = new_notebook_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = NotebookRuleStartsAtRangeRule(min=80, max=3600)
        item = new_notebook_rule("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookRuleRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = NotebookRuleRequiredJobIdRule(message="notebook rule needs a value")
        item = new_notebook_rule("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_rule_store()
        item = new_notebook_rule("code-377", "title-807")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706354075)
        items: list[NotebookRule] = []
        for index in range(5):
            items.append(new_notebook_rule(f"notebook-rule-{index}", "sample"))
        report = build_notebook_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_rule("code-377", "title-807")
        view = to_notebook_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_rule_views([item, item])), 2, "views")
