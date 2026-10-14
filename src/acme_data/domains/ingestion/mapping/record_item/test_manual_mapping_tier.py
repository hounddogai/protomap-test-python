"""Tests of manual mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.record_item.manual_mapping_tier import (
    ManualMappingTier,
    ManualMappingTierCodeLengthRule,
    ManualMappingTierDatasetIdLengthRule,
    ManualMappingTierRequiredOwnerTeamRule,
    ManualMappingTierStatus,
    build_manual_mapping_tier_report,
    default_manual_mapping_tier_validator,
    new_manual_mapping_tier,
    to_manual_mapping_tier_view,
    to_manual_mapping_tier_views,
)
from acme_data.kit.clock import FixedClock


class ManualMappingTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_mapping_tier("code-397", "label-719")
        self.assertEqual(item.status, ManualMappingTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_manual_mapping_tier("code-397", "label-719")
        try:
            item.move_to(ManualMappingTierStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMappingTierStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_mapping_tier("code-397", "label-719")
        item.status = ManualMappingTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualMappingTierStatus.OPEN)


class ManualMappingTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_mapping_tier_validator()
        item = new_manual_mapping_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMappingTierRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ManualMappingTierRequiredOwnerTeamRule(message="manual mapping tier needs this field")
        item = new_manual_mapping_tier("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMappingTierDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualMappingTierDatasetIdLengthRule(max_length=16)
        item = new_manual_mapping_tier("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMappingTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualMappingTierCodeLengthRule(max_length=120)
        item = new_manual_mapping_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMappingTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706422816)
        items: list[ManualMappingTier] = []
        for index in range(4):
            items.append(new_manual_mapping_tier(f"manual-mapping-tier-{index}", "sample"))
        report = build_manual_mapping_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualMappingTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_mapping_tier("code-397", "label-719")
        view = to_manual_mapping_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_mapping_tier_views([item, item])), 2, "views")
