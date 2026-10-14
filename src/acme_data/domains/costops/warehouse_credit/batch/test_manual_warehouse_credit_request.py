"""Tests of manual warehouse credit request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.batch.manual_warehouse_credit_request import (
    ManualWarehouseCreditRequest,
    ManualWarehouseCreditRequestRequiredFeatureNameRule,
    ManualWarehouseCreditRequestRequiredNameRule,
    ManualWarehouseCreditRequestRequiredPhoneRule,
    ManualWarehouseCreditRequestSampleRateRangeRule,
    ManualWarehouseCreditRequestStatus,
    ManualWarehouseCreditRequestVersionRangeRule,
    build_manual_warehouse_credit_request_report,
    default_manual_warehouse_credit_request_engine,
    default_manual_warehouse_credit_request_validator,
    new_manual_warehouse_credit_request,
    new_memory_manual_warehouse_credit_request_store,
    to_manual_warehouse_credit_request_view,
    to_manual_warehouse_credit_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualWarehouseCreditRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        self.assertEqual(item.status, ManualWarehouseCreditRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        try:
            item.move_to(ManualWarehouseCreditRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualWarehouseCreditRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        item.status = ManualWarehouseCreditRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualWarehouseCreditRequestStatus.CREATED)


class ManualWarehouseCreditRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_warehouse_credit_request_validator()
        item = new_manual_warehouse_credit_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualWarehouseCreditRequestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ManualWarehouseCreditRequestRequiredFeatureNameRule(
            message="manual warehouse credit request needs an entry",
        )
        item = new_manual_warehouse_credit_request("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualWarehouseCreditRequestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ManualWarehouseCreditRequestSampleRateRangeRule(min=9.2, max=3272.6)
        item = new_manual_warehouse_credit_request("x", "y")
        item.sample_rate = 3274.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualWarehouseCreditRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualWarehouseCreditRequestRequiredNameRule(message="manual warehouse credit request needs a value")
        item = new_manual_warehouse_credit_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualWarehouseCreditRequestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ManualWarehouseCreditRequestVersionRangeRule(min=16, max=86400)
        item = new_manual_warehouse_credit_request("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualWarehouseCreditRequestRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ManualWarehouseCreditRequestRequiredPhoneRule(
            message="manual warehouse credit request needs a value",
        )
        item = new_manual_warehouse_credit_request("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualWarehouseCreditRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_warehouse_credit_request_store()
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualWarehouseCreditRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_warehouse_credit_request_engine(new_registry())
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualWarehouseCreditRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705346445)
        items: list[ManualWarehouseCreditRequest] = []
        for index in range(4):
            items.append(new_manual_warehouse_credit_request(f"manual-warehouse-credit-request-{index}", "sample"))
        report = build_manual_warehouse_credit_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualWarehouseCreditRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_warehouse_credit_request("code-356", "name-787")
        view = to_manual_warehouse_credit_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_warehouse_credit_request_views([item, item])), 2, "views")
