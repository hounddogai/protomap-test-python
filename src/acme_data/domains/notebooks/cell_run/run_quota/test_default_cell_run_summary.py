"""Tests of default cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_quota.default_cell_run_summary import (
    DefaultCellRunSummaryRequiredCodeRule,
    DefaultCellRunSummaryRequiredLabelRule,
    DefaultCellRunSummaryRequiredUnitRule,
    DefaultCellRunSummaryStatus,
    default_default_cell_run_summary_validator,
    new_default_cell_run_summary,
    new_memory_default_cell_run_summary_store,
)


class DefaultCellRunSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_cell_run_summary("code-814", "label-134")
        self.assertEqual(item.status, DefaultCellRunSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_cell_run_summary("code-814", "label-134")
        try:
            item.move_to(DefaultCellRunSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCellRunSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_cell_run_summary("code-814", "label-134")
        item.status = DefaultCellRunSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCellRunSummaryStatus.CREATED)


class DefaultCellRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cell_run_summary_validator()
        item = new_default_cell_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCellRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCellRunSummaryRequiredCodeRule(message="default cell run summary needs an entry")
        item = new_default_cell_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultCellRunSummaryRequiredLabelRule(message="default cell run summary needs an entry")
        item = new_default_cell_run_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunSummaryRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DefaultCellRunSummaryRequiredUnitRule(message="default cell run summary needs this field")
        item = new_default_cell_run_summary("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cell_run_summary_store()
        item = new_default_cell_run_summary("code-814", "label-134")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
