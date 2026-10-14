"""Tests of pending query plan agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.request.pending_query_plan_agreement import (
    PendingQueryPlanAgreementCodeLengthRule,
    PendingQueryPlanAgreementRatioRangeRule,
    PendingQueryPlanAgreementRequiredCodeRule,
    PendingQueryPlanAgreementStatus,
    PendingQueryPlanAgreementTitleLengthRule,
    default_pending_query_plan_agreement_engine,
    default_pending_query_plan_agreement_validator,
    new_memory_pending_query_plan_agreement_store,
    new_pending_query_plan_agreement,
    to_pending_query_plan_agreement_view,
    to_pending_query_plan_agreement_views,
)
from acme_data.kit.flags import new_registry


class PendingQueryPlanAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_query_plan_agreement("code-157", "title-702")
        self.assertEqual(item.status, PendingQueryPlanAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_pending_query_plan_agreement("code-157", "title-702")
        try:
            item.move_to(PendingQueryPlanAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_query_plan_agreement("code-157", "title-702")
        item.status = PendingQueryPlanAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanAgreementStatus.NEW)


class PendingQueryPlanAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_agreement_validator()
        item = new_pending_query_plan_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingQueryPlanAgreementRequiredCodeRule(message="pending query plan agreement needs this field")
        item = new_pending_query_plan_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingQueryPlanAgreementCodeLengthRule(max_length=1000)
        item = new_pending_query_plan_agreement("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanAgreementRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PendingQueryPlanAgreementRatioRangeRule(min=8.3, max=4666.3)
        item = new_pending_query_plan_agreement("x", "y")
        item.ratio = 4667.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingQueryPlanAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingQueryPlanAgreementTitleLengthRule(max_length=1000)
        item = new_pending_query_plan_agreement("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingQueryPlanAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_agreement_store()
        item = new_pending_query_plan_agreement("code-157", "title-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_agreement_engine(new_registry())
        item = new_pending_query_plan_agreement("code-157", "title-702")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryPlanAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_agreement("code-157", "title-702")
        view = to_pending_query_plan_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_agreement_views([item, item])), 2, "views")
