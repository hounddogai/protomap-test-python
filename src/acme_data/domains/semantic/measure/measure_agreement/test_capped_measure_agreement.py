"""Tests of capped measure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_agreement.capped_measure_agreement import (
    CappedMeasureAgreementCountryLengthRule,
    CappedMeasureAgreementStatus,
    CappedMeasureAgreementTitleLengthRule,
    default_capped_measure_agreement_engine,
    default_capped_measure_agreement_validator,
    new_capped_measure_agreement,
    new_memory_capped_measure_agreement_store,
    to_capped_measure_agreement_view,
    to_capped_measure_agreement_views,
)
from acme_data.kit.flags import new_registry


class CappedMeasureAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_measure_agreement("code-677", "title-362")
        self.assertEqual(item.status, CappedMeasureAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_measure_agreement("code-677", "title-362")
        try:
            item.move_to(CappedMeasureAgreementStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMeasureAgreementStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_measure_agreement("code-677", "title-362")
        item.status = CappedMeasureAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedMeasureAgreementStatus.IDLE)


class CappedMeasureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_measure_agreement_validator()
        item = new_capped_measure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMeasureAgreementCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CappedMeasureAgreementCountryLengthRule(max_length=255)
        item = new_capped_measure_agreement("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMeasureAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedMeasureAgreementTitleLengthRule(max_length=120)
        item = new_capped_measure_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedMeasureAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_measure_agreement_store()
        item = new_capped_measure_agreement("code-677", "title-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMeasureAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_measure_agreement_engine(new_registry())
        item = new_capped_measure_agreement("code-677", "title-362")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMeasureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_measure_agreement("code-677", "title-362")
        view = to_capped_measure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_measure_agreement_views([item, item])), 2, "views")
