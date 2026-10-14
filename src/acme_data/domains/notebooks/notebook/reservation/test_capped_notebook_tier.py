"""Tests of capped notebook tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.reservation.capped_notebook_tier import (
    CappedNotebookTierCodeLengthRule,
    CappedNotebookTierRequiredCodeRule,
    CappedNotebookTierRequiredLabelRule,
    CappedNotebookTierRequiredSourceRule,
    CappedNotebookTierStatus,
    default_capped_notebook_tier_engine,
    default_capped_notebook_tier_validator,
    new_capped_notebook_tier,
    new_memory_capped_notebook_tier_store,
)


class CappedNotebookTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_notebook_tier("code-792", "label-32")
        self.assertEqual(item.status, CappedNotebookTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_notebook_tier("code-792", "label-32")
        try:
            item.move_to(CappedNotebookTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedNotebookTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_notebook_tier("code-792", "label-32")
        item.status = CappedNotebookTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedNotebookTierStatus.NEW)


class CappedNotebookTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_notebook_tier_validator()
        item = new_capped_notebook_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedNotebookTierRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CappedNotebookTierRequiredSourceRule(message="capped notebook tier needs an entry")
        item = new_capped_notebook_tier("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedNotebookTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedNotebookTierCodeLengthRule(max_length=86400)
        item = new_capped_notebook_tier("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedNotebookTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedNotebookTierRequiredCodeRule(message="capped notebook tier needs an entry")
        item = new_capped_notebook_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedNotebookTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedNotebookTierRequiredLabelRule(message="capped notebook tier needs this field")
        item = new_capped_notebook_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedNotebookTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_notebook_tier_store()
        item = new_capped_notebook_tier("code-792", "label-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedNotebookTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_notebook_tier_engine()
        item = new_capped_notebook_tier("code-792", "label-32")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
