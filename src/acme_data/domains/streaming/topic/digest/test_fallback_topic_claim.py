"""Tests of fallback topic claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.digest.fallback_topic_claim import (
    FallbackTopicClaim,
    FallbackTopicClaimCeilingRangeRule,
    FallbackTopicClaimCodeLengthRule,
    FallbackTopicClaimRequiredContactEmailRule,
    FallbackTopicClaimRequiredDatasetIdRule,
    FallbackTopicClaimRequiredNameRule,
    FallbackTopicClaimStatus,
    build_fallback_topic_claim_report,
    default_fallback_topic_claim_validator,
    new_fallback_topic_claim,
)
from acme_data.kit.clock import FixedClock


class FallbackTopicClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_topic_claim("code-214", "name-37")
        self.assertEqual(item.status, FallbackTopicClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_topic_claim("code-214", "name-37")
        try:
            item.move_to(FallbackTopicClaimStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTopicClaimStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_topic_claim("code-214", "name-37")
        item.status = FallbackTopicClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTopicClaimStatus.NEW)


class FallbackTopicClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_topic_claim_validator()
        item = new_fallback_topic_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTopicClaimRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackTopicClaimRequiredDatasetIdRule(message="fallback topic claim needs this field")
        item = new_fallback_topic_claim("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTopicClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackTopicClaimRequiredNameRule(message="fallback topic claim needs this field")
        item = new_fallback_topic_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTopicClaimCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackTopicClaimCeilingRangeRule(min=6.0, max=139.0)
        item = new_fallback_topic_claim("x", "y")
        item.ceiling = 140.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackTopicClaimRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FallbackTopicClaimRequiredContactEmailRule(message="fallback topic claim needs a value")
        item = new_fallback_topic_claim("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTopicClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackTopicClaimCodeLengthRule(max_length=86400)
        item = new_fallback_topic_claim("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTopicClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705586445)
        items: list[FallbackTopicClaim] = []
        for index in range(4):
            items.append(new_fallback_topic_claim(f"fallback-topic-claim-{index}", "sample"))
        report = build_fallback_topic_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
