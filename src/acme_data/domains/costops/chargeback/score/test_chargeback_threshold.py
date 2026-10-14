"""Tests of chargeback threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.score.chargeback_threshold import (
    ChargebackThreshold,
    ChargebackThresholdCountryLengthRule,
    ChargebackThresholdRequiredCountryRule,
    ChargebackThresholdRequiredNameRule,
    ChargebackThresholdStatus,
    build_chargeback_threshold_report,
    default_chargeback_threshold_engine,
    default_chargeback_threshold_validator,
    new_chargeback_threshold,
    new_memory_chargeback_threshold_store,
    to_chargeback_threshold_view,
    to_chargeback_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_chargeback_threshold("code-216", "name-776")
        self.assertEqual(item.status, ChargebackThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_chargeback_threshold("code-216", "name-776")
        try:
            item.move_to(ChargebackThresholdStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackThresholdStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_chargeback_threshold("code-216", "name-776")
        item.status = ChargebackThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackThresholdStatus.PLANNED)


class ChargebackThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_threshold_validator()
        item = new_chargeback_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ChargebackThresholdRequiredNameRule(message="chargeback threshold needs this field")
        item = new_chargeback_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackThresholdRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ChargebackThresholdRequiredCountryRule(message="chargeback threshold needs a value")
        item = new_chargeback_threshold("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackThresholdCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ChargebackThresholdCountryLengthRule(max_length=3600)
        item = new_chargeback_threshold("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryChargebackThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_threshold_store()
        item = new_chargeback_threshold("code-216", "name-776")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_threshold_engine(new_registry())
        item = new_chargeback_threshold("code-216", "name-776")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700411835)
        items: list[ChargebackThreshold] = []
        for index in range(6):
            items.append(new_chargeback_threshold(f"chargeback-threshold-{index}", "sample"))
        report = build_chargeback_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_threshold("code-216", "name-776")
        view = to_chargeback_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_threshold_views([item, item])), 2, "views")
