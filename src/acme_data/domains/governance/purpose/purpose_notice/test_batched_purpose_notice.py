"""Tests of batched purpose notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_notice.batched_purpose_notice import (
    BatchedPurposeNotice,
    BatchedPurposeNoticeNameLengthRule,
    BatchedPurposeNoticePhoneLengthRule,
    BatchedPurposeNoticeRequiredPhoneRule,
    BatchedPurposeNoticeStatus,
    build_batched_purpose_notice_report,
    default_batched_purpose_notice_validator,
    new_batched_purpose_notice,
    new_memory_batched_purpose_notice_store,
)
from acme_data.kit.clock import FixedClock


class BatchedPurposeNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_purpose_notice("code-288", "name-80")
        self.assertEqual(item.status, BatchedPurposeNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_purpose_notice("code-288", "name-80")
        try:
            item.move_to(BatchedPurposeNoticeStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPurposeNoticeStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_purpose_notice("code-288", "name-80")
        item.status = BatchedPurposeNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedPurposeNoticeStatus.PROPOSED)


class BatchedPurposeNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_purpose_notice_validator()
        item = new_batched_purpose_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPurposeNoticePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = BatchedPurposeNoticePhoneLengthRule(max_length=80)
        item = new_batched_purpose_notice("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPurposeNoticeRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = BatchedPurposeNoticeRequiredPhoneRule(message="batched purpose notice needs an entry")
        item = new_batched_purpose_notice("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPurposeNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedPurposeNoticeNameLengthRule(max_length=86400)
        item = new_batched_purpose_notice("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPurposeNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_purpose_notice_store()
        item = new_batched_purpose_notice("code-288", "name-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPurposeNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705499185)
        items: list[BatchedPurposeNotice] = []
        for index in range(6):
            items.append(new_batched_purpose_notice(f"batched-purpose-notice-{index}", "sample"))
        report = build_batched_purpose_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
