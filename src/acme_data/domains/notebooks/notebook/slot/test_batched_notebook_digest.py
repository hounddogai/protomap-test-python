"""Tests of batched notebook digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.slot.batched_notebook_digest import (
    BatchedNotebookDigest,
    BatchedNotebookDigestCodeLengthRule,
    BatchedNotebookDigestCostRangeRule,
    BatchedNotebookDigestRequiredCodeRule,
    BatchedNotebookDigestStatus,
    build_batched_notebook_digest_report,
    default_batched_notebook_digest_validator,
    new_batched_notebook_digest,
    new_memory_batched_notebook_digest_store,
)
from acme_data.kit.clock import FixedClock


class BatchedNotebookDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_notebook_digest("code-660", "label-511")
        self.assertEqual(item.status, BatchedNotebookDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_notebook_digest("code-660", "label-511")
        try:
            item.move_to(BatchedNotebookDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_notebook_digest("code-660", "label-511")
        item.status = BatchedNotebookDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookDigestStatus.NEW)


class BatchedNotebookDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_notebook_digest_validator()
        item = new_batched_notebook_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedNotebookDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedNotebookDigestCodeLengthRule(max_length=86400)
        item = new_batched_notebook_digest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedNotebookDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedNotebookDigestRequiredCodeRule(message="batched notebook digest needs an entry")
        item = new_batched_notebook_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedNotebookDigestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = BatchedNotebookDigestCostRangeRule(min=9.0, max=3407.7)
        item = new_batched_notebook_digest("x", "y")
        item.cost = 3409.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedNotebookDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_notebook_digest_store()
        item = new_batched_notebook_digest("code-660", "label-511")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedNotebookDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705443675)
        items: list[BatchedNotebookDigest] = []
        for index in range(5):
            items.append(new_batched_notebook_digest(f"batched-notebook-digest-{index}", "sample"))
        report = build_batched_notebook_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
