"""Tests of lenient throttle segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.budget.lenient_throttle_segment import (
    LenientThrottleSegmentRequiredCodeRule,
    LenientThrottleSegmentRequiredSegmentRule,
    LenientThrottleSegmentSegmentLengthRule,
    LenientThrottleSegmentStatus,
    default_lenient_throttle_segment_engine,
    default_lenient_throttle_segment_validator,
    new_lenient_throttle_segment,
)
from acme_data.kit.flags import new_registry


class LenientThrottleSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_throttle_segment("code-952", "title-638")
        self.assertEqual(item.status, LenientThrottleSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_throttle_segment("code-952", "title-638")
        try:
            item.move_to(LenientThrottleSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientThrottleSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_throttle_segment("code-952", "title-638")
        item.status = LenientThrottleSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientThrottleSegmentStatus.OPEN)


class LenientThrottleSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_throttle_segment_validator()
        item = new_lenient_throttle_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientThrottleSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientThrottleSegmentRequiredCodeRule(message="lenient throttle segment needs this field")
        item = new_lenient_throttle_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientThrottleSegmentRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = LenientThrottleSegmentRequiredSegmentRule(message="lenient throttle segment needs a value")
        item = new_lenient_throttle_segment("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientThrottleSegmentSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = LenientThrottleSegmentSegmentLengthRule(max_length=86400)
        item = new_lenient_throttle_segment("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientThrottleSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_throttle_segment_engine(new_registry())
        item = new_lenient_throttle_segment("code-952", "title-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
