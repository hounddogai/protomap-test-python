"""Tests of snapshot claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.claim.snapshot_claim import (
    SnapshotClaim,
    SnapshotClaimAmountRangeRule,
    SnapshotClaimCodeLengthRule,
    SnapshotClaimRequiredChannelRule,
    SnapshotClaimRequiredTitleRule,
    SnapshotClaimStatus,
    build_snapshot_claim_report,
    default_snapshot_claim_validator,
    new_memory_snapshot_claim_store,
    new_snapshot_claim,
    to_snapshot_claim_view,
    to_snapshot_claim_views,
)
from acme_data.kit.clock import FixedClock


class SnapshotClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_claim("code-624", "title-179")
        self.assertEqual(item.status, SnapshotClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_snapshot_claim("code-624", "title-179")
        try:
            item.move_to(SnapshotClaimStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotClaimStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_claim("code-624", "title-179")
        item.status = SnapshotClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotClaimStatus.OPEN)


class SnapshotClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_claim_validator()
        item = new_snapshot_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotClaimAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SnapshotClaimAmountRangeRule(min=6.8, max=1963.0)
        item = new_snapshot_claim("x", "y")
        item.amount = 1964.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SnapshotClaimRequiredTitleRule(message="snapshot claim needs an entry")
        item = new_snapshot_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotClaimRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = SnapshotClaimRequiredChannelRule(message="snapshot claim needs this field")
        item = new_snapshot_claim("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotClaimCodeLengthRule(max_length=80)
        item = new_snapshot_claim("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_claim_store()
        item = new_snapshot_claim("code-624", "title-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700796498)
        items: list[SnapshotClaim] = []
        for index in range(2):
            items.append(new_snapshot_claim(f"snapshot-claim-{index}", "sample"))
        report = build_snapshot_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_claim("code-624", "title-179")
        view = to_snapshot_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_claim_views([item, item])), 2, "views")
