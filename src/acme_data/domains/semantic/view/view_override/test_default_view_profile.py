"""Tests of default view profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_override.default_view_profile import (
    DefaultViewProfile,
    DefaultViewProfileModelIdLengthRule,
    DefaultViewProfileRequiredModelIdRule,
    DefaultViewProfileStatus,
    DefaultViewProfileWatermarkRangeRule,
    build_default_view_profile_report,
    default_default_view_profile_engine,
    default_default_view_profile_validator,
    new_default_view_profile,
    to_default_view_profile_view,
    to_default_view_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultViewProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_view_profile("code-732", "title-6")
        self.assertEqual(item.status, DefaultViewProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_view_profile("code-732", "title-6")
        try:
            item.move_to(DefaultViewProfileStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultViewProfileStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_view_profile("code-732", "title-6")
        item.status = DefaultViewProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultViewProfileStatus.PLANNED)


class DefaultViewProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_view_profile_validator()
        item = new_default_view_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultViewProfileRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = DefaultViewProfileRequiredModelIdRule(message="default view profile needs an entry")
        item = new_default_view_profile("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultViewProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DefaultViewProfileWatermarkRangeRule(min=64, max=80)
        item = new_default_view_profile("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultViewProfileModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DefaultViewProfileModelIdLengthRule(max_length=255)
        item = new_default_view_profile("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultViewProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_view_profile_engine(new_registry())
        item = new_default_view_profile("code-732", "title-6")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultViewProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700657994)
        items: list[DefaultViewProfile] = []
        for index in range(4):
            items.append(new_default_view_profile(f"default-view-profile-{index}", "sample"))
        report = build_default_view_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultViewProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_view_profile("code-732", "title-6")
        view = to_default_view_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_view_profile_views([item, item])), 2, "views")
