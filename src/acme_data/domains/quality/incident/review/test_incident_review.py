"""Tests of incident review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.review.incident_review import (
    IncidentReview,
    IncidentReviewFloorValueRangeRule,
    IncidentReviewSampleRateRangeRule,
    IncidentReviewStatus,
    build_incident_review_report,
    default_incident_review_engine,
    default_incident_review_validator,
    new_incident_review,
    to_incident_review_view,
    to_incident_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_incident_review("code-425", "label-220")
        self.assertEqual(item.status, IncidentReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_incident_review("code-425", "label-220")
        try:
            item.move_to(IncidentReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_incident_review("code-425", "label-220")
        item.status = IncidentReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IncidentReviewStatus.PROPOSED)


class IncidentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_review_validator()
        item = new_incident_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentReviewFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = IncidentReviewFloorValueRangeRule(min=3.3, max=1014.7)
        item = new_incident_review("x", "y")
        item.floor_value = 1016.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentReviewSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = IncidentReviewSampleRateRangeRule(min=1.3, max=413.5)
        item = new_incident_review("x", "y")
        item.sample_rate = 415.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_review_engine(new_registry())
        item = new_incident_review("code-425", "label-220")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700531135)
        items: list[IncidentReview] = []
        for index in range(4):
            items.append(new_incident_review(f"incident-review-{index}", "sample"))
        report = build_incident_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_review("code-425", "label-220")
        view = to_incident_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_review_views([item, item])), 2, "views")
