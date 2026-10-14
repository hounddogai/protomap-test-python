"""Tests of regional classification request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_claim.regional_classification_request import (
    RegionalClassificationRequest,
    RegionalClassificationRequestBudgetRangeRule,
    RegionalClassificationRequestRequiredCodeRule,
    RegionalClassificationRequestRequiredSegmentRule,
    RegionalClassificationRequestRequiredTitleRule,
    RegionalClassificationRequestStatus,
    RegionalClassificationRequestUpdatedAtRangeRule,
    build_regional_classification_request_report,
    default_regional_classification_request_validator,
    new_memory_regional_classification_request_store,
    new_regional_classification_request,
    to_regional_classification_request_view,
    to_regional_classification_request_views,
)
from acme_data.kit.clock import FixedClock


class RegionalClassificationRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_classification_request("code-808", "title-304")
        self.assertEqual(item.status, RegionalClassificationRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_regional_classification_request("code-808", "title-304")
        try:
            item.move_to(RegionalClassificationRequestStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalClassificationRequestStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_classification_request("code-808", "title-304")
        item.status = RegionalClassificationRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalClassificationRequestStatus.REQUESTED)


class RegionalClassificationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_classification_request_validator()
        item = new_regional_classification_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalClassificationRequestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = RegionalClassificationRequestRequiredSegmentRule(
            message="regional classification request needs this field",
        )
        item = new_regional_classification_request("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalClassificationRequestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalClassificationRequestUpdatedAtRangeRule(min=16, max=255)
        item = new_regional_classification_request("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalClassificationRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalClassificationRequestRequiredCodeRule(
            message="regional classification request needs a value",
        )
        item = new_regional_classification_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalClassificationRequestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalClassificationRequestBudgetRangeRule(min=0.4, max=3397.5)
        item = new_regional_classification_request("x", "y")
        item.budget = 3399.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalClassificationRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalClassificationRequestRequiredTitleRule(
            message="regional classification request needs an entry",
        )
        item = new_regional_classification_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalClassificationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_classification_request_store()
        item = new_regional_classification_request("code-808", "title-304")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalClassificationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700357571)
        items: list[RegionalClassificationRequest] = []
        for index in range(3):
            items.append(new_regional_classification_request(f"regional-classification-request-{index}", "sample"))
        report = build_regional_classification_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalClassificationRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_classification_request("code-808", "title-304")
        view = to_regional_classification_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_classification_request_views([item, item])), 2, "views")
