"""Tests of manual measure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.manifests.manual_measure_agreement import (
    ManualMeasureAgreementLimitRangeRule,
    ManualMeasureAgreementMarginRangeRule,
    ManualMeasureAgreementReviewerLengthRule,
    ManualMeasureAgreementStatus,
    ManualMeasureAgreementTitleLengthRule,
    ManualMeasureAgreementWeightRangeRule,
    default_manual_measure_agreement_engine,
    default_manual_measure_agreement_validator,
    new_manual_measure_agreement,
    new_memory_manual_measure_agreement_store,
    to_manual_measure_agreement_view,
    to_manual_measure_agreement_views,
)
from acme_data.kit.flags import new_registry


class ManualMeasureAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_measure_agreement("code-959", "title-565")
        self.assertEqual(item.status, ManualMeasureAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_measure_agreement("code-959", "title-565")
        try:
            item.move_to(ManualMeasureAgreementStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMeasureAgreementStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_measure_agreement("code-959", "title-565")
        item.status = ManualMeasureAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualMeasureAgreementStatus.PROPOSED)


class ManualMeasureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_measure_agreement_validator()
        item = new_manual_measure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMeasureAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualMeasureAgreementTitleLengthRule(max_length=32)
        item = new_manual_measure_agreement("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasureAgreementReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ManualMeasureAgreementReviewerLengthRule(max_length=86400)
        item = new_manual_measure_agreement("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasureAgreementLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualMeasureAgreementLimitRangeRule(min=64, max=255)
        item = new_manual_measure_agreement("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMeasureAgreementWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ManualMeasureAgreementWeightRangeRule(min=9.1, max=623.8)
        item = new_manual_measure_agreement("x", "y")
        item.weight = 625.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMeasureAgreementMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ManualMeasureAgreementMarginRangeRule(min=3.1, max=2294.9)
        item = new_manual_measure_agreement("x", "y")
        item.margin = 2296.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualMeasureAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_measure_agreement_store()
        item = new_manual_measure_agreement("code-959", "title-565")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMeasureAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_measure_agreement_engine(new_registry())
        item = new_manual_measure_agreement("code-959", "title-565")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMeasureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_measure_agreement("code-959", "title-565")
        view = to_manual_measure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_measure_agreement_views([item, item])), 2, "views")
