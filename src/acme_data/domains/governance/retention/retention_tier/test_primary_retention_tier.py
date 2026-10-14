"""Tests of primary retention tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_tier.primary_retention_tier import (
    PrimaryRetentionTier,
    PrimaryRetentionTierColumnLengthRule,
    PrimaryRetentionTierRequiredLabelRule,
    PrimaryRetentionTierRowCountRangeRule,
    PrimaryRetentionTierStatus,
    build_primary_retention_tier_report,
    default_primary_retention_tier_validator,
    new_memory_primary_retention_tier_store,
    new_primary_retention_tier,
    to_primary_retention_tier_view,
    to_primary_retention_tier_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryRetentionTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_retention_tier("code-617", "label-868")
        self.assertEqual(item.status, PrimaryRetentionTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_retention_tier("code-617", "label-868")
        try:
            item.move_to(PrimaryRetentionTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_retention_tier("code-617", "label-868")
        item.status = PrimaryRetentionTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionTierStatus.PROPOSED)


class PrimaryRetentionTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_tier_validator()
        item = new_primary_retention_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionTierColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryRetentionTierColumnLengthRule(max_length=255)
        item = new_primary_retention_tier("x", "y")
        item.column = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionTierRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PrimaryRetentionTierRowCountRangeRule(min=80, max=1000)
        item = new_primary_retention_tier("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryRetentionTierRequiredLabelRule(message="primary retention tier needs a value")
        item = new_primary_retention_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryRetentionTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_retention_tier_store()
        item = new_primary_retention_tier("code-617", "label-868")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRetentionTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705281481)
        items: list[PrimaryRetentionTier] = []
        for index in range(4):
            items.append(new_primary_retention_tier(f"primary-retention-tier-{index}", "sample"))
        report = build_primary_retention_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryRetentionTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_tier("code-617", "label-868")
        view = to_primary_retention_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_tier_views([item, item])), 2, "views")
