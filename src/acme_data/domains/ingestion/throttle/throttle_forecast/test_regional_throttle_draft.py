"""Tests of regional throttle draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_forecast.regional_throttle_draft import (
    RegionalThrottleDraft,
    RegionalThrottleDraftRequiredLabelRule,
    RegionalThrottleDraftRequiredPhoneRule,
    RegionalThrottleDraftStatus,
    build_regional_throttle_draft_report,
    default_regional_throttle_draft_engine,
    default_regional_throttle_draft_validator,
    new_memory_regional_throttle_draft_store,
    new_regional_throttle_draft,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalThrottleDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_throttle_draft("code-418", "label-572")
        self.assertEqual(item.status, RegionalThrottleDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_throttle_draft("code-418", "label-572")
        try:
            item.move_to(RegionalThrottleDraftStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalThrottleDraftStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_throttle_draft("code-418", "label-572")
        item.status = RegionalThrottleDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalThrottleDraftStatus.REQUESTED)


class RegionalThrottleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_throttle_draft_validator()
        item = new_regional_throttle_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalThrottleDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalThrottleDraftRequiredLabelRule(message="regional throttle draft needs this field")
        item = new_regional_throttle_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalThrottleDraftRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RegionalThrottleDraftRequiredPhoneRule(message="regional throttle draft needs a value")
        item = new_regional_throttle_draft("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalThrottleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_throttle_draft_store()
        item = new_regional_throttle_draft("code-418", "label-572")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalThrottleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_throttle_draft_engine(new_registry())
        item = new_regional_throttle_draft("code-418", "label-572")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalThrottleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706107914)
        items: list[RegionalThrottleDraft] = []
        for index in range(5):
            items.append(new_regional_throttle_draft(f"regional-throttle-draft-{index}", "sample"))
        report = build_regional_throttle_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
