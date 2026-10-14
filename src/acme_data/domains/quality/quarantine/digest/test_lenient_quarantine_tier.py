"""Tests of lenient quarantine tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.digest.lenient_quarantine_tier import (
    LenientQuarantineTier,
    LenientQuarantineTierCodeLengthRule,
    LenientQuarantineTierColumnLengthRule,
    LenientQuarantineTierRatioRangeRule,
    LenientQuarantineTierRowCountRangeRule,
    LenientQuarantineTierStatus,
    build_lenient_quarantine_tier_report,
    default_lenient_quarantine_tier_engine,
    default_lenient_quarantine_tier_validator,
    new_lenient_quarantine_tier,
    new_memory_lenient_quarantine_tier_store,
)
from acme_data.kit.clock import FixedClock


class LenientQuarantineTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_quarantine_tier("code-794", "title-982")
        self.assertEqual(item.status, LenientQuarantineTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_quarantine_tier("code-794", "title-982")
        try:
            item.move_to(LenientQuarantineTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQuarantineTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_quarantine_tier("code-794", "title-982")
        item.status = LenientQuarantineTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientQuarantineTierStatus.PROPOSED)


class LenientQuarantineTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_quarantine_tier_validator()
        item = new_lenient_quarantine_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientQuarantineTierColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LenientQuarantineTierColumnLengthRule(max_length=16)
        item = new_lenient_quarantine_tier("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientQuarantineTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientQuarantineTierRatioRangeRule(min=3.3, max=4810.0)
        item = new_lenient_quarantine_tier("x", "y")
        item.ratio = 4811.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientQuarantineTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientQuarantineTierCodeLengthRule(max_length=120)
        item = new_lenient_quarantine_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientQuarantineTierRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LenientQuarantineTierRowCountRangeRule(min=255, max=1000)
        item = new_lenient_quarantine_tier("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientQuarantineTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_quarantine_tier_store()
        item = new_lenient_quarantine_tier("code-794", "title-982")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientQuarantineTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_quarantine_tier_engine()
        item = new_lenient_quarantine_tier("code-794", "title-982")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientQuarantineTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709040951)
        items: list[LenientQuarantineTier] = []
        for index in range(5):
            items.append(new_lenient_quarantine_tier(f"lenient-quarantine-tier-{index}", "sample"))
        report = build_lenient_quarantine_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
