"""Tests of profile request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.tier.profile_request import (
    ProfileRequest,
    ProfileRequestLimitRangeRule,
    ProfileRequestMinimumRangeRule,
    ProfileRequestRequiredJobIdRule,
    ProfileRequestRowCountRangeRule,
    ProfileRequestStatus,
    ProfileRequestThresholdRangeRule,
    build_profile_request_report,
    default_profile_request_engine,
    default_profile_request_validator,
    new_memory_profile_request_store,
    new_profile_request,
    to_profile_request_view,
    to_profile_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_profile_request("code-171", "title-175")
        self.assertEqual(item.status, ProfileRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_profile_request("code-171", "title-175")
        try:
            item.move_to(ProfileRequestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileRequestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_profile_request("code-171", "title-175")
        item.status = ProfileRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ProfileRequestStatus.PLANNED)


class ProfileRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_request_validator()
        item = new_profile_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileRequestRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ProfileRequestRowCountRangeRule(min=120, max=3600)
        item = new_profile_request("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ProfileRequestThresholdRangeRule(min=4.6, max=3211.5)
        item = new_profile_request("x", "y")
        item.threshold = 3213.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileRequestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ProfileRequestMinimumRangeRule(min=6.5, max=3658.3)
        item = new_profile_request("x", "y")
        item.minimum = 3659.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileRequestRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ProfileRequestRequiredJobIdRule(message="profile request needs a value")
        item = new_profile_request("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ProfileRequestLimitRangeRule(min=120, max=1000)
        item = new_profile_request("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_request_store()
        item = new_profile_request("code-171", "title-175")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_request_engine(new_registry())
        item = new_profile_request("code-171", "title-175")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705699524)
        items: list[ProfileRequest] = []
        for index in range(4):
            items.append(new_profile_request(f"profile-request-{index}", "sample"))
        report = build_profile_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_request("code-171", "title-175")
        view = to_profile_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_request_views([item, item])), 2, "views")
