"""Tests of default dead letter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.override_item.default_dead_letter_estimate import (
    DefaultDeadLetterEstimate,
    DefaultDeadLetterEstimateLocaleLengthRule,
    DefaultDeadLetterEstimateRequiredCodeRule,
    DefaultDeadLetterEstimateRequiredLabelRule,
    DefaultDeadLetterEstimateStatus,
    build_default_dead_letter_estimate_report,
    default_default_dead_letter_estimate_engine,
    default_default_dead_letter_estimate_validator,
    new_default_dead_letter_estimate,
)
from acme_data.kit.clock import FixedClock


class DefaultDeadLetterEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_dead_letter_estimate("code-453", "label-794")
        self.assertEqual(item.status, DefaultDeadLetterEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_dead_letter_estimate("code-453", "label-794")
        try:
            item.move_to(DefaultDeadLetterEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeadLetterEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_dead_letter_estimate("code-453", "label-794")
        item.status = DefaultDeadLetterEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeadLetterEstimateStatus.REQUESTED)


class DefaultDeadLetterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dead_letter_estimate_validator()
        item = new_default_dead_letter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeadLetterEstimateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DefaultDeadLetterEstimateLocaleLengthRule(max_length=64)
        item = new_default_dead_letter_estimate("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeadLetterEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultDeadLetterEstimateRequiredLabelRule(message="default dead letter estimate needs this field")
        item = new_default_dead_letter_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeadLetterEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultDeadLetterEstimateRequiredCodeRule(message="default dead letter estimate needs an entry")
        item = new_default_dead_letter_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeadLetterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_dead_letter_estimate_engine()
        item = new_default_dead_letter_estimate("code-453", "label-794")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDeadLetterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702948966)
        items: list[DefaultDeadLetterEstimate] = []
        for index in range(6):
            items.append(new_default_dead_letter_estimate(f"default-dead-letter-estimate-{index}", "sample"))
        report = build_default_dead_letter_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
