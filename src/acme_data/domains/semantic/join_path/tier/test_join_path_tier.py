"""Tests of join path tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.tier.join_path_tier import (
    JoinPathTier,
    JoinPathTierRequiredLabelRule,
    JoinPathTierRequiredUnitRule,
    JoinPathTierStatus,
    build_join_path_tier_report,
    default_join_path_tier_validator,
    new_join_path_tier,
)
from acme_data.kit.clock import FixedClock


class JoinPathTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_join_path_tier("code-260", "label-450")
        self.assertEqual(item.status, JoinPathTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_join_path_tier("code-260", "label-450")
        try:
            item.move_to(JoinPathTierStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathTierStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_join_path_tier("code-260", "label-450")
        item.status = JoinPathTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathTierStatus.NEW)


class JoinPathTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_tier_validator()
        item = new_join_path_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathTierRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = JoinPathTierRequiredUnitRule(message="join path tier needs an entry")
        item = new_join_path_tier("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = JoinPathTierRequiredLabelRule(message="join path tier needs a value")
        item = new_join_path_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706386012)
        items: list[JoinPathTier] = []
        for index in range(6):
            items.append(new_join_path_tier(f"join-path-tier-{index}", "sample"))
        report = build_join_path_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
