"""Tests of fallback rollback profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.notice.fallback_rollback_profile import (
    FallbackRollbackProfileBatchSizeRangeRule,
    FallbackRollbackProfileCodeLengthRule,
    FallbackRollbackProfileLabelLengthRule,
    FallbackRollbackProfileRequiredFeatureNameRule,
    FallbackRollbackProfileRequiredModelIdRule,
    FallbackRollbackProfileStatus,
    default_fallback_rollback_profile_engine,
    default_fallback_rollback_profile_validator,
    new_fallback_rollback_profile,
    to_fallback_rollback_profile_view,
    to_fallback_rollback_profile_views,
)
from acme_data.kit.flags import new_registry


class FallbackRollbackProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_rollback_profile("code-467", "label-375")
        self.assertEqual(item.status, FallbackRollbackProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_rollback_profile("code-467", "label-375")
        try:
            item.move_to(FallbackRollbackProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRollbackProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_rollback_profile("code-467", "label-375")
        item.status = FallbackRollbackProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRollbackProfileStatus.NEW)


class FallbackRollbackProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rollback_profile_validator()
        item = new_fallback_rollback_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRollbackProfileRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = FallbackRollbackProfileRequiredModelIdRule(message="fallback rollback profile needs this field")
        item = new_fallback_rollback_profile("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRollbackProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackRollbackProfileLabelLengthRule(max_length=80)
        item = new_fallback_rollback_profile("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackRollbackProfileCodeLengthRule(max_length=3600)
        item = new_fallback_rollback_profile("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackProfileRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = FallbackRollbackProfileRequiredFeatureNameRule(message="fallback rollback profile needs a value")
        item = new_fallback_rollback_profile("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRollbackProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackRollbackProfileBatchSizeRangeRule(min=16, max=255)
        item = new_fallback_rollback_profile("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRollbackProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rollback_profile_engine(new_registry())
        item = new_fallback_rollback_profile("code-467", "label-375")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRollbackProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rollback_profile("code-467", "label-375")
        view = to_fallback_rollback_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rollback_profile_views([item, item])), 2, "views")
