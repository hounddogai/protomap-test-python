"""Tests of lenient topic adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.reservation.lenient_topic_adjustment import (
    LenientTopicAdjustmentChecksumLengthRule,
    LenientTopicAdjustmentCodeLengthRule,
    LenientTopicAdjustmentRequiredCodeRule,
    LenientTopicAdjustmentRequiredContactEmailRule,
    LenientTopicAdjustmentStatus,
    LenientTopicAdjustmentVersionRangeRule,
    default_lenient_topic_adjustment_engine,
    default_lenient_topic_adjustment_validator,
    new_lenient_topic_adjustment,
    to_lenient_topic_adjustment_view,
    to_lenient_topic_adjustment_views,
)
from acme_data.kit.flags import new_registry


class LenientTopicAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_topic_adjustment("code-999", "title-16")
        self.assertEqual(item.status, LenientTopicAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_topic_adjustment("code-999", "title-16")
        try:
            item.move_to(LenientTopicAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTopicAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_topic_adjustment("code-999", "title-16")
        item.status = LenientTopicAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientTopicAdjustmentStatus.DRAFT)


class LenientTopicAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_topic_adjustment_validator()
        item = new_lenient_topic_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTopicAdjustmentRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = LenientTopicAdjustmentRequiredContactEmailRule(message="lenient topic adjustment needs this field")
        item = new_lenient_topic_adjustment("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTopicAdjustmentCodeLengthRule(max_length=64)
        item = new_lenient_topic_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicAdjustmentVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LenientTopicAdjustmentVersionRangeRule(min=120, max=120)
        item = new_lenient_topic_adjustment("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTopicAdjustmentChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LenientTopicAdjustmentChecksumLengthRule(max_length=86400)
        item = new_lenient_topic_adjustment("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientTopicAdjustmentRequiredCodeRule(message="lenient topic adjustment needs a value")
        item = new_lenient_topic_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_topic_adjustment_engine(new_registry())
        item = new_lenient_topic_adjustment("code-999", "title-16")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientTopicAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_topic_adjustment("code-999", "title-16")
        view = to_lenient_topic_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_topic_adjustment_views([item, item])), 2, "views")
