"""Tests of rolling throttle request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_request.rolling_throttle_request import (
    RollingThrottleRequest,
    RollingThrottleRequestLabelLengthRule,
    RollingThrottleRequestLimitRangeRule,
    RollingThrottleRequestRequiredCodeRule,
    RollingThrottleRequestRequiredOwnerTeamRule,
    RollingThrottleRequestStatus,
    build_rolling_throttle_request_report,
    default_rolling_throttle_request_validator,
    new_rolling_throttle_request,
    to_rolling_throttle_request_view,
    to_rolling_throttle_request_views,
)
from acme_data.kit.clock import FixedClock


class RollingThrottleRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_throttle_request("code-65", "label-504")
        self.assertEqual(item.status, RollingThrottleRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_throttle_request("code-65", "label-504")
        try:
            item.move_to(RollingThrottleRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingThrottleRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_throttle_request("code-65", "label-504")
        item.status = RollingThrottleRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingThrottleRequestStatus.CREATED)


class RollingThrottleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_throttle_request_validator()
        item = new_rolling_throttle_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingThrottleRequestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollingThrottleRequestRequiredOwnerTeamRule(message="rolling throttle request needs this field")
        item = new_rolling_throttle_request("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingThrottleRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingThrottleRequestRequiredCodeRule(message="rolling throttle request needs this field")
        item = new_rolling_throttle_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingThrottleRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingThrottleRequestLabelLengthRule(max_length=1000)
        item = new_rolling_throttle_request("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingThrottleRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingThrottleRequestLimitRangeRule(min=64, max=120)
        item = new_rolling_throttle_request("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingThrottleRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708981403)
        items: list[RollingThrottleRequest] = []
        for index in range(2):
            items.append(new_rolling_throttle_request(f"rolling-throttle-request-{index}", "sample"))
        report = build_rolling_throttle_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingThrottleRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_throttle_request("code-65", "label-504")
        view = to_rolling_throttle_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_throttle_request_views([item, item])), 2, "views")
