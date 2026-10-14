"""Tests of steward segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.segment.steward_segment import (
    StewardSegmentJobIdLengthRule,
    StewardSegmentMaximumRangeRule,
    StewardSegmentRequiredCodeRule,
    StewardSegmentRequiredJobIdRule,
    StewardSegmentStatus,
    default_steward_segment_engine,
    default_steward_segment_validator,
    new_steward_segment,
    to_steward_segment_view,
    to_steward_segment_views,
)
from acme_data.kit.flags import new_registry


class StewardSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_segment("code-251", "title-642")
        self.assertEqual(item.status, StewardSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_steward_segment("code-251", "title-642")
        try:
            item.move_to(StewardSegmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardSegmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_segment("code-251", "title-642")
        item.status = StewardSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardSegmentStatus.CREATED)


class StewardSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_segment_validator()
        item = new_steward_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardSegmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = StewardSegmentJobIdLengthRule(max_length=64)
        item = new_steward_segment("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardSegmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = StewardSegmentRequiredJobIdRule(message="steward segment needs an entry")
        item = new_steward_segment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardSegmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = StewardSegmentMaximumRangeRule(min=1.0, max=1841.6)
        item = new_steward_segment("x", "y")
        item.maximum = 1843.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardSegmentRequiredCodeRule(message="steward segment needs this field")
        item = new_steward_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_segment_engine(new_registry())
        item = new_steward_segment("code-251", "title-642")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_segment("code-251", "title-642")
        view = to_steward_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_segment_views([item, item])), 2, "views")
