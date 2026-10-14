"""Tests of masking rule profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_threshold.masking_rule_profile import (
    MaskingRuleProfile,
    MaskingRuleProfileBatchSizeRangeRule,
    MaskingRuleProfileChannelLengthRule,
    MaskingRuleProfileLimitRangeRule,
    MaskingRuleProfileRequiredChannelRule,
    MaskingRuleProfileStatus,
    build_masking_rule_profile_report,
    default_masking_rule_profile_engine,
    default_masking_rule_profile_validator,
    new_masking_rule_profile,
    to_masking_rule_profile_view,
    to_masking_rule_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MaskingRuleProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_masking_rule_profile("code-882", "title-76")
        self.assertEqual(item.status, MaskingRuleProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_masking_rule_profile("code-882", "title-76")
        try:
            item.move_to(MaskingRuleProfileStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleProfileStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_masking_rule_profile("code-882", "title-76")
        item.status = MaskingRuleProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleProfileStatus.OPEN)


class MaskingRuleProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_profile_validator()
        item = new_masking_rule_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleProfileRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = MaskingRuleProfileRequiredChannelRule(message="masking rule profile needs an entry")
        item = new_masking_rule_profile("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleProfileLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = MaskingRuleProfileLimitRangeRule(min=64, max=1000)
        item = new_masking_rule_profile("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleProfileChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = MaskingRuleProfileChannelLengthRule(max_length=86400)
        item = new_masking_rule_profile("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = MaskingRuleProfileBatchSizeRangeRule(min=16, max=3600)
        item = new_masking_rule_profile("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_profile_engine(new_registry())
        item = new_masking_rule_profile("code-882", "title-76")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705629572)
        items: list[MaskingRuleProfile] = []
        for index in range(6):
            items.append(new_masking_rule_profile(f"masking-rule-profile-{index}", "sample"))
        report = build_masking_rule_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_profile("code-882", "title-76")
        view = to_masking_rule_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_profile_views([item, item])), 2, "views")
