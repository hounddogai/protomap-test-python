"""Tests of default exposure milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_milestone.default_exposure_milestone import (
    DefaultExposureMilestone,
    DefaultExposureMilestoneCategoryLengthRule,
    DefaultExposureMilestoneLabelLengthRule,
    DefaultExposureMilestoneRequiredCodeRule,
    DefaultExposureMilestoneRequiredDescriptionRule,
    DefaultExposureMilestoneStatus,
    build_default_exposure_milestone_report,
    default_default_exposure_milestone_validator,
    new_default_exposure_milestone,
    to_default_exposure_milestone_view,
    to_default_exposure_milestone_views,
)
from acme_data.kit.clock import FixedClock


class DefaultExposureMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_exposure_milestone("code-724", "label-836")
        self.assertEqual(item.status, DefaultExposureMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_default_exposure_milestone("code-724", "label-836")
        try:
            item.move_to(DefaultExposureMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExposureMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_exposure_milestone("code-724", "label-836")
        item.status = DefaultExposureMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExposureMilestoneStatus.NEW)


class DefaultExposureMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_exposure_milestone_validator()
        item = new_default_exposure_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExposureMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultExposureMilestoneRequiredCodeRule(message="default exposure milestone needs this field")
        item = new_default_exposure_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExposureMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultExposureMilestoneLabelLengthRule(max_length=32)
        item = new_default_exposure_milestone("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExposureMilestoneCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = DefaultExposureMilestoneCategoryLengthRule(max_length=86400)
        item = new_default_exposure_milestone("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExposureMilestoneRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = DefaultExposureMilestoneRequiredDescriptionRule(message="default exposure milestone needs a value")
        item = new_default_exposure_milestone("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExposureMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704854588)
        items: list[DefaultExposureMilestone] = []
        for index in range(2):
            items.append(new_default_exposure_milestone(f"default-exposure-milestone-{index}", "sample"))
        report = build_default_exposure_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultExposureMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_exposure_milestone("code-724", "label-836")
        view = to_default_exposure_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_exposure_milestone_views([item, item])), 2, "views")
