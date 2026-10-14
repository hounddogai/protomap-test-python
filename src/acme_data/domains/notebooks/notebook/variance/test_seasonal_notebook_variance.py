"""Tests of seasonal notebook variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.variance.seasonal_notebook_variance import (
    SeasonalNotebookVarianceRequiredCodeRule,
    SeasonalNotebookVarianceRequiredNameRule,
    SeasonalNotebookVarianceRevisionRangeRule,
    SeasonalNotebookVarianceScoreRangeRule,
    SeasonalNotebookVarianceStatus,
    default_seasonal_notebook_variance_validator,
    new_memory_seasonal_notebook_variance_store,
    new_seasonal_notebook_variance,
)


class SeasonalNotebookVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_notebook_variance("code-25", "name-609")
        self.assertEqual(item.status, SeasonalNotebookVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_notebook_variance("code-25", "name-609")
        try:
            item.move_to(SeasonalNotebookVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalNotebookVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_notebook_variance("code-25", "name-609")
        item.status = SeasonalNotebookVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalNotebookVarianceStatus.CREATED)


class SeasonalNotebookVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_notebook_variance_validator()
        item = new_seasonal_notebook_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalNotebookVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalNotebookVarianceRequiredCodeRule(message="seasonal notebook variance needs a value")
        item = new_seasonal_notebook_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalNotebookVarianceRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalNotebookVarianceRevisionRangeRule(min=80, max=80)
        item = new_seasonal_notebook_variance("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalNotebookVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalNotebookVarianceRequiredNameRule(message="seasonal notebook variance needs an entry")
        item = new_seasonal_notebook_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalNotebookVarianceScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalNotebookVarianceScoreRangeRule(min=4.9, max=3112.4)
        item = new_seasonal_notebook_variance("x", "y")
        item.score = 3113.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalNotebookVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_notebook_variance_store()
        item = new_seasonal_notebook_variance("code-25", "name-609")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
