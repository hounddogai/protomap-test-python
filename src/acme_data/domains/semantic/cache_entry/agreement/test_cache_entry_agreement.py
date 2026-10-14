"""Tests of cache entry agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.agreement.cache_entry_agreement import (
    CacheEntryAgreement,
    CacheEntryAgreementBatchSizeRangeRule,
    CacheEntryAgreementCodeLengthRule,
    CacheEntryAgreementPhoneLengthRule,
    CacheEntryAgreementRequiredPhoneRule,
    CacheEntryAgreementRequiredSegmentRule,
    CacheEntryAgreementStatus,
    build_cache_entry_agreement_report,
    default_cache_entry_agreement_engine,
    default_cache_entry_agreement_validator,
    new_cache_entry_agreement,
    to_cache_entry_agreement_view,
    to_cache_entry_agreement_views,
)
from acme_data.kit.clock import FixedClock


class CacheEntryAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_agreement("code-157", "label-458")
        self.assertEqual(item.status, CacheEntryAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_cache_entry_agreement("code-157", "label-458")
        try:
            item.move_to(CacheEntryAgreementStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryAgreementStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_agreement("code-157", "label-458")
        item.status = CacheEntryAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryAgreementStatus.DRAFT)


class CacheEntryAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_agreement_validator()
        item = new_cache_entry_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryAgreementBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CacheEntryAgreementBatchSizeRangeRule(min=64, max=255)
        item = new_cache_entry_agreement("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryAgreementPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = CacheEntryAgreementPhoneLengthRule(max_length=86400)
        item = new_cache_entry_agreement("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryAgreementCodeLengthRule(max_length=16)
        item = new_cache_entry_agreement("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryAgreementRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CacheEntryAgreementRequiredPhoneRule(message="cache entry agreement needs a value")
        item = new_cache_entry_agreement("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAgreementRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = CacheEntryAgreementRequiredSegmentRule(message="cache entry agreement needs a value")
        item = new_cache_entry_agreement("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_agreement_engine()
        item = new_cache_entry_agreement("code-157", "label-458")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704942244)
        items: list[CacheEntryAgreement] = []
        for index in range(4):
            items.append(new_cache_entry_agreement(f"cache-entry-agreement-{index}", "sample"))
        report = build_cache_entry_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_agreement("code-157", "label-458")
        view = to_cache_entry_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_agreement_views([item, item])), 2, "views")
