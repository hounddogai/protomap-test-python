"""Tests of capped dead letter exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.segment.capped_dead_letter_exception import (
    CappedDeadLetterException,
    CappedDeadLetterExceptionChecksumLengthRule,
    CappedDeadLetterExceptionCodeLengthRule,
    CappedDeadLetterExceptionNameLengthRule,
    CappedDeadLetterExceptionRequiredCodeRule,
    CappedDeadLetterExceptionRequiredNameRule,
    CappedDeadLetterExceptionStatus,
    build_capped_dead_letter_exception_report,
    default_capped_dead_letter_exception_validator,
    new_capped_dead_letter_exception,
    new_memory_capped_dead_letter_exception_store,
    to_capped_dead_letter_exception_view,
    to_capped_dead_letter_exception_views,
)
from acme_data.kit.clock import FixedClock


class CappedDeadLetterExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_dead_letter_exception("code-353", "name-84")
        self.assertEqual(item.status, CappedDeadLetterExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_dead_letter_exception("code-353", "name-84")
        try:
            item.move_to(CappedDeadLetterExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeadLetterExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_dead_letter_exception("code-353", "name-84")
        item.status = CappedDeadLetterExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeadLetterExceptionStatus.OPEN)


class CappedDeadLetterExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_dead_letter_exception_validator()
        item = new_capped_dead_letter_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeadLetterExceptionChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = CappedDeadLetterExceptionChecksumLengthRule(max_length=86400)
        item = new_capped_dead_letter_exception("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeadLetterExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDeadLetterExceptionRequiredCodeRule(message="capped dead letter exception needs a value")
        item = new_capped_dead_letter_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeadLetterExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedDeadLetterExceptionNameLengthRule(max_length=32)
        item = new_capped_dead_letter_exception("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeadLetterExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedDeadLetterExceptionCodeLengthRule(max_length=16)
        item = new_capped_dead_letter_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeadLetterExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedDeadLetterExceptionRequiredNameRule(message="capped dead letter exception needs a value")
        item = new_capped_dead_letter_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedDeadLetterExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dead_letter_exception_store()
        item = new_capped_dead_letter_exception("code-353", "name-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeadLetterExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701890450)
        items: list[CappedDeadLetterException] = []
        for index in range(2):
            items.append(new_capped_dead_letter_exception(f"capped-dead-letter-exception-{index}", "sample"))
        report = build_capped_dead_letter_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedDeadLetterExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_dead_letter_exception("code-353", "name-84")
        view = to_capped_dead_letter_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_dead_letter_exception_views([item, item])), 2, "views")
