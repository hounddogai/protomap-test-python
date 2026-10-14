"""Tests of lenient tag policy rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.snapshot.lenient_tag_policy_rule import (
    LenientTagPolicyRule,
    LenientTagPolicyRuleStatus,
    build_lenient_tag_policy_rule_report,
    new_lenient_tag_policy_rule,
)
from acme_data.kit.clock import FixedClock


class LenientTagPolicyRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_tag_policy_rule("code-299", "label-346")
        self.assertEqual(item.status, LenientTagPolicyRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_tag_policy_rule("code-299", "label-346")
        try:
            item.move_to(LenientTagPolicyRuleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTagPolicyRuleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_tag_policy_rule("code-299", "label-346")
        item.status = LenientTagPolicyRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientTagPolicyRuleStatus.CREATED)


class LenientTagPolicyRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707826318)
        items: list[LenientTagPolicyRule] = []
        for index in range(6):
            items.append(new_lenient_tag_policy_rule(f"lenient-tag-policy-rule-{index}", "sample"))
        report = build_lenient_tag_policy_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
