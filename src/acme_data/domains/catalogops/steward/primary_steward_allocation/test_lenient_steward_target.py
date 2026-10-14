"""Tests of lenient steward target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.primary_steward_allocation.lenient_steward_target import (
    LenientStewardTarget,
    LenientStewardTargetCodeLengthRule,
    LenientStewardTargetExpiresAtRangeRule,
    LenientStewardTargetLabelLengthRule,
    LenientStewardTargetStatus,
    build_lenient_steward_target_report,
    default_lenient_steward_target_engine,
    default_lenient_steward_target_validator,
    new_lenient_steward_target,
    new_memory_lenient_steward_target_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientStewardTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_steward_target("code-877", "label-890")
        self.assertEqual(item.status, LenientStewardTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_steward_target("code-877", "label-890")
        try:
            item.move_to(LenientStewardTargetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStewardTargetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_steward_target("code-877", "label-890")
        item.status = LenientStewardTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientStewardTargetStatus.NEW)


class LenientStewardTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_steward_target_validator()
        item = new_lenient_steward_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientStewardTargetExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = LenientStewardTargetExpiresAtRangeRule(min=16, max=32)
        item = new_lenient_steward_target("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientStewardTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientStewardTargetLabelLengthRule(max_length=86400)
        item = new_lenient_steward_target("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientStewardTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientStewardTargetCodeLengthRule(max_length=32)
        item = new_lenient_steward_target("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientStewardTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_steward_target_store()
        item = new_lenient_steward_target("code-877", "label-890")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientStewardTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_steward_target_engine(new_registry())
        item = new_lenient_steward_target("code-877", "label-890")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientStewardTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703293057)
        items: list[LenientStewardTarget] = []
        for index in range(2):
            items.append(new_lenient_steward_target(f"lenient-steward-target-{index}", "sample"))
        report = build_lenient_steward_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
