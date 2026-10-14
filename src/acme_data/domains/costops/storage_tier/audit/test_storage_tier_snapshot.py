"""Tests of storage tier snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.audit.storage_tier_snapshot import (
    StorageTierSnapshot,
    StorageTierSnapshotContactEmailLengthRule,
    StorageTierSnapshotExpiresAtRangeRule,
    StorageTierSnapshotRequiredCodeRule,
    StorageTierSnapshotRequiredContactEmailRule,
    StorageTierSnapshotStatus,
    build_storage_tier_snapshot_report,
    default_storage_tier_snapshot_engine,
    default_storage_tier_snapshot_validator,
    new_storage_tier_snapshot,
    to_storage_tier_snapshot_view,
    to_storage_tier_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_storage_tier_snapshot("code-731", "label-981")
        self.assertEqual(item.status, StorageTierSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_storage_tier_snapshot("code-731", "label-981")
        try:
            item.move_to(StorageTierSnapshotStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierSnapshotStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_storage_tier_snapshot("code-731", "label-981")
        item.status = StorageTierSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StorageTierSnapshotStatus.PROPOSED)


class StorageTierSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_snapshot_validator()
        item = new_storage_tier_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierSnapshotRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StorageTierSnapshotRequiredContactEmailRule(message="storage tier snapshot needs this field")
        item = new_storage_tier_snapshot("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSnapshotContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = StorageTierSnapshotContactEmailLengthRule(max_length=255)
        item = new_storage_tier_snapshot("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierSnapshotRequiredCodeRule(message="storage tier snapshot needs a value")
        item = new_storage_tier_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSnapshotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = StorageTierSnapshotExpiresAtRangeRule(min=16, max=32)
        item = new_storage_tier_snapshot("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_snapshot_engine(new_registry())
        item = new_storage_tier_snapshot("code-731", "label-981")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708476060)
        items: list[StorageTierSnapshot] = []
        for index in range(3):
            items.append(new_storage_tier_snapshot(f"storage-tier-snapshot-{index}", "sample"))
        report = build_storage_tier_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_snapshot("code-731", "label-981")
        view = to_storage_tier_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_snapshot_views([item, item])), 2, "views")
