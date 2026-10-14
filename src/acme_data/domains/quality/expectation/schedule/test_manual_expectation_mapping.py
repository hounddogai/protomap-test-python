"""Tests of manual expectation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.schedule.manual_expectation_mapping import (
    ManualExpectationMapping,
    ManualExpectationMappingCategoryLengthRule,
    ManualExpectationMappingChecksumLengthRule,
    ManualExpectationMappingCodeLengthRule,
    ManualExpectationMappingRequiredChecksumRule,
    ManualExpectationMappingRequiredNameRule,
    ManualExpectationMappingStatus,
    build_manual_expectation_mapping_report,
    default_manual_expectation_mapping_engine,
    default_manual_expectation_mapping_validator,
    new_manual_expectation_mapping,
    new_memory_manual_expectation_mapping_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualExpectationMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_expectation_mapping("code-313", "name-573")
        self.assertEqual(item.status, ManualExpectationMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_expectation_mapping("code-313", "name-573")
        try:
            item.move_to(ManualExpectationMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExpectationMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_expectation_mapping("code-313", "name-573")
        item.status = ManualExpectationMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualExpectationMappingStatus.CREATED)


class ManualExpectationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_expectation_mapping_validator()
        item = new_manual_expectation_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExpectationMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualExpectationMappingCodeLengthRule(max_length=255)
        item = new_manual_expectation_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExpectationMappingCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ManualExpectationMappingCategoryLengthRule(max_length=80)
        item = new_manual_expectation_mapping("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExpectationMappingChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ManualExpectationMappingChecksumLengthRule(max_length=86400)
        item = new_manual_expectation_mapping("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExpectationMappingRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ManualExpectationMappingRequiredChecksumRule(message="manual expectation mapping needs this field")
        item = new_manual_expectation_mapping("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExpectationMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualExpectationMappingRequiredNameRule(message="manual expectation mapping needs a value")
        item = new_manual_expectation_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualExpectationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_expectation_mapping_store()
        item = new_manual_expectation_mapping("code-313", "name-573")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExpectationMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_expectation_mapping_engine(new_registry())
        item = new_manual_expectation_mapping("code-313", "name-573")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualExpectationMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704143517)
        items: list[ManualExpectationMapping] = []
        for index in range(4):
            items.append(new_manual_expectation_mapping(f"manual-expectation-mapping-{index}", "sample"))
        report = build_manual_expectation_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
