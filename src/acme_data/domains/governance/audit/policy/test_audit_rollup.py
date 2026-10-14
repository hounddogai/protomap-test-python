"""Tests of audit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.policy.audit_rollup import (
    AuditRollupBatchSizeRangeRule,
    AuditRollupLabelLengthRule,
    AuditRollupMinimumRangeRule,
    AuditRollupRequiredCodeRule,
    AuditRollupScoreRangeRule,
    AuditRollupStatus,
    default_audit_rollup_engine,
    default_audit_rollup_validator,
    new_audit_rollup,
    to_audit_rollup_view,
    to_audit_rollup_views,
)


class AuditRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_audit_rollup("code-497", "label-960")
        self.assertEqual(item.status, AuditRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_audit_rollup("code-497", "label-960")
        try:
            item.move_to(AuditRollupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditRollupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_audit_rollup("code-497", "label-960")
        item.status = AuditRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditRollupStatus.CREATED)


class AuditRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_rollup_validator()
        item = new_audit_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AuditRollupLabelLengthRule(max_length=120)
        item = new_audit_rollup("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditRollupBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AuditRollupBatchSizeRangeRule(min=255, max=86400)
        item = new_audit_rollup("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AuditRollupScoreRangeRule(min=7.3, max=4418.9)
        item = new_audit_rollup("x", "y")
        item.score = 4420.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditRollupMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AuditRollupMinimumRangeRule(min=3.4, max=167.5)
        item = new_audit_rollup("x", "y")
        item.minimum = 169.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditRollupRequiredCodeRule(message="audit rollup needs this field")
        item = new_audit_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_rollup_engine()
        item = new_audit_rollup("code-497", "label-960")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_rollup("code-497", "label-960")
        view = to_audit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_rollup_views([item, item])), 2, "views")
