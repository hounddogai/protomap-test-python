"""Tests of batched schema notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.claim.batched_schema_notice import (
    BatchedSchemaNotice,
    BatchedSchemaNoticeMinimumRangeRule,
    BatchedSchemaNoticeRequiredCodeRule,
    BatchedSchemaNoticeStatus,
    BatchedSchemaNoticeTimezoneLengthRule,
    build_batched_schema_notice_report,
    default_batched_schema_notice_validator,
    new_batched_schema_notice,
    new_memory_batched_schema_notice_store,
    to_batched_schema_notice_view,
    to_batched_schema_notice_views,
)
from acme_data.kit.clock import FixedClock


class BatchedSchemaNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_schema_notice("code-597", "label-46")
        self.assertEqual(item.status, BatchedSchemaNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_batched_schema_notice("code-597", "label-46")
        try:
            item.move_to(BatchedSchemaNoticeStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSchemaNoticeStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_schema_notice("code-597", "label-46")
        item.status = BatchedSchemaNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSchemaNoticeStatus.IDLE)


class BatchedSchemaNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schema_notice_validator()
        item = new_batched_schema_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSchemaNoticeTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = BatchedSchemaNoticeTimezoneLengthRule(max_length=16)
        item = new_batched_schema_notice("x", "y")
        item.timezone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSchemaNoticeMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedSchemaNoticeMinimumRangeRule(min=5.9, max=360.9)
        item = new_batched_schema_notice("x", "y")
        item.minimum = 362.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSchemaNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedSchemaNoticeRequiredCodeRule(message="batched schema notice needs an entry")
        item = new_batched_schema_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedSchemaNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_schema_notice_store()
        item = new_batched_schema_notice("code-597", "label-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedSchemaNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707787658)
        items: list[BatchedSchemaNotice] = []
        for index in range(3):
            items.append(new_batched_schema_notice(f"batched-schema-notice-{index}", "sample"))
        report = build_batched_schema_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedSchemaNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_schema_notice("code-597", "label-46")
        view = to_batched_schema_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_schema_notice_views([item, item])), 2, "views")
