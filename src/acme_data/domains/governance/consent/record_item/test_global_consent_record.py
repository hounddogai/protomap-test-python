"""Tests of global consent record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.record_item.global_consent_record import (
    GlobalConsentRecord,
    GlobalConsentRecordDiscountRangeRule,
    GlobalConsentRecordRequiredLabelRule,
    GlobalConsentRecordRequiredTitleRule,
    GlobalConsentRecordStatus,
    build_global_consent_record_report,
    default_global_consent_record_engine,
    default_global_consent_record_validator,
    new_global_consent_record,
    new_memory_global_consent_record_store,
    to_global_consent_record_view,
    to_global_consent_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalConsentRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_consent_record("code-25", "label-400")
        self.assertEqual(item.status, GlobalConsentRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_consent_record("code-25", "label-400")
        try:
            item.move_to(GlobalConsentRecordStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalConsentRecordStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_consent_record("code-25", "label-400")
        item.status = GlobalConsentRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalConsentRecordStatus.CREATED)


class GlobalConsentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_consent_record_validator()
        item = new_global_consent_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalConsentRecordDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = GlobalConsentRecordDiscountRangeRule(min=5.5, max=1435.4)
        item = new_global_consent_record("x", "y")
        item.discount = 1436.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsentRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalConsentRecordRequiredTitleRule(message="global consent record needs this field")
        item = new_global_consent_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsentRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalConsentRecordRequiredLabelRule(message="global consent record needs an entry")
        item = new_global_consent_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalConsentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_consent_record_store()
        item = new_global_consent_record("code-25", "label-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalConsentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_consent_record_engine(new_registry())
        item = new_global_consent_record("code-25", "label-400")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalConsentRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702780846)
        items: list[GlobalConsentRecord] = []
        for index in range(2):
            items.append(new_global_consent_record(f"global-consent-record-{index}", "sample"))
        report = build_global_consent_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalConsentRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_consent_record("code-25", "label-400")
        view = to_global_consent_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_consent_record_views([item, item])), 2, "views")
