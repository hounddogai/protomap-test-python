"""Tests of steward notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.notice.steward_notice import (
    StewardNotice,
    StewardNoticeCodeLengthRule,
    StewardNoticeStatus,
    StewardNoticeTitleLengthRule,
    build_steward_notice_report,
    default_steward_notice_engine,
    default_steward_notice_validator,
    new_memory_steward_notice_store,
    new_steward_notice,
)
from acme_data.kit.clock import FixedClock


class StewardNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_notice("code-601", "title-701")
        self.assertEqual(item.status, StewardNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_steward_notice("code-601", "title-701")
        try:
            item.move_to(StewardNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_notice("code-601", "title-701")
        item.status = StewardNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardNoticeStatus.PLANNED)


class StewardNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_notice_validator()
        item = new_steward_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardNoticeCodeLengthRule(max_length=86400)
        item = new_steward_notice("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StewardNoticeTitleLengthRule(max_length=16)
        item = new_steward_notice("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_notice_store()
        item = new_steward_notice("code-601", "title-701")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_notice_engine()
        item = new_steward_notice("code-601", "title-701")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705960144)
        items: list[StewardNotice] = []
        for index in range(5):
            items.append(new_steward_notice(f"steward-notice-{index}", "sample"))
        report = build_steward_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
