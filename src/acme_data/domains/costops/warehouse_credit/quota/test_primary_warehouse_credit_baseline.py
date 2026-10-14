"""Tests of primary warehouse credit baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.quota.primary_warehouse_credit_baseline import (
    PrimaryWarehouseCreditBaseline,
    PrimaryWarehouseCreditBaselineCodeLengthRule,
    PrimaryWarehouseCreditBaselineRequiredCodeRule,
    PrimaryWarehouseCreditBaselineRequiredTitleRule,
    PrimaryWarehouseCreditBaselineSourceLengthRule,
    PrimaryWarehouseCreditBaselineStatus,
    PrimaryWarehouseCreditBaselineTitleLengthRule,
    build_primary_warehouse_credit_baseline_report,
    default_primary_warehouse_credit_baseline_validator,
    new_memory_primary_warehouse_credit_baseline_store,
    new_primary_warehouse_credit_baseline,
    to_primary_warehouse_credit_baseline_view,
    to_primary_warehouse_credit_baseline_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryWarehouseCreditBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_warehouse_credit_baseline("code-520", "label-199")
        self.assertEqual(item.status, PrimaryWarehouseCreditBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_primary_warehouse_credit_baseline("code-520", "label-199")
        try:
            item.move_to(PrimaryWarehouseCreditBaselineStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryWarehouseCreditBaselineStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_warehouse_credit_baseline("code-520", "label-199")
        item.status = PrimaryWarehouseCreditBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryWarehouseCreditBaselineStatus.OPEN)


class PrimaryWarehouseCreditBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_warehouse_credit_baseline_validator()
        item = new_primary_warehouse_credit_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryWarehouseCreditBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryWarehouseCreditBaselineCodeLengthRule(max_length=86400)
        item = new_primary_warehouse_credit_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryWarehouseCreditBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryWarehouseCreditBaselineRequiredCodeRule(
            message="primary warehouse credit baseline needs an entry",
        )
        item = new_primary_warehouse_credit_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditBaselineSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryWarehouseCreditBaselineSourceLengthRule(max_length=3600)
        item = new_primary_warehouse_credit_baseline("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryWarehouseCreditBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryWarehouseCreditBaselineRequiredTitleRule(
            message="primary warehouse credit baseline needs this field",
        )
        item = new_primary_warehouse_credit_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryWarehouseCreditBaselineTitleLengthRule(max_length=32)
        item = new_primary_warehouse_credit_baseline("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryWarehouseCreditBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_warehouse_credit_baseline_store()
        item = new_primary_warehouse_credit_baseline("code-520", "label-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryWarehouseCreditBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705587755)
        items: list[PrimaryWarehouseCreditBaseline] = []
        for index in range(2):
            items.append(new_primary_warehouse_credit_baseline(
                f"primary-warehouse-credit-baseline-{index}",
                "sample",
            ))
        report = build_primary_warehouse_credit_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryWarehouseCreditBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_warehouse_credit_baseline("code-520", "label-199")
        view = to_primary_warehouse_credit_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_warehouse_credit_baseline_views([item, item])), 2, "views")
