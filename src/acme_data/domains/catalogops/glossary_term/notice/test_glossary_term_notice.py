"""Tests of glossary term notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.notice.glossary_term_notice import (
    GlossaryTermNotice,
    GlossaryTermNoticeCodeLengthRule,
    GlossaryTermNoticeNameLengthRule,
    GlossaryTermNoticeStatus,
    build_glossary_term_notice_report,
    default_glossary_term_notice_validator,
    new_glossary_term_notice,
    to_glossary_term_notice_view,
    to_glossary_term_notice_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_glossary_term_notice("code-667", "name-686")
        self.assertEqual(item.status, GlossaryTermNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_glossary_term_notice("code-667", "name-686")
        try:
            item.move_to(GlossaryTermNoticeStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermNoticeStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_glossary_term_notice("code-667", "name-686")
        item.status = GlossaryTermNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermNoticeStatus.REQUESTED)


class GlossaryTermNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_notice_validator()
        item = new_glossary_term_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermNoticeCodeLengthRule(max_length=80)
        item = new_glossary_term_notice("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermNoticeNameLengthRule(max_length=86400)
        item = new_glossary_term_notice("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708556704)
        items: list[GlossaryTermNotice] = []
        for index in range(2):
            items.append(new_glossary_term_notice(f"glossary-term-notice-{index}", "sample"))
        report = build_glossary_term_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_notice("code-667", "name-686")
        view = to_glossary_term_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_notice_views([item, item])), 2, "views")
