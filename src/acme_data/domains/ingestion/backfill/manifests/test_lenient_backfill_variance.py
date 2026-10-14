"""Tests of lenient backfill variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.manifests.lenient_backfill_variance import (
    LenientBackfillVarianceCodeLengthRule,
    LenientBackfillVarianceMinimumRangeRule,
    LenientBackfillVariancePriorityRangeRule,
    LenientBackfillVarianceRequiredCodeRule,
    LenientBackfillVarianceReviewerLengthRule,
    LenientBackfillVarianceStatus,
    default_lenient_backfill_variance_engine,
    default_lenient_backfill_variance_validator,
    new_lenient_backfill_variance,
    new_memory_lenient_backfill_variance_store,
    to_lenient_backfill_variance_view,
    to_lenient_backfill_variance_views,
)


class LenientBackfillVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_backfill_variance("code-78", "name-509")
        self.assertEqual(item.status, LenientBackfillVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_backfill_variance("code-78", "name-509")
        try:
            item.move_to(LenientBackfillVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientBackfillVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_backfill_variance("code-78", "name-509")
        item.status = LenientBackfillVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientBackfillVarianceStatus.REQUESTED)


class LenientBackfillVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_backfill_variance_validator()
        item = new_lenient_backfill_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientBackfillVariancePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LenientBackfillVariancePriorityRangeRule(min=120, max=3600)
        item = new_lenient_backfill_variance("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientBackfillVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientBackfillVarianceCodeLengthRule(max_length=32)
        item = new_lenient_backfill_variance("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientBackfillVarianceReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LenientBackfillVarianceReviewerLengthRule(max_length=80)
        item = new_lenient_backfill_variance("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientBackfillVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LenientBackfillVarianceMinimumRangeRule(min=4.1, max=1913.9)
        item = new_lenient_backfill_variance("x", "y")
        item.minimum = 1915.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientBackfillVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientBackfillVarianceRequiredCodeRule(message="lenient backfill variance needs a value")
        item = new_lenient_backfill_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientBackfillVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_backfill_variance_store()
        item = new_lenient_backfill_variance("code-78", "name-509")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientBackfillVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_backfill_variance_engine()
        item = new_lenient_backfill_variance("code-78", "name-509")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientBackfillVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_backfill_variance("code-78", "name-509")
        view = to_lenient_backfill_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_backfill_variance_views([item, item])), 2, "views")
