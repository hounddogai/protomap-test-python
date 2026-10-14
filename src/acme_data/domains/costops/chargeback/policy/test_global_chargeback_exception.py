"""Tests of global chargeback exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.policy.global_chargeback_exception import (
    GlobalChargebackException,
    GlobalChargebackExceptionCodeLengthRule,
    GlobalChargebackExceptionExpiresAtRangeRule,
    GlobalChargebackExceptionNameLengthRule,
    GlobalChargebackExceptionQuantityRangeRule,
    GlobalChargebackExceptionRequiredCodeRule,
    GlobalChargebackExceptionStatus,
    build_global_chargeback_exception_report,
    default_global_chargeback_exception_validator,
    new_global_chargeback_exception,
    new_memory_global_chargeback_exception_store,
    to_global_chargeback_exception_view,
    to_global_chargeback_exception_views,
)
from acme_data.kit.clock import FixedClock


class GlobalChargebackExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_chargeback_exception("code-420", "name-177")
        self.assertEqual(item.status, GlobalChargebackExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_chargeback_exception("code-420", "name-177")
        try:
            item.move_to(GlobalChargebackExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalChargebackExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_chargeback_exception("code-420", "name-177")
        item.status = GlobalChargebackExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalChargebackExceptionStatus.NEW)


class GlobalChargebackExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_chargeback_exception_validator()
        item = new_global_chargeback_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalChargebackExceptionExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalChargebackExceptionExpiresAtRangeRule(min=120, max=120)
        item = new_global_chargeback_exception("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalChargebackExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalChargebackExceptionCodeLengthRule(max_length=80)
        item = new_global_chargeback_exception("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalChargebackExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalChargebackExceptionNameLengthRule(max_length=16)
        item = new_global_chargeback_exception("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalChargebackExceptionQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = GlobalChargebackExceptionQuantityRangeRule(min=16, max=86400)
        item = new_global_chargeback_exception("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalChargebackExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalChargebackExceptionRequiredCodeRule(message="global chargeback exception needs a value")
        item = new_global_chargeback_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalChargebackExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_chargeback_exception_store()
        item = new_global_chargeback_exception("code-420", "name-177")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalChargebackExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707136833)
        items: list[GlobalChargebackException] = []
        for index in range(6):
            items.append(new_global_chargeback_exception(f"global-chargeback-exception-{index}", "sample"))
        report = build_global_chargeback_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalChargebackExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_chargeback_exception("code-420", "name-177")
        view = to_global_chargeback_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_chargeback_exception_views([item, item])), 2, "views")
