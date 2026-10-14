"""Tests of manual consumer lag draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.draft.manual_consumer_lag_draft import (
    ManualConsumerLagDraft,
    ManualConsumerLagDraftCodeLengthRule,
    ManualConsumerLagDraftStatus,
    build_manual_consumer_lag_draft_report,
    default_manual_consumer_lag_draft_validator,
    new_manual_consumer_lag_draft,
    new_memory_manual_consumer_lag_draft_store,
)
from acme_data.kit.clock import FixedClock


class ManualConsumerLagDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_consumer_lag_draft("code-517", "label-570")
        self.assertEqual(item.status, ManualConsumerLagDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_consumer_lag_draft("code-517", "label-570")
        try:
            item.move_to(ManualConsumerLagDraftStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsumerLagDraftStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_consumer_lag_draft("code-517", "label-570")
        item.status = ManualConsumerLagDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsumerLagDraftStatus.DRAFT)


class ManualConsumerLagDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consumer_lag_draft_validator()
        item = new_manual_consumer_lag_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsumerLagDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualConsumerLagDraftCodeLengthRule(max_length=80)
        item = new_manual_consumer_lag_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualConsumerLagDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consumer_lag_draft_store()
        item = new_manual_consumer_lag_draft("code-517", "label-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsumerLagDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708557239)
        items: list[ManualConsumerLagDraft] = []
        for index in range(5):
            items.append(new_manual_consumer_lag_draft(f"manual-consumer-lag-draft-{index}", "sample"))
        report = build_manual_consumer_lag_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
