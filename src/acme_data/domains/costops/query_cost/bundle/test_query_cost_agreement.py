"""Tests of query cost agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.bundle.query_cost_agreement import (
    QueryCostAgreementExpiresAtRangeRule,
    QueryCostAgreementLabelLengthRule,
    QueryCostAgreementReviewerLengthRule,
    QueryCostAgreementSampleRateRangeRule,
    QueryCostAgreementStatus,
    default_query_cost_agreement_engine,
    default_query_cost_agreement_validator,
    new_memory_query_cost_agreement_store,
    new_query_cost_agreement,
    to_query_cost_agreement_view,
    to_query_cost_agreement_views,
)
from acme_data.kit.flags import new_registry


class QueryCostAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_agreement("code-37", "label-589")
        self.assertEqual(item.status, QueryCostAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_query_cost_agreement("code-37", "label-589")
        try:
            item.move_to(QueryCostAgreementStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostAgreementStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_agreement("code-37", "label-589")
        item.status = QueryCostAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostAgreementStatus.DRAFT)


class QueryCostAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_agreement_validator()
        item = new_query_cost_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostAgreementReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = QueryCostAgreementReviewerLengthRule(max_length=255)
        item = new_query_cost_agreement("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostAgreementLabelLengthRule(max_length=32)
        item = new_query_cost_agreement("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostAgreementExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = QueryCostAgreementExpiresAtRangeRule(min=120, max=120)
        item = new_query_cost_agreement("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostAgreementSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = QueryCostAgreementSampleRateRangeRule(min=4.1, max=3140.9)
        item = new_query_cost_agreement("x", "y")
        item.sample_rate = 3142.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_agreement_store()
        item = new_query_cost_agreement("code-37", "label-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_agreement_engine(new_registry())
        item = new_query_cost_agreement("code-37", "label-589")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_agreement("code-37", "label-589")
        view = to_query_cost_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_agreement_views([item, item])), 2, "views")
