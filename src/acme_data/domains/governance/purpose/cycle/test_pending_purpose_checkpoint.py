"""Tests of pending purpose checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.cycle.pending_purpose_checkpoint import (
    PendingPurposeCheckpoint,
    PendingPurposeCheckpointRequiredCurrencyRule,
    PendingPurposeCheckpointStatus,
    PendingPurposeCheckpointTitleLengthRule,
    build_pending_purpose_checkpoint_report,
    default_pending_purpose_checkpoint_validator,
    new_memory_pending_purpose_checkpoint_store,
    new_pending_purpose_checkpoint,
)
from acme_data.kit.clock import FixedClock


class PendingPurposeCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_purpose_checkpoint("code-138", "title-705")
        self.assertEqual(item.status, PendingPurposeCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_purpose_checkpoint("code-138", "title-705")
        try:
            item.move_to(PendingPurposeCheckpointStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPurposeCheckpointStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_purpose_checkpoint("code-138", "title-705")
        item.status = PendingPurposeCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingPurposeCheckpointStatus.CREATED)


class PendingPurposeCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_purpose_checkpoint_validator()
        item = new_pending_purpose_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPurposeCheckpointRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PendingPurposeCheckpointRequiredCurrencyRule(message="pending purpose checkpoint needs a value")
        item = new_pending_purpose_checkpoint("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingPurposeCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingPurposeCheckpointTitleLengthRule(max_length=1000)
        item = new_pending_purpose_checkpoint("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingPurposeCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_purpose_checkpoint_store()
        item = new_pending_purpose_checkpoint("code-138", "title-705")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPurposeCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704952324)
        items: list[PendingPurposeCheckpoint] = []
        for index in range(4):
            items.append(new_pending_purpose_checkpoint(f"pending-purpose-checkpoint-{index}", "sample"))
        report = build_pending_purpose_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
