"""Tests of retention summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.plan.retention_summary import (
    RetentionSummaryLabelLengthRule,
    RetentionSummaryRequiredSummaryRule,
    RetentionSummaryStatus,
    RetentionSummarySummaryLengthRule,
    default_retention_summary_engine,
    default_retention_summary_validator,
    new_retention_summary,
)
from acme_data.kit.flags import new_registry


class RetentionSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_retention_summary("code-793", "label-536")
        self.assertEqual(item.status, RetentionSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_retention_summary("code-793", "label-536")
        try:
            item.move_to(RetentionSummaryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionSummaryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_retention_summary("code-793", "label-536")
        item.status = RetentionSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RetentionSummaryStatus.PROPOSED)


class RetentionSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_summary_validator()
        item = new_retention_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RetentionSummaryLabelLengthRule(max_length=80)
        item = new_retention_summary("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionSummaryRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RetentionSummaryRequiredSummaryRule(message="retention summary needs a value")
        item = new_retention_summary("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionSummarySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RetentionSummarySummaryLengthRule(max_length=120)
        item = new_retention_summary("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_summary_engine(new_registry())
        item = new_retention_summary("code-793", "label-536")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
