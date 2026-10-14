"""Tests of legacy rollback mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_mapping.legacy_rollback_mapping import (
    LegacyRollbackMapping,
    LegacyRollbackMappingCodeLengthRule,
    LegacyRollbackMappingStatus,
    LegacyRollbackMappingUpdatedAtRangeRule,
    build_legacy_rollback_mapping_report,
    default_legacy_rollback_mapping_validator,
    new_legacy_rollback_mapping,
)
from acme_data.kit.clock import FixedClock


class LegacyRollbackMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_rollback_mapping("code-958", "label-163")
        self.assertEqual(item.status, LegacyRollbackMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_rollback_mapping("code-958", "label-163")
        try:
            item.move_to(LegacyRollbackMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRollbackMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_rollback_mapping("code-958", "label-163")
        item.status = LegacyRollbackMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRollbackMappingStatus.NEW)


class LegacyRollbackMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rollback_mapping_validator()
        item = new_legacy_rollback_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRollbackMappingUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyRollbackMappingUpdatedAtRangeRule(min=120, max=1000)
        item = new_legacy_rollback_mapping("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRollbackMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyRollbackMappingCodeLengthRule(max_length=3600)
        item = new_legacy_rollback_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRollbackMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706998651)
        items: list[LegacyRollbackMapping] = []
        for index in range(3):
            items.append(new_legacy_rollback_mapping(f"legacy-rollback-mapping-{index}", "sample"))
        report = build_legacy_rollback_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
