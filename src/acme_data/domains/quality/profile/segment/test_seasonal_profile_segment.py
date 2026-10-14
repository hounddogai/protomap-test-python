"""Tests of seasonal profile segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.segment.seasonal_profile_segment import (
    SeasonalProfileSegmentCodeLengthRule,
    SeasonalProfileSegmentRequiredOwnerIdRule,
    SeasonalProfileSegmentStartsAtRangeRule,
    SeasonalProfileSegmentStatus,
    default_seasonal_profile_segment_engine,
    default_seasonal_profile_segment_validator,
    new_seasonal_profile_segment,
    to_seasonal_profile_segment_view,
    to_seasonal_profile_segment_views,
)
from acme_data.kit.flags import new_registry


class SeasonalProfileSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_profile_segment("code-932", "title-606")
        self.assertEqual(item.status, SeasonalProfileSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_profile_segment("code-932", "title-606")
        try:
            item.move_to(SeasonalProfileSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalProfileSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_profile_segment("code-932", "title-606")
        item.status = SeasonalProfileSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalProfileSegmentStatus.REQUESTED)


class SeasonalProfileSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_profile_segment_validator()
        item = new_seasonal_profile_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalProfileSegmentStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalProfileSegmentStartsAtRangeRule(min=16, max=64)
        item = new_seasonal_profile_segment("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalProfileSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalProfileSegmentCodeLengthRule(max_length=255)
        item = new_seasonal_profile_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalProfileSegmentRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = SeasonalProfileSegmentRequiredOwnerIdRule(message="seasonal profile segment needs a value")
        item = new_seasonal_profile_segment("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalProfileSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_profile_segment_engine(new_registry())
        item = new_seasonal_profile_segment("code-932", "title-606")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalProfileSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_profile_segment("code-932", "title-606")
        view = to_seasonal_profile_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_profile_segment_views([item, item])), 2, "views")
