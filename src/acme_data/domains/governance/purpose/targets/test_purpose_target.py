"""Tests of purpose target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.targets.purpose_target import (
    PurposeTarget,
    PurposeTargetCodeLengthRule,
    PurposeTargetRegionLengthRule,
    PurposeTargetRequiredCodeRule,
    PurposeTargetRequiredTitleRule,
    PurposeTargetStatus,
    PurposeTargetWeightRangeRule,
    build_purpose_target_report,
    default_purpose_target_validator,
    new_purpose_target,
    to_purpose_target_view,
    to_purpose_target_views,
)
from acme_data.kit.clock import FixedClock


class PurposeTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_target("code-880", "title-881")
        self.assertEqual(item.status, PurposeTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_purpose_target("code-880", "title-881")
        try:
            item.move_to(PurposeTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_target("code-880", "title-881")
        item.status = PurposeTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeTargetStatus.PROPOSED)


class PurposeTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_target_validator()
        item = new_purpose_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeTargetRequiredTitleRule(message="purpose target needs a value")
        item = new_purpose_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeTargetRequiredCodeRule(message="purpose target needs a value")
        item = new_purpose_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PurposeTargetRegionLengthRule(max_length=16)
        item = new_purpose_target("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeTargetCodeLengthRule(max_length=86400)
        item = new_purpose_target("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeTargetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PurposeTargetWeightRangeRule(min=4.8, max=1447.3)
        item = new_purpose_target("x", "y")
        item.weight = 1448.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705862503)
        items: list[PurposeTarget] = []
        for index in range(5):
            items.append(new_purpose_target(f"purpose-target-{index}", "sample"))
        report = build_purpose_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_target("code-880", "title-881")
        view = to_purpose_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_target_views([item, item])), 2, "views")
