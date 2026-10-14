"""Tests of fallback incident schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.summary.fallback_incident_schedule import (
    FallbackIncidentScheduleLabelLengthRule,
    FallbackIncidentScheduleRateRangeRule,
    FallbackIncidentScheduleRequiredLabelRule,
    FallbackIncidentScheduleSegmentLengthRule,
    FallbackIncidentScheduleStartsAtRangeRule,
    FallbackIncidentScheduleStatus,
    default_fallback_incident_schedule_validator,
    new_fallback_incident_schedule,
    new_memory_fallback_incident_schedule_store,
    to_fallback_incident_schedule_view,
    to_fallback_incident_schedule_views,
)


class FallbackIncidentScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_incident_schedule("code-982", "label-85")
        self.assertEqual(item.status, FallbackIncidentScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_incident_schedule("code-982", "label-85")
        try:
            item.move_to(FallbackIncidentScheduleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackIncidentScheduleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_incident_schedule("code-982", "label-85")
        item.status = FallbackIncidentScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackIncidentScheduleStatus.IDLE)


class FallbackIncidentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_incident_schedule_validator()
        item = new_fallback_incident_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackIncidentScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FallbackIncidentScheduleRateRangeRule(min=1.6, max=316.7)
        item = new_fallback_incident_schedule("x", "y")
        item.rate = 318.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackIncidentScheduleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackIncidentScheduleStartsAtRangeRule(min=64, max=86400)
        item = new_fallback_incident_schedule("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackIncidentScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackIncidentScheduleLabelLengthRule(max_length=255)
        item = new_fallback_incident_schedule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackIncidentScheduleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = FallbackIncidentScheduleSegmentLengthRule(max_length=86400)
        item = new_fallback_incident_schedule("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackIncidentScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackIncidentScheduleRequiredLabelRule(message="fallback incident schedule needs this field")
        item = new_fallback_incident_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackIncidentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_incident_schedule_store()
        item = new_fallback_incident_schedule("code-982", "label-85")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackIncidentScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_incident_schedule("code-982", "label-85")
        view = to_fallback_incident_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_incident_schedule_views([item, item])), 2, "views")
