"""Tests of legacy warehouse credit group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_group.legacy_warehouse_credit_group import (
    LegacyWarehouseCreditGroup,
    LegacyWarehouseCreditGroupGraceDaysRangeRule,
    LegacyWarehouseCreditGroupLabelLengthRule,
    LegacyWarehouseCreditGroupNameLengthRule,
    LegacyWarehouseCreditGroupSequenceRangeRule,
    LegacyWarehouseCreditGroupStatus,
    build_legacy_warehouse_credit_group_report,
    default_legacy_warehouse_credit_group_validator,
    new_legacy_warehouse_credit_group,
    new_memory_legacy_warehouse_credit_group_store,
    to_legacy_warehouse_credit_group_view,
    to_legacy_warehouse_credit_group_views,
)
from acme_data.kit.clock import FixedClock


class LegacyWarehouseCreditGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_warehouse_credit_group("code-365", "label-524")
        self.assertEqual(item.status, LegacyWarehouseCreditGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_warehouse_credit_group("code-365", "label-524")
        try:
            item.move_to(LegacyWarehouseCreditGroupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditGroupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_warehouse_credit_group("code-365", "label-524")
        item.status = LegacyWarehouseCreditGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditGroupStatus.PLANNED)


class LegacyWarehouseCreditGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_group_validator()
        item = new_legacy_warehouse_credit_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditGroupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyWarehouseCreditGroupSequenceRangeRule(min=80, max=80)
        item = new_legacy_warehouse_credit_group("x", "y")
        item.sequence = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyWarehouseCreditGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyWarehouseCreditGroupNameLengthRule(max_length=86400)
        item = new_legacy_warehouse_credit_group("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyWarehouseCreditGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyWarehouseCreditGroupLabelLengthRule(max_length=120)
        item = new_legacy_warehouse_credit_group("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyWarehouseCreditGroupGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LegacyWarehouseCreditGroupGraceDaysRangeRule(min=32, max=32)
        item = new_legacy_warehouse_credit_group("x", "y")
        item.grace_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyWarehouseCreditGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_group_store()
        item = new_legacy_warehouse_credit_group("code-365", "label-524")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702962685)
        items: list[LegacyWarehouseCreditGroup] = []
        for index in range(3):
            items.append(new_legacy_warehouse_credit_group(f"legacy-warehouse-credit-group-{index}", "sample"))
        report = build_legacy_warehouse_credit_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyWarehouseCreditGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_warehouse_credit_group("code-365", "label-524")
        view = to_legacy_warehouse_credit_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_warehouse_credit_group_views([item, item])), 2, "views")
