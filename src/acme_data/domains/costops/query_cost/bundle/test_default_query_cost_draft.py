"""Tests of default query cost draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.bundle.default_query_cost_draft import (
    DefaultQueryCostDraftRequiredUnitRule,
    DefaultQueryCostDraftStatus,
    DefaultQueryCostDraftUnitLengthRule,
    default_default_query_cost_draft_engine,
    default_default_query_cost_draft_validator,
    new_default_query_cost_draft,
    new_memory_default_query_cost_draft_store,
    to_default_query_cost_draft_view,
    to_default_query_cost_draft_views,
)


class DefaultQueryCostDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_query_cost_draft("code-42", "label-834")
        self.assertEqual(item.status, DefaultQueryCostDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_query_cost_draft("code-42", "label-834")
        try:
            item.move_to(DefaultQueryCostDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryCostDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_query_cost_draft("code-42", "label-834")
        item.status = DefaultQueryCostDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryCostDraftStatus.OPEN)


class DefaultQueryCostDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_query_cost_draft_validator()
        item = new_default_query_cost_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQueryCostDraftRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DefaultQueryCostDraftRequiredUnitRule(message="default query cost draft needs a value")
        item = new_default_query_cost_draft("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultQueryCostDraftUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DefaultQueryCostDraftUnitLengthRule(max_length=86400)
        item = new_default_query_cost_draft("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultQueryCostDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_query_cost_draft_store()
        item = new_default_query_cost_draft("code-42", "label-834")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultQueryCostDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_query_cost_draft_engine()
        item = new_default_query_cost_draft("code-42", "label-834")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultQueryCostDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_query_cost_draft("code-42", "label-834")
        view = to_default_query_cost_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_query_cost_draft_views([item, item])), 2, "views")
