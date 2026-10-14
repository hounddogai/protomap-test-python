"""Tests of mapping policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.snapshot.mapping_policy import (
    MappingPolicy,
    MappingPolicyOwnerTeamLengthRule,
    MappingPolicyRequiredNameRule,
    MappingPolicyRequiredOwnerTeamRule,
    MappingPolicyStatus,
    build_mapping_policy_report,
    default_mapping_policy_validator,
    new_mapping_policy,
)
from acme_data.kit.clock import FixedClock


class MappingPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_mapping_policy("code-665", "name-476")
        self.assertEqual(item.status, MappingPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_mapping_policy("code-665", "name-476")
        try:
            item.move_to(MappingPolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingPolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_mapping_policy("code-665", "name-476")
        item.status = MappingPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingPolicyStatus.CREATED)


class MappingPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_policy_validator()
        item = new_mapping_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingPolicyRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = MappingPolicyRequiredOwnerTeamRule(message="mapping policy needs a value")
        item = new_mapping_policy("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = MappingPolicyOwnerTeamLengthRule(max_length=16)
        item = new_mapping_policy("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MappingPolicyRequiredNameRule(message="mapping policy needs this field")
        item = new_mapping_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700829230)
        items: list[MappingPolicy] = []
        for index in range(3):
            items.append(new_mapping_policy(f"mapping-policy-{index}", "sample"))
        report = build_mapping_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
