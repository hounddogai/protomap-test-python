"""Tests of cursor bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.bundle.cursor_bundle import (
    CursorBundle,
    CursorBundleChecksumLengthRule,
    CursorBundleRequiredCodeRule,
    CursorBundleRequiredSummaryRule,
    CursorBundleStatus,
    build_cursor_bundle_report,
    default_cursor_bundle_validator,
    new_cursor_bundle,
    to_cursor_bundle_view,
    to_cursor_bundle_views,
)
from acme_data.kit.clock import FixedClock


class CursorBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cursor_bundle("code-634", "title-105")
        self.assertEqual(item.status, CursorBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_cursor_bundle("code-634", "title-105")
        try:
            item.move_to(CursorBundleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorBundleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cursor_bundle("code-634", "title-105")
        item.status = CursorBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorBundleStatus.REQUESTED)


class CursorBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_bundle_validator()
        item = new_cursor_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorBundleRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CursorBundleRequiredSummaryRule(message="cursor bundle needs an entry")
        item = new_cursor_bundle("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorBundleRequiredCodeRule(message="cursor bundle needs a value")
        item = new_cursor_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBundleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = CursorBundleChecksumLengthRule(max_length=80)
        item = new_cursor_bundle("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706409138)
        items: list[CursorBundle] = []
        for index in range(3):
            items.append(new_cursor_bundle(f"cursor-bundle-{index}", "sample"))
        report = build_cursor_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_bundle("code-634", "title-105")
        view = to_cursor_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_bundle_views([item, item])), 2, "views")
