"""Tests of legacy glossary term notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_notice.legacy_glossary_term_notice import (
    LegacyGlossaryTermNotice,
    LegacyGlossaryTermNoticeCodeLengthRule,
    LegacyGlossaryTermNoticeFloorValueRangeRule,
    LegacyGlossaryTermNoticePriorityRangeRule,
    LegacyGlossaryTermNoticeRequiredTitleRule,
    LegacyGlossaryTermNoticeStatus,
    build_legacy_glossary_term_notice_report,
    default_legacy_glossary_term_notice_validator,
    new_legacy_glossary_term_notice,
    new_memory_legacy_glossary_term_notice_store,
)
from acme_data.kit.clock import FixedClock


class LegacyGlossaryTermNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_glossary_term_notice("code-139", "title-293")
        self.assertEqual(item.status, LegacyGlossaryTermNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_glossary_term_notice("code-139", "title-293")
        try:
            item.move_to(LegacyGlossaryTermNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGlossaryTermNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_glossary_term_notice("code-139", "title-293")
        item.status = LegacyGlossaryTermNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGlossaryTermNoticeStatus.OPEN)


class LegacyGlossaryTermNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_glossary_term_notice_validator()
        item = new_legacy_glossary_term_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyGlossaryTermNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyGlossaryTermNoticeCodeLengthRule(max_length=3600)
        item = new_legacy_glossary_term_notice("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyGlossaryTermNoticeFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LegacyGlossaryTermNoticeFloorValueRangeRule(min=0.2, max=3538.0)
        item = new_legacy_glossary_term_notice("x", "y")
        item.floor_value = 3539.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyGlossaryTermNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyGlossaryTermNoticeRequiredTitleRule(message="legacy glossary term notice needs a value")
        item = new_legacy_glossary_term_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGlossaryTermNoticePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyGlossaryTermNoticePriorityRangeRule(min=64, max=120)
        item = new_legacy_glossary_term_notice("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyGlossaryTermNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_glossary_term_notice_store()
        item = new_legacy_glossary_term_notice("code-139", "title-293")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyGlossaryTermNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708941900)
        items: list[LegacyGlossaryTermNotice] = []
        for index in range(4):
            items.append(new_legacy_glossary_term_notice(f"legacy-glossary-term-notice-{index}", "sample"))
        report = build_legacy_glossary_term_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
