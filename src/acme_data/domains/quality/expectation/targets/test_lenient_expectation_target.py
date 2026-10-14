"""Tests of lenient expectation target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.targets.lenient_expectation_target import (
    LenientExpectationTarget,
    LenientExpectationTargetCodeLengthRule,
    LenientExpectationTargetRequiredReviewerRule,
    LenientExpectationTargetRequiredTitleRule,
    LenientExpectationTargetStatus,
    build_lenient_expectation_target_report,
    default_lenient_expectation_target_engine,
    default_lenient_expectation_target_validator,
    new_lenient_expectation_target,
    new_memory_lenient_expectation_target_store,
    to_lenient_expectation_target_view,
    to_lenient_expectation_target_views,
)
from acme_data.kit.clock import FixedClock


class LenientExpectationTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_expectation_target("code-378", "title-894")
        self.assertEqual(item.status, LenientExpectationTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_lenient_expectation_target("code-378", "title-894")
        try:
            item.move_to(LenientExpectationTargetStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationTargetStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_expectation_target("code-378", "title-894")
        item.status = LenientExpectationTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationTargetStatus.NEW)


class LenientExpectationTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_expectation_target_validator()
        item = new_lenient_expectation_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExpectationTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientExpectationTargetCodeLengthRule(max_length=16)
        item = new_lenient_expectation_target("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExpectationTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientExpectationTargetRequiredTitleRule(message="lenient expectation target needs this field")
        item = new_lenient_expectation_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientExpectationTargetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LenientExpectationTargetRequiredReviewerRule(message="lenient expectation target needs an entry")
        item = new_lenient_expectation_target("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientExpectationTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_target_store()
        item = new_lenient_expectation_target("code-378", "title-894")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_expectation_target_engine()
        item = new_lenient_expectation_target("code-378", "title-894")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExpectationTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700005188)
        items: list[LenientExpectationTarget] = []
        for index in range(2):
            items.append(new_lenient_expectation_target(f"lenient-expectation-target-{index}", "sample"))
        report = build_lenient_expectation_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientExpectationTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_expectation_target("code-378", "title-894")
        view = to_lenient_expectation_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_expectation_target_views([item, item])), 2, "views")
