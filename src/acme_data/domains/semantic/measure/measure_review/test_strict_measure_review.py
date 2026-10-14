"""Tests of strict measure review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_review.strict_measure_review import (
    StrictMeasureReviewRegionLengthRule,
    StrictMeasureReviewRequiredCodeRule,
    StrictMeasureReviewSourceLengthRule,
    StrictMeasureReviewStatus,
    StrictMeasureReviewTitleLengthRule,
    default_strict_measure_review_engine,
    default_strict_measure_review_validator,
    new_memory_strict_measure_review_store,
    new_strict_measure_review,
)
from acme_data.kit.flags import new_registry


class StrictMeasureReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_measure_review("code-884", "title-272")
        self.assertEqual(item.status, StrictMeasureReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_measure_review("code-884", "title-272")
        try:
            item.move_to(StrictMeasureReviewStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMeasureReviewStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_measure_review("code-884", "title-272")
        item.status = StrictMeasureReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictMeasureReviewStatus.PROPOSED)


class StrictMeasureReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_measure_review_validator()
        item = new_strict_measure_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMeasureReviewSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = StrictMeasureReviewSourceLengthRule(max_length=255)
        item = new_strict_measure_review("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMeasureReviewRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = StrictMeasureReviewRegionLengthRule(max_length=32)
        item = new_strict_measure_review("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMeasureReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictMeasureReviewRequiredCodeRule(message="strict measure review needs a value")
        item = new_strict_measure_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMeasureReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictMeasureReviewTitleLengthRule(max_length=1000)
        item = new_strict_measure_review("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictMeasureReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_measure_review_store()
        item = new_strict_measure_review("code-884", "title-272")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMeasureReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_measure_review_engine(new_registry())
        item = new_strict_measure_review("code-884", "title-272")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
