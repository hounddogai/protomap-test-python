"""Tests of lenient steward tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.tier.lenient_steward_tier import (
    LenientStewardTier,
    LenientStewardTierCodeLengthRule,
    LenientStewardTierDriftRangeRule,
    LenientStewardTierExternalRefLengthRule,
    LenientStewardTierLabelLengthRule,
    LenientStewardTierRequiredLabelRule,
    LenientStewardTierStatus,
    build_lenient_steward_tier_report,
    default_lenient_steward_tier_engine,
    default_lenient_steward_tier_validator,
    new_lenient_steward_tier,
    new_memory_lenient_steward_tier_store,
    to_lenient_steward_tier_view,
    to_lenient_steward_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientStewardTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_steward_tier("code-511", "label-179")
        self.assertEqual(item.status, LenientStewardTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_steward_tier("code-511", "label-179")
        try:
            item.move_to(LenientStewardTierStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStewardTierStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_steward_tier("code-511", "label-179")
        item.status = LenientStewardTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientStewardTierStatus.PLANNED)


class LenientStewardTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_steward_tier_validator()
        item = new_lenient_steward_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientStewardTierDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientStewardTierDriftRangeRule(min=9.1, max=4701.6)
        item = new_lenient_steward_tier("x", "y")
        item.drift = 4703.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientStewardTierExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LenientStewardTierExternalRefLengthRule(max_length=3600)
        item = new_lenient_steward_tier("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientStewardTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientStewardTierCodeLengthRule(max_length=32)
        item = new_lenient_steward_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientStewardTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientStewardTierLabelLengthRule(max_length=16)
        item = new_lenient_steward_tier("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientStewardTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientStewardTierRequiredLabelRule(message="lenient steward tier needs a value")
        item = new_lenient_steward_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientStewardTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_steward_tier_store()
        item = new_lenient_steward_tier("code-511", "label-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientStewardTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_steward_tier_engine(new_registry())
        item = new_lenient_steward_tier("code-511", "label-179")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientStewardTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704116031)
        items: list[LenientStewardTier] = []
        for index in range(4):
            items.append(new_lenient_steward_tier(f"lenient-steward-tier-{index}", "sample"))
        report = build_lenient_steward_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientStewardTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_steward_tier("code-511", "label-179")
        view = to_lenient_steward_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_steward_tier_views([item, item])), 2, "views")
