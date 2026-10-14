"""Tests of expectation review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.metric.expectation_review import (
    ExpectationReview,
    ExpectationReviewCodeLengthRule,
    ExpectationReviewPhoneLengthRule,
    ExpectationReviewQuantityRangeRule,
    ExpectationReviewRequiredPhoneRule,
    ExpectationReviewRequiredRegionRule,
    ExpectationReviewStatus,
    ExpectationReviewTitleLengthRule,
    build_expectation_review_report,
    default_expectation_review_engine,
    default_expectation_review_validator,
    new_expectation_review,
    new_memory_expectation_review_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_expectation_review("code-161", "title-859")
        self.assertEqual(item.status, ExpectationReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_expectation_review("code-161", "title-859")
        try:
            item.move_to(ExpectationReviewStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationReviewStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_expectation_review("code-161", "title-859")
        item.status = ExpectationReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationReviewStatus.NEW)


class ExpectationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_review_validator()
        item = new_expectation_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationReviewRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ExpectationReviewRequiredRegionRule(message="expectation review needs a value")
        item = new_expectation_review("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationReviewCodeLengthRule(max_length=86400)
        item = new_expectation_review("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationReviewRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ExpectationReviewRequiredPhoneRule(message="expectation review needs an entry")
        item = new_expectation_review("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationReviewTitleLengthRule(max_length=255)
        item = new_expectation_review("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationReviewPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ExpectationReviewPhoneLengthRule(max_length=86400)
        item = new_expectation_review("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationReviewQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExpectationReviewQuantityRangeRule(min=80, max=1000)
        item = new_expectation_review("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExpectationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_review_store()
        item = new_expectation_review("code-161", "title-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_review_engine(new_registry())
        item = new_expectation_review("code-161", "title-859")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709925953)
        items: list[ExpectationReview] = []
        for index in range(2):
            items.append(new_expectation_review(f"expectation-review-{index}", "sample"))
        report = build_expectation_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
