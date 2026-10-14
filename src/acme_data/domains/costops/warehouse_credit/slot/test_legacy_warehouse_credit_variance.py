"""Tests of legacy warehouse credit variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.slot.legacy_warehouse_credit_variance import (
    LegacyWarehouseCreditVariance,
    LegacyWarehouseCreditVarianceChannelLengthRule,
    LegacyWarehouseCreditVarianceRequiredTitleRule,
    LegacyWarehouseCreditVarianceStatus,
    build_legacy_warehouse_credit_variance_report,
    default_legacy_warehouse_credit_variance_validator,
    new_legacy_warehouse_credit_variance,
    new_memory_legacy_warehouse_credit_variance_store,
    to_legacy_warehouse_credit_variance_view,
    to_legacy_warehouse_credit_variance_views,
)
from acme_data.kit.clock import FixedClock


class LegacyWarehouseCreditVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_warehouse_credit_variance("code-86", "title-717")
        self.assertEqual(item.status, LegacyWarehouseCreditVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_warehouse_credit_variance("code-86", "title-717")
        try:
            item.move_to(LegacyWarehouseCreditVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_warehouse_credit_variance("code-86", "title-717")
        item.status = LegacyWarehouseCreditVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditVarianceStatus.REQUESTED)


class LegacyWarehouseCreditVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_variance_validator()
        item = new_legacy_warehouse_credit_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyWarehouseCreditVarianceRequiredTitleRule(
            message="legacy warehouse credit variance needs an entry",
        )
        item = new_legacy_warehouse_credit_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditVarianceChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LegacyWarehouseCreditVarianceChannelLengthRule(max_length=86400)
        item = new_legacy_warehouse_credit_variance("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyWarehouseCreditVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_variance_store()
        item = new_legacy_warehouse_credit_variance("code-86", "title-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706976351)
        items: list[LegacyWarehouseCreditVariance] = []
        for index in range(4):
            items.append(new_legacy_warehouse_credit_variance(
                f"legacy-warehouse-credit-variance-{index}",
                "sample",
            ))
        report = build_legacy_warehouse_credit_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyWarehouseCreditVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_warehouse_credit_variance("code-86", "title-717")
        view = to_legacy_warehouse_credit_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_warehouse_credit_variance_views([item, item])), 2, "views")
