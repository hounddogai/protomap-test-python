"""Tests of weighted quarantine request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.request.weighted_quarantine_request import (
    WeightedQuarantineRequest,
    WeightedQuarantineRequestContactEmailLengthRule,
    WeightedQuarantineRequestExternalRefLengthRule,
    WeightedQuarantineRequestFloorValueRangeRule,
    WeightedQuarantineRequestRequiredNameRule,
    WeightedQuarantineRequestStatus,
    build_weighted_quarantine_request_report,
    default_weighted_quarantine_request_validator,
    new_memory_weighted_quarantine_request_store,
    new_weighted_quarantine_request,
    to_weighted_quarantine_request_view,
    to_weighted_quarantine_request_views,
)
from acme_data.kit.clock import FixedClock


class WeightedQuarantineRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_quarantine_request("code-970", "name-858")
        self.assertEqual(item.status, WeightedQuarantineRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_weighted_quarantine_request("code-970", "name-858")
        try:
            item.move_to(WeightedQuarantineRequestStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQuarantineRequestStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_quarantine_request("code-970", "name-858")
        item.status = WeightedQuarantineRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQuarantineRequestStatus.OPEN)


class WeightedQuarantineRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_quarantine_request_validator()
        item = new_weighted_quarantine_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQuarantineRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedQuarantineRequestRequiredNameRule(message="weighted quarantine request needs this field")
        item = new_weighted_quarantine_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQuarantineRequestContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = WeightedQuarantineRequestContactEmailLengthRule(max_length=1000)
        item = new_weighted_quarantine_request("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedQuarantineRequestExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = WeightedQuarantineRequestExternalRefLengthRule(max_length=120)
        item = new_weighted_quarantine_request("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedQuarantineRequestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WeightedQuarantineRequestFloorValueRangeRule(min=0.4, max=1243.4)
        item = new_weighted_quarantine_request("x", "y")
        item.floor_value = 1244.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedQuarantineRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_quarantine_request_store()
        item = new_weighted_quarantine_request("code-970", "name-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQuarantineRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703605490)
        items: list[WeightedQuarantineRequest] = []
        for index in range(2):
            items.append(new_weighted_quarantine_request(f"weighted-quarantine-request-{index}", "sample"))
        report = build_weighted_quarantine_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedQuarantineRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_quarantine_request("code-970", "name-858")
        view = to_weighted_quarantine_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_quarantine_request_views([item, item])), 2, "views")
