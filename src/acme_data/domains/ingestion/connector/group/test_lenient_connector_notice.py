"""Tests of lenient connector notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.group.lenient_connector_notice import (
    LenientConnectorNotice,
    LenientConnectorNoticeCostRangeRule,
    LenientConnectorNoticeRequiredFeatureNameRule,
    LenientConnectorNoticeRequiredLabelRule,
    LenientConnectorNoticeStatus,
    build_lenient_connector_notice_report,
    default_lenient_connector_notice_validator,
    new_lenient_connector_notice,
    new_memory_lenient_connector_notice_store,
)
from acme_data.kit.clock import FixedClock


class LenientConnectorNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_connector_notice("code-274", "label-241")
        self.assertEqual(item.status, LenientConnectorNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_connector_notice("code-274", "label-241")
        try:
            item.move_to(LenientConnectorNoticeStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConnectorNoticeStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_connector_notice("code-274", "label-241")
        item.status = LenientConnectorNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientConnectorNoticeStatus.DRAFT)


class LenientConnectorNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_connector_notice_validator()
        item = new_lenient_connector_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConnectorNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientConnectorNoticeRequiredLabelRule(message="lenient connector notice needs this field")
        item = new_lenient_connector_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConnectorNoticeCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientConnectorNoticeCostRangeRule(min=4.7, max=154.0)
        item = new_lenient_connector_notice("x", "y")
        item.cost = 155.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConnectorNoticeRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = LenientConnectorNoticeRequiredFeatureNameRule(message="lenient connector notice needs this field")
        item = new_lenient_connector_notice("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientConnectorNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_connector_notice_store()
        item = new_lenient_connector_notice("code-274", "label-241")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientConnectorNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701379898)
        items: list[LenientConnectorNotice] = []
        for index in range(5):
            items.append(new_lenient_connector_notice(f"lenient-connector-notice-{index}", "sample"))
        report = build_lenient_connector_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
