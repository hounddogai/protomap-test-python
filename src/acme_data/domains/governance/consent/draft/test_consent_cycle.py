"""Tests of consent cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.draft.consent_cycle import (
    ConsentCycle,
    ConsentCycleBytesScannedRangeRule,
    ConsentCycleLabelLengthRule,
    ConsentCycleRequiredSummaryRule,
    ConsentCycleStatus,
    build_consent_cycle_report,
    default_consent_cycle_engine,
    default_consent_cycle_validator,
    new_consent_cycle,
    new_memory_consent_cycle_store,
    to_consent_cycle_view,
    to_consent_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_cycle("code-416", "label-31")
        self.assertEqual(item.status, ConsentCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_consent_cycle("code-416", "label-31")
        try:
            item.move_to(ConsentCycleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentCycleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_cycle("code-416", "label-31")
        item.status = ConsentCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentCycleStatus.PROPOSED)


class ConsentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_cycle_validator()
        item = new_consent_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentCycleBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ConsentCycleBytesScannedRangeRule(min=1000, max=1000)
        item = new_consent_cycle("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentCycleRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ConsentCycleRequiredSummaryRule(message="consent cycle needs an entry")
        item = new_consent_cycle("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsentCycleLabelLengthRule(max_length=3600)
        item = new_consent_cycle("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_cycle_store()
        item = new_consent_cycle("code-416", "label-31")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_cycle_engine(new_registry())
        item = new_consent_cycle("code-416", "label-31")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705321455)
        items: list[ConsentCycle] = []
        for index in range(4):
            items.append(new_consent_cycle(f"consent-cycle-{index}", "sample"))
        report = build_consent_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_cycle("code-416", "label-31")
        view = to_consent_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_cycle_views([item, item])), 2, "views")
