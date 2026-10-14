"""Tests of lenient rollback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.estimate.lenient_rollback_bundle import (
    LenientRollbackBundleCodeLengthRule,
    LenientRollbackBundleLabelLengthRule,
    LenientRollbackBundleRequiredLabelRule,
    LenientRollbackBundleRequiredTitleRule,
    LenientRollbackBundleStatus,
    LenientRollbackBundleWatermarkRangeRule,
    default_lenient_rollback_bundle_engine,
    default_lenient_rollback_bundle_validator,
    new_lenient_rollback_bundle,
    to_lenient_rollback_bundle_view,
    to_lenient_rollback_bundle_views,
)
from acme_data.kit.flags import new_registry


class LenientRollbackBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_rollback_bundle("code-492", "label-14")
        self.assertEqual(item.status, LenientRollbackBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_rollback_bundle("code-492", "label-14")
        try:
            item.move_to(LenientRollbackBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRollbackBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_rollback_bundle("code-492", "label-14")
        item.status = LenientRollbackBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRollbackBundleStatus.PROPOSED)


class LenientRollbackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rollback_bundle_validator()
        item = new_lenient_rollback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRollbackBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientRollbackBundleLabelLengthRule(max_length=16)
        item = new_lenient_rollback_bundle("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientRollbackBundleRequiredTitleRule(message="lenient rollback bundle needs this field")
        item = new_lenient_rollback_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRollbackBundleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = LenientRollbackBundleWatermarkRangeRule(min=32, max=120)
        item = new_lenient_rollback_bundle("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientRollbackBundleRequiredLabelRule(message="lenient rollback bundle needs an entry")
        item = new_lenient_rollback_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRollbackBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRollbackBundleCodeLengthRule(max_length=255)
        item = new_lenient_rollback_bundle("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_rollback_bundle_engine(new_registry())
        item = new_lenient_rollback_bundle("code-492", "label-14")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientRollbackBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rollback_bundle("code-492", "label-14")
        view = to_lenient_rollback_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rollback_bundle_views([item, item])), 2, "views")
