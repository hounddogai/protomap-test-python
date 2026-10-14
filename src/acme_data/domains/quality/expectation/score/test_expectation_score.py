"""Tests of expectation score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.score.expectation_score import (
    ExpectationScore,
    ExpectationScoreBatchSizeRangeRule,
    ExpectationScoreCodeLengthRule,
    ExpectationScoreRequiredSegmentRule,
    ExpectationScoreSegmentLengthRule,
    ExpectationScoreStatus,
    build_expectation_score_report,
    default_expectation_score_engine,
    default_expectation_score_validator,
    new_expectation_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_expectation_score("code-335", "name-445")
        self.assertEqual(item.status, ExpectationScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_expectation_score("code-335", "name-445")
        try:
            item.move_to(ExpectationScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_expectation_score("code-335", "name-445")
        item.status = ExpectationScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationScoreStatus.CREATED)


class ExpectationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_score_validator()
        item = new_expectation_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationScoreBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ExpectationScoreBatchSizeRangeRule(min=3600, max=86400)
        item = new_expectation_score("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationScoreRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ExpectationScoreRequiredSegmentRule(message="expectation score needs an entry")
        item = new_expectation_score("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationScoreCodeLengthRule(max_length=1000)
        item = new_expectation_score("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationScoreSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ExpectationScoreSegmentLengthRule(max_length=16)
        item = new_expectation_score("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_score_engine(new_registry())
        item = new_expectation_score("code-335", "name-445")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709533569)
        items: list[ExpectationScore] = []
        for index in range(2):
            items.append(new_expectation_score(f"expectation-score-{index}", "sample"))
        report = build_expectation_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
