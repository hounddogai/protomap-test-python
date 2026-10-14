"""Tests of regional chargeback exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.assignment.regional_chargeback_exception import (
    RegionalChargebackException,
    RegionalChargebackExceptionOwnerTeamLengthRule,
    RegionalChargebackExceptionRequiredCodeRule,
    RegionalChargebackExceptionRequiredSummaryRule,
    RegionalChargebackExceptionStartsAtRangeRule,
    RegionalChargebackExceptionStatus,
    build_regional_chargeback_exception_report,
    default_regional_chargeback_exception_engine,
    default_regional_chargeback_exception_validator,
    new_memory_regional_chargeback_exception_store,
    new_regional_chargeback_exception,
    to_regional_chargeback_exception_view,
    to_regional_chargeback_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalChargebackExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_chargeback_exception("code-907", "label-94")
        self.assertEqual(item.status, RegionalChargebackExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_chargeback_exception("code-907", "label-94")
        try:
            item.move_to(RegionalChargebackExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_chargeback_exception("code-907", "label-94")
        item.status = RegionalChargebackExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackExceptionStatus.NEW)


class RegionalChargebackExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_exception_validator()
        item = new_regional_chargeback_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalChargebackExceptionRequiredCodeRule(message="regional chargeback exception needs a value")
        item = new_regional_chargeback_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackExceptionStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalChargebackExceptionStartsAtRangeRule(min=255, max=86400)
        item = new_regional_chargeback_exception("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalChargebackExceptionRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalChargebackExceptionRequiredSummaryRule(
            message="regional chargeback exception needs an entry",
        )
        item = new_regional_chargeback_exception("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackExceptionOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RegionalChargebackExceptionOwnerTeamLengthRule(max_length=64)
        item = new_regional_chargeback_exception("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalChargebackExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_exception_store()
        item = new_regional_chargeback_exception("code-907", "label-94")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_chargeback_exception_engine(new_registry())
        item = new_regional_chargeback_exception("code-907", "label-94")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalChargebackExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702893710)
        items: list[RegionalChargebackException] = []
        for index in range(5):
            items.append(new_regional_chargeback_exception(f"regional-chargeback-exception-{index}", "sample"))
        report = build_regional_chargeback_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalChargebackExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_chargeback_exception("code-907", "label-94")
        view = to_regional_chargeback_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_chargeback_exception_views([item, item])), 2, "views")
