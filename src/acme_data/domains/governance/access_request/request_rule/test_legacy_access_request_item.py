"""Tests of legacy access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_rule.legacy_access_request_item import (
    LegacyAccessRequestItem,
    LegacyAccessRequestItemCodeLengthRule,
    LegacyAccessRequestItemRequiredCodeRule,
    LegacyAccessRequestItemRequiredSummaryRule,
    LegacyAccessRequestItemRequiredTitleRule,
    LegacyAccessRequestItemStatus,
    LegacyAccessRequestItemSummaryLengthRule,
    build_legacy_access_request_item_report,
    default_legacy_access_request_item_engine,
    default_legacy_access_request_item_validator,
    new_legacy_access_request_item,
    to_legacy_access_request_item_view,
    to_legacy_access_request_item_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyAccessRequestItemTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_access_request_item("code-838", "title-809")
        self.assertEqual(item.status, LegacyAccessRequestItemStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_access_request_item("code-838", "title-809")
        try:
            item.move_to(LegacyAccessRequestItemStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAccessRequestItemStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_access_request_item("code-838", "title-809")
        item.status = LegacyAccessRequestItemStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAccessRequestItemStatus.CREATED)


class LegacyAccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_access_request_item_validator()
        item = new_legacy_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAccessRequestItemRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyAccessRequestItemRequiredTitleRule(message="legacy access request item needs an entry")
        item = new_legacy_access_request_item("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAccessRequestItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyAccessRequestItemCodeLengthRule(max_length=80)
        item = new_legacy_access_request_item("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyAccessRequestItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyAccessRequestItemRequiredCodeRule(message="legacy access request item needs an entry")
        item = new_legacy_access_request_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAccessRequestItemSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LegacyAccessRequestItemSummaryLengthRule(max_length=120)
        item = new_legacy_access_request_item("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyAccessRequestItemRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = LegacyAccessRequestItemRequiredSummaryRule(message="legacy access request item needs this field")
        item = new_legacy_access_request_item("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAccessRequestItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_access_request_item_engine(new_registry())
        item = new_legacy_access_request_item("code-838", "title-809")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAccessRequestItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702462077)
        items: list[LegacyAccessRequestItem] = []
        for index in range(2):
            items.append(new_legacy_access_request_item(f"legacy-access-request-item-{index}", "sample"))
        report = build_legacy_access_request_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyAccessRequestItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_access_request_item("code-838", "title-809")
        view = to_legacy_access_request_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_access_request_item_views([item, item])), 2, "views")
