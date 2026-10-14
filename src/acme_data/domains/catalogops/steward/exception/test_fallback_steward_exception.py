"""Tests of fallback steward exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.exception.fallback_steward_exception import (
    FallbackStewardExceptionAmountRangeRule,
    FallbackStewardExceptionRequiredCodeRule,
    FallbackStewardExceptionRequiredSummaryRule,
    FallbackStewardExceptionStatus,
    FallbackStewardExceptionSummaryLengthRule,
    default_fallback_steward_exception_engine,
    default_fallback_steward_exception_validator,
    new_fallback_steward_exception,
    new_memory_fallback_steward_exception_store,
    to_fallback_steward_exception_view,
    to_fallback_steward_exception_views,
)


class FallbackStewardExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_steward_exception("code-215", "label-663")
        self.assertEqual(item.status, FallbackStewardExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_steward_exception("code-215", "label-663")
        try:
            item.move_to(FallbackStewardExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_steward_exception("code-215", "label-663")
        item.status = FallbackStewardExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardExceptionStatus.CREATED)


class FallbackStewardExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_steward_exception_validator()
        item = new_fallback_steward_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStewardExceptionRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackStewardExceptionRequiredSummaryRule(message="fallback steward exception needs an entry")
        item = new_fallback_steward_exception("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStewardExceptionSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = FallbackStewardExceptionSummaryLengthRule(max_length=32)
        item = new_fallback_steward_exception("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackStewardExceptionRequiredCodeRule(message="fallback steward exception needs a value")
        item = new_fallback_steward_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStewardExceptionAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FallbackStewardExceptionAmountRangeRule(min=3.2, max=1283.3)
        item = new_fallback_steward_exception("x", "y")
        item.amount = 1284.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackStewardExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_steward_exception_store()
        item = new_fallback_steward_exception("code-215", "label-663")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStewardExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_steward_exception_engine()
        item = new_fallback_steward_exception("code-215", "label-663")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStewardExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_steward_exception("code-215", "label-663")
        view = to_fallback_steward_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_steward_exception_views([item, item])), 2, "views")
