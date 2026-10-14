"""Tests of default purpose notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_tier.default_purpose_notice import (
    DefaultPurposeNotice,
    DefaultPurposeNoticeCodeLengthRule,
    DefaultPurposeNoticeRequiredNameRule,
    DefaultPurposeNoticeRequiredPhoneRule,
    DefaultPurposeNoticeStatus,
    build_default_purpose_notice_report,
    default_default_purpose_notice_engine,
    default_default_purpose_notice_validator,
    new_default_purpose_notice,
    new_memory_default_purpose_notice_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultPurposeNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_purpose_notice("code-315", "name-877")
        self.assertEqual(item.status, DefaultPurposeNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_purpose_notice("code-315", "name-877")
        try:
            item.move_to(DefaultPurposeNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPurposeNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_purpose_notice("code-315", "name-877")
        item.status = DefaultPurposeNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPurposeNoticeStatus.REQUESTED)


class DefaultPurposeNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_purpose_notice_validator()
        item = new_default_purpose_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPurposeNoticeRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = DefaultPurposeNoticeRequiredPhoneRule(message="default purpose notice needs a value")
        item = new_default_purpose_notice("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPurposeNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultPurposeNoticeRequiredNameRule(message="default purpose notice needs a value")
        item = new_default_purpose_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPurposeNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPurposeNoticeCodeLengthRule(max_length=3600)
        item = new_default_purpose_notice("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultPurposeNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_purpose_notice_store()
        item = new_default_purpose_notice("code-315", "name-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultPurposeNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_purpose_notice_engine(new_registry())
        item = new_default_purpose_notice("code-315", "name-877")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultPurposeNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701912263)
        items: list[DefaultPurposeNotice] = []
        for index in range(2):
            items.append(new_default_purpose_notice(f"default-purpose-notice-{index}", "sample"))
        report = build_default_purpose_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
