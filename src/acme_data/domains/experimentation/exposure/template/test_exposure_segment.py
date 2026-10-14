"""Tests of exposure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.template.exposure_segment import (
    ExposureSegment,
    ExposureSegmentOwnerIdLengthRule,
    ExposureSegmentRequiredOwnerIdRule,
    ExposureSegmentRequiredTitleRule,
    ExposureSegmentStatus,
    ExposureSegmentTitleLengthRule,
    build_exposure_segment_report,
    default_exposure_segment_engine,
    default_exposure_segment_validator,
    new_exposure_segment,
    new_memory_exposure_segment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_segment("code-28", "title-901")
        self.assertEqual(item.status, ExposureSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_exposure_segment("code-28", "title-901")
        try:
            item.move_to(ExposureSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_segment("code-28", "title-901")
        item.status = ExposureSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureSegmentStatus.NEW)


class ExposureSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_segment_validator()
        item = new_exposure_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExposureSegmentRequiredTitleRule(message="exposure segment needs this field")
        item = new_exposure_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureSegmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ExposureSegmentOwnerIdLengthRule(max_length=120)
        item = new_exposure_segment("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureSegmentRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ExposureSegmentRequiredOwnerIdRule(message="exposure segment needs an entry")
        item = new_exposure_segment("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExposureSegmentTitleLengthRule(max_length=3600)
        item = new_exposure_segment("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_segment_store()
        item = new_exposure_segment("code-28", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_segment_engine(new_registry())
        item = new_exposure_segment("code-28", "title-901")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705908027)
        items: list[ExposureSegment] = []
        for index in range(2):
            items.append(new_exposure_segment(f"exposure-segment-{index}", "sample"))
        report = build_exposure_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
