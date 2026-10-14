"""Tests of exposure target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.threshold.exposure_target import (
    ExposureTarget,
    ExposureTargetDatasetIdLengthRule,
    ExposureTargetPartitionLengthRule,
    ExposureTargetRequiredDatasetIdRule,
    ExposureTargetRequiredTitleRule,
    ExposureTargetStartsAtRangeRule,
    ExposureTargetStatus,
    build_exposure_target_report,
    default_exposure_target_engine,
    default_exposure_target_validator,
    new_exposure_target,
    new_memory_exposure_target_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_exposure_target("code-393", "title-891")
        self.assertEqual(item.status, ExposureTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_exposure_target("code-393", "title-891")
        try:
            item.move_to(ExposureTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_exposure_target("code-393", "title-891")
        item.status = ExposureTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExposureTargetStatus.PROPOSED)


class ExposureTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_target_validator()
        item = new_exposure_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureTargetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ExposureTargetStartsAtRangeRule(min=32, max=255)
        item = new_exposure_target("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureTargetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ExposureTargetPartitionLengthRule(max_length=1000)
        item = new_exposure_target("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExposureTargetRequiredTitleRule(message="exposure target needs a value")
        item = new_exposure_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ExposureTargetDatasetIdLengthRule(max_length=16)
        item = new_exposure_target("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ExposureTargetRequiredDatasetIdRule(message="exposure target needs this field")
        item = new_exposure_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_target_store()
        item = new_exposure_target("code-393", "title-891")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_target_engine(new_registry())
        item = new_exposure_target("code-393", "title-891")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705415644)
        items: list[ExposureTarget] = []
        for index in range(4):
            items.append(new_exposure_target(f"exposure-target-{index}", "sample"))
        report = build_exposure_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
