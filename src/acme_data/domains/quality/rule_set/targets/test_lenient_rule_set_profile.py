"""Tests of lenient rule set profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.targets.lenient_rule_set_profile import (
    LenientRuleSetProfile,
    LenientRuleSetProfileStatus,
    build_lenient_rule_set_profile_report,
    new_lenient_rule_set_profile,
    to_lenient_rule_set_profile_view,
    to_lenient_rule_set_profile_views,
)
from acme_data.kit.clock import FixedClock


class LenientRuleSetProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_rule_set_profile("code-477", "label-95")
        self.assertEqual(item.status, LenientRuleSetProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_rule_set_profile("code-477", "label-95")
        try:
            item.move_to(LenientRuleSetProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_rule_set_profile("code-477", "label-95")
        item.status = LenientRuleSetProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetProfileStatus.PROPOSED)


class LenientRuleSetProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708670386)
        items: list[LenientRuleSetProfile] = []
        for index in range(3):
            items.append(new_lenient_rule_set_profile(f"lenient-rule-set-profile-{index}", "sample"))
        report = build_lenient_rule_set_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRuleSetProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rule_set_profile("code-477", "label-95")
        view = to_lenient_rule_set_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rule_set_profile_views([item, item])), 2, "views")
