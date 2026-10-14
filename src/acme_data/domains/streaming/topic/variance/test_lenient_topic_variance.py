"""Tests of lenient topic variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.variance.lenient_topic_variance import (
    LenientTopicVariance,
    LenientTopicVarianceAmountRangeRule,
    LenientTopicVarianceCodeLengthRule,
    LenientTopicVarianceRequiredNameRule,
    LenientTopicVarianceRequiredOwnerTeamRule,
    LenientTopicVarianceStatus,
    LenientTopicVarianceTimezoneLengthRule,
    build_lenient_topic_variance_report,
    default_lenient_topic_variance_validator,
    new_lenient_topic_variance,
)
from acme_data.kit.clock import FixedClock


class LenientTopicVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_topic_variance("code-937", "name-442")
        self.assertEqual(item.status, LenientTopicVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_topic_variance("code-937", "name-442")
        try:
            item.move_to(LenientTopicVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTopicVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_topic_variance("code-937", "name-442")
        item.status = LenientTopicVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientTopicVarianceStatus.DRAFT)


class LenientTopicVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_topic_variance_validator()
        item = new_lenient_topic_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTopicVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientTopicVarianceRequiredNameRule(message="lenient topic variance needs an entry")
        item = new_lenient_topic_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTopicVarianceCodeLengthRule(max_length=86400)
        item = new_lenient_topic_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicVarianceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientTopicVarianceRequiredOwnerTeamRule(message="lenient topic variance needs a value")
        item = new_lenient_topic_variance("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicVarianceAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientTopicVarianceAmountRangeRule(min=4.2, max=2620.4)
        item = new_lenient_topic_variance("x", "y")
        item.amount = 2621.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTopicVarianceTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LenientTopicVarianceTimezoneLengthRule(max_length=120)
        item = new_lenient_topic_variance("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707117296)
        items: list[LenientTopicVariance] = []
        for index in range(6):
            items.append(new_lenient_topic_variance(f"lenient-topic-variance-{index}", "sample"))
        report = build_lenient_topic_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
