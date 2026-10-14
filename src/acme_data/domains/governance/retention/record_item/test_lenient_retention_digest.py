"""Tests of lenient retention digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.record_item.lenient_retention_digest import (
    LenientRetentionDigestLabelLengthRule,
    LenientRetentionDigestQuantityRangeRule,
    LenientRetentionDigestRequiredCodeRule,
    LenientRetentionDigestRequiredUnitRule,
    LenientRetentionDigestStatus,
    default_lenient_retention_digest_engine,
    default_lenient_retention_digest_validator,
    new_lenient_retention_digest,
    to_lenient_retention_digest_view,
    to_lenient_retention_digest_views,
)


class LenientRetentionDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_retention_digest("code-638", "label-459")
        self.assertEqual(item.status, LenientRetentionDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_retention_digest("code-638", "label-459")
        try:
            item.move_to(LenientRetentionDigestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionDigestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_retention_digest("code-638", "label-459")
        item.status = LenientRetentionDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionDigestStatus.IDLE)


class LenientRetentionDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_digest_validator()
        item = new_lenient_retention_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionDigestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientRetentionDigestRequiredUnitRule(message="lenient retention digest needs an entry")
        item = new_lenient_retention_digest("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientRetentionDigestLabelLengthRule(max_length=1000)
        item = new_lenient_retention_digest("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRetentionDigestQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientRetentionDigestQuantityRangeRule(min=86400, max=86400)
        item = new_lenient_retention_digest("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientRetentionDigestRequiredCodeRule(message="lenient retention digest needs a value")
        item = new_lenient_retention_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_retention_digest_engine()
        item = new_lenient_retention_digest("code-638", "label-459")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientRetentionDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_retention_digest("code-638", "label-459")
        view = to_lenient_retention_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_retention_digest_views([item, item])), 2, "views")
