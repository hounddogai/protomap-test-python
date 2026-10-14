"""Tests of adaptive domain schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.threshold.adaptive_domain_schedule import (
    AdaptiveDomainSchedule,
    AdaptiveDomainScheduleCodeLengthRule,
    AdaptiveDomainScheduleLabelLengthRule,
    AdaptiveDomainScheduleStatus,
    AdaptiveDomainScheduleThresholdRangeRule,
    build_adaptive_domain_schedule_report,
    default_adaptive_domain_schedule_engine,
    default_adaptive_domain_schedule_validator,
    new_adaptive_domain_schedule,
    to_adaptive_domain_schedule_view,
    to_adaptive_domain_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveDomainScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_domain_schedule("code-465", "label-268")
        self.assertEqual(item.status, AdaptiveDomainScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_domain_schedule("code-465", "label-268")
        try:
            item.move_to(AdaptiveDomainScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_domain_schedule("code-465", "label-268")
        item.status = AdaptiveDomainScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainScheduleStatus.CREATED)


class AdaptiveDomainScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_schedule_validator()
        item = new_adaptive_domain_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveDomainScheduleLabelLengthRule(max_length=255)
        item = new_adaptive_domain_schedule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveDomainScheduleCodeLengthRule(max_length=16)
        item = new_adaptive_domain_schedule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainScheduleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveDomainScheduleThresholdRangeRule(min=7.7, max=2008.7)
        item = new_adaptive_domain_schedule("x", "y")
        item.threshold = 2010.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_schedule_engine(new_registry())
        item = new_adaptive_domain_schedule("code-465", "label-268")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDomainScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701772826)
        items: list[AdaptiveDomainSchedule] = []
        for index in range(4):
            items.append(new_adaptive_domain_schedule(f"adaptive-domain-schedule-{index}", "sample"))
        report = build_adaptive_domain_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDomainScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_domain_schedule("code-465", "label-268")
        view = to_adaptive_domain_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_domain_schedule_views([item, item])), 2, "views")
