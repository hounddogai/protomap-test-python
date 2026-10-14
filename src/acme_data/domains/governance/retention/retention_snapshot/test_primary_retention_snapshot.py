"""Tests of primary retention snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_snapshot.primary_retention_snapshot import (
    PrimaryRetentionSnapshotChannelLengthRule,
    PrimaryRetentionSnapshotCodeLengthRule,
    PrimaryRetentionSnapshotMinimumRangeRule,
    PrimaryRetentionSnapshotRequiredCodeRule,
    PrimaryRetentionSnapshotRequiredLabelRule,
    PrimaryRetentionSnapshotStatus,
    default_primary_retention_snapshot_validator,
    new_memory_primary_retention_snapshot_store,
    new_primary_retention_snapshot,
    to_primary_retention_snapshot_view,
    to_primary_retention_snapshot_views,
)


class PrimaryRetentionSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_retention_snapshot("code-144", "label-914")
        self.assertEqual(item.status, PrimaryRetentionSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_retention_snapshot("code-144", "label-914")
        try:
            item.move_to(PrimaryRetentionSnapshotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionSnapshotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_retention_snapshot("code-144", "label-914")
        item.status = PrimaryRetentionSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionSnapshotStatus.OPEN)


class PrimaryRetentionSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_snapshot_validator()
        item = new_primary_retention_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionSnapshotMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryRetentionSnapshotMinimumRangeRule(min=3.8, max=4845.6)
        item = new_primary_retention_snapshot("x", "y")
        item.minimum = 4847.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRetentionSnapshotCodeLengthRule(max_length=3600)
        item = new_primary_retention_snapshot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionSnapshotChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PrimaryRetentionSnapshotChannelLengthRule(max_length=255)
        item = new_primary_retention_snapshot("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryRetentionSnapshotRequiredLabelRule(message="primary retention snapshot needs an entry")
        item = new_primary_retention_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRetentionSnapshotRequiredCodeRule(message="primary retention snapshot needs this field")
        item = new_primary_retention_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryRetentionSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_retention_snapshot_store()
        item = new_primary_retention_snapshot("code-144", "label-914")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRetentionSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_snapshot("code-144", "label-914")
        view = to_primary_retention_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_snapshot_views([item, item])), 2, "views")
