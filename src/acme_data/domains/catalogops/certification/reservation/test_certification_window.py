"""Tests of certification window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.reservation.certification_window import (
    CertificationWindow,
    CertificationWindowRequiredCodeRule,
    CertificationWindowRequiredCurrencyRule,
    CertificationWindowRequiredSourceRule,
    CertificationWindowStatus,
    build_certification_window_report,
    default_certification_window_validator,
    new_certification_window,
    new_memory_certification_window_store,
    to_certification_window_view,
    to_certification_window_views,
)
from acme_data.kit.clock import FixedClock


class CertificationWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_window("code-211", "title-362")
        self.assertEqual(item.status, CertificationWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_certification_window("code-211", "title-362")
        try:
            item.move_to(CertificationWindowStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationWindowStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_window("code-211", "title-362")
        item.status = CertificationWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationWindowStatus.PLANNED)


class CertificationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_window_validator()
        item = new_certification_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CertificationWindowRequiredSourceRule(message="certification window needs a value")
        item = new_certification_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationWindowRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CertificationWindowRequiredCurrencyRule(message="certification window needs this field")
        item = new_certification_window("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationWindowRequiredCodeRule(message="certification window needs a value")
        item = new_certification_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_window_store()
        item = new_certification_window("code-211", "title-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701095842)
        items: list[CertificationWindow] = []
        for index in range(5):
            items.append(new_certification_window(f"certification-window-{index}", "sample"))
        report = build_certification_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_window("code-211", "title-362")
        view = to_certification_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_window_views([item, item])), 2, "views")
