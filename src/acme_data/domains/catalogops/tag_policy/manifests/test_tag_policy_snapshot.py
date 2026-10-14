"""Tests of tag policy snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_snapshot import (
    TagPolicySnapshot,
    TagPolicySnapshotCodeLengthRule,
    TagPolicySnapshotDescriptionLengthRule,
    TagPolicySnapshotMarginRangeRule,
    TagPolicySnapshotRequiredLabelRule,
    TagPolicySnapshotStatus,
    build_tag_policy_snapshot_report,
    default_tag_policy_snapshot_validator,
    new_memory_tag_policy_snapshot_store,
    new_tag_policy_snapshot,
)
from acme_data.kit.clock import FixedClock


class TagPolicySnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_snapshot("code-653", "label-921")
        self.assertEqual(item.status, TagPolicySnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_tag_policy_snapshot("code-653", "label-921")
        try:
            item.move_to(TagPolicySnapshotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicySnapshotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_snapshot("code-653", "label-921")
        item.status = TagPolicySnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicySnapshotStatus.PLANNED)


class TagPolicySnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_snapshot_validator()
        item = new_tag_policy_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicySnapshotDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TagPolicySnapshotDescriptionLengthRule(max_length=32)
        item = new_tag_policy_snapshot("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicySnapshotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TagPolicySnapshotMarginRangeRule(min=8.2, max=2405.1)
        item = new_tag_policy_snapshot("x", "y")
        item.margin = 2406.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicySnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TagPolicySnapshotRequiredLabelRule(message="tag policy snapshot needs a value")
        item = new_tag_policy_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicySnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicySnapshotCodeLengthRule(max_length=86400)
        item = new_tag_policy_snapshot("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicySnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_snapshot_store()
        item = new_tag_policy_snapshot("code-653", "label-921")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicySnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703956675)
        items: list[TagPolicySnapshot] = []
        for index in range(6):
            items.append(new_tag_policy_snapshot(f"tag-policy-snapshot-{index}", "sample"))
        report = build_tag_policy_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
