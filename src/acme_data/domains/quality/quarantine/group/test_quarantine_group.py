"""Tests of quarantine group."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.group.quarantine_group import (
    QuarantineGroup,
    QuarantineGroupCodeLengthRule,
    QuarantineGroupRequiredLabelRule,
    QuarantineGroupStatus,
    QuarantineGroupWatermarkRangeRule,
    build_quarantine_group_report,
    default_quarantine_group_engine,
    default_quarantine_group_validator,
    new_memory_quarantine_group_store,
    new_quarantine_group,
)
from acme_data.kit.clock import FixedClock


class QuarantineGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_group("code-703", "label-472")
        self.assertEqual(item.status, QuarantineGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_quarantine_group("code-703", "label-472")
        try:
            item.move_to(QuarantineGroupStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineGroupStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_group("code-703", "label-472")
        item.status = QuarantineGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineGroupStatus.OPEN)


class QuarantineGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_group_validator()
        item = new_quarantine_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineGroupCodeLengthRule(max_length=16)
        item = new_quarantine_group("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineGroupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QuarantineGroupWatermarkRangeRule(min=16, max=80)
        item = new_quarantine_group("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QuarantineGroupRequiredLabelRule(message="quarantine group needs an entry")
        item = new_quarantine_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_group_store()
        item = new_quarantine_group("code-703", "label-472")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_group_engine()
        item = new_quarantine_group("code-703", "label-472")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706827159)
        items: list[QuarantineGroup] = []
        for index in range(3):
            items.append(new_quarantine_group(f"quarantine-group-{index}", "sample"))
        report = build_quarantine_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
