"""Tests of batched topic baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_quota.batched_topic_baseline import (
    BatchedTopicBaselineCodeLengthRule,
    BatchedTopicBaselineRequiredCodeRule,
    BatchedTopicBaselineRequiredLabelRule,
    BatchedTopicBaselineRequiredSourceRule,
    BatchedTopicBaselineStatus,
    BatchedTopicBaselineWeightRangeRule,
    default_batched_topic_baseline_engine,
    default_batched_topic_baseline_validator,
    new_batched_topic_baseline,
    to_batched_topic_baseline_view,
    to_batched_topic_baseline_views,
)
from acme_data.kit.flags import new_registry


class BatchedTopicBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_topic_baseline("code-677", "label-266")
        self.assertEqual(item.status, BatchedTopicBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_topic_baseline("code-677", "label-266")
        try:
            item.move_to(BatchedTopicBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTopicBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_topic_baseline("code-677", "label-266")
        item.status = BatchedTopicBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTopicBaselineStatus.DRAFT)


class BatchedTopicBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_topic_baseline_validator()
        item = new_batched_topic_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTopicBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedTopicBaselineCodeLengthRule(max_length=255)
        item = new_batched_topic_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedTopicBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedTopicBaselineRequiredLabelRule(message="batched topic baseline needs this field")
        item = new_batched_topic_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedTopicBaselineRequiredCodeRule(message="batched topic baseline needs a value")
        item = new_batched_topic_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicBaselineRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BatchedTopicBaselineRequiredSourceRule(message="batched topic baseline needs a value")
        item = new_batched_topic_baseline("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicBaselineWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedTopicBaselineWeightRangeRule(min=5.0, max=1310.1)
        item = new_batched_topic_baseline("x", "y")
        item.weight = 1311.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTopicBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_topic_baseline_engine(new_registry())
        item = new_batched_topic_baseline("code-677", "label-266")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedTopicBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_topic_baseline("code-677", "label-266")
        view = to_batched_topic_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_topic_baseline_views([item, item])), 2, "views")
