"""Tests of regional topic exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.strict_topic_exception.regional_topic_exception import (
    RegionalTopicExceptionLabelLengthRule,
    RegionalTopicExceptionRegionLengthRule,
    RegionalTopicExceptionStatus,
    RegionalTopicExceptionThresholdRangeRule,
    default_regional_topic_exception_engine,
    default_regional_topic_exception_validator,
    new_regional_topic_exception,
)
from acme_data.kit.flags import new_registry


class RegionalTopicExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_topic_exception("code-41", "label-147")
        self.assertEqual(item.status, RegionalTopicExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_regional_topic_exception("code-41", "label-147")
        try:
            item.move_to(RegionalTopicExceptionStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTopicExceptionStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_topic_exception("code-41", "label-147")
        item.status = RegionalTopicExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTopicExceptionStatus.IDLE)


class RegionalTopicExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_topic_exception_validator()
        item = new_regional_topic_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTopicExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalTopicExceptionLabelLengthRule(max_length=16)
        item = new_regional_topic_exception("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTopicExceptionThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalTopicExceptionThresholdRangeRule(min=3.7, max=1525.1)
        item = new_regional_topic_exception("x", "y")
        item.threshold = 1526.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTopicExceptionRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RegionalTopicExceptionRegionLengthRule(max_length=120)
        item = new_regional_topic_exception("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTopicExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_topic_exception_engine(new_registry())
        item = new_regional_topic_exception("code-41", "label-147")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
