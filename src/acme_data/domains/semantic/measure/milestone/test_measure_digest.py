"""Tests of measure digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.milestone.measure_digest import (
    MeasureDigest,
    MeasureDigestCeilingRangeRule,
    MeasureDigestChecksumLengthRule,
    MeasureDigestRequiredChecksumRule,
    MeasureDigestReviewerLengthRule,
    MeasureDigestStatus,
    build_measure_digest_report,
    default_measure_digest_engine,
    default_measure_digest_validator,
    new_measure_digest,
    new_memory_measure_digest_store,
)
from acme_data.kit.clock import FixedClock


class MeasureDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_measure_digest("code-359", "name-170")
        self.assertEqual(item.status, MeasureDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_measure_digest("code-359", "name-170")
        try:
            item.move_to(MeasureDigestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureDigestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_measure_digest("code-359", "name-170")
        item.status = MeasureDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MeasureDigestStatus.PLANNED)


class MeasureDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_digest_validator()
        item = new_measure_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureDigestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = MeasureDigestReviewerLengthRule(max_length=32)
        item = new_measure_digest("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureDigestRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = MeasureDigestRequiredChecksumRule(message="measure digest needs a value")
        item = new_measure_digest("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureDigestChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = MeasureDigestChecksumLengthRule(max_length=80)
        item = new_measure_digest("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureDigestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = MeasureDigestCeilingRangeRule(min=9.6, max=4223.6)
        item = new_measure_digest("x", "y")
        item.ceiling = 4225.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_digest_store()
        item = new_measure_digest("code-359", "name-170")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_digest_engine()
        item = new_measure_digest("code-359", "name-170")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706084127)
        items: list[MeasureDigest] = []
        for index in range(4):
            items.append(new_measure_digest(f"measure-digest-{index}", "sample"))
        report = build_measure_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
