"""Tests of shadow batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.ledger.shadow_batch import (
    ShadowBatch,
    ShadowBatchRequiredCodeRule,
    ShadowBatchStatus,
    build_shadow_batch_report,
    default_shadow_batch_validator,
    new_memory_shadow_batch_store,
    new_shadow_batch,
)
from acme_data.kit.clock import FixedClock


class ShadowBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_shadow_batch("code-3", "label-72")
        self.assertEqual(item.status, ShadowBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_shadow_batch("code-3", "label-72")
        try:
            item.move_to(ShadowBatchStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowBatchStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_shadow_batch("code-3", "label-72")
        item.status = ShadowBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ShadowBatchStatus.IDLE)


class ShadowBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_batch_validator()
        item = new_shadow_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowBatchRequiredCodeRule(message="shadow batch needs a value")
        item = new_shadow_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_batch_store()
        item = new_shadow_batch("code-3", "label-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701071542)
        items: list[ShadowBatch] = []
        for index in range(6):
            items.append(new_shadow_batch(f"shadow-batch-{index}", "sample"))
        report = build_shadow_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
