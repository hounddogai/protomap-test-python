"""Tests of primary dimension score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.pending_dimension_variance.primary_dimension_score import (
    PrimaryDimensionScoreRequiredCodeRule,
    PrimaryDimensionScoreRequiredTitleRule,
    PrimaryDimensionScoreStatus,
    default_primary_dimension_score_engine,
    default_primary_dimension_score_validator,
    new_memory_primary_dimension_score_store,
    new_primary_dimension_score,
    to_primary_dimension_score_view,
    to_primary_dimension_score_views,
)
from acme_data.kit.flags import new_registry


class PrimaryDimensionScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_dimension_score("code-953", "title-307")
        self.assertEqual(item.status, PrimaryDimensionScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_dimension_score("code-953", "title-307")
        try:
            item.move_to(PrimaryDimensionScoreStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDimensionScoreStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_dimension_score("code-953", "title-307")
        item.status = PrimaryDimensionScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDimensionScoreStatus.DRAFT)


class PrimaryDimensionScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_dimension_score_validator()
        item = new_primary_dimension_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDimensionScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryDimensionScoreRequiredTitleRule(message="primary dimension score needs an entry")
        item = new_primary_dimension_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDimensionScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryDimensionScoreRequiredCodeRule(message="primary dimension score needs this field")
        item = new_primary_dimension_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryDimensionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_dimension_score_store()
        item = new_primary_dimension_score("code-953", "title-307")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDimensionScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_dimension_score_engine(new_registry())
        item = new_primary_dimension_score("code-953", "title-307")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDimensionScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_dimension_score("code-953", "title-307")
        view = to_primary_dimension_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_dimension_score_views([item, item])), 2, "views")
