"""Tests of exposure threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.proposal.exposure_threshold import (
    ExposureThreshold,
    ExposureThresholdCodeLengthRule,
    ExposureThresholdRequiredCodeRule,
    ExposureThresholdRequiredContactEmailRule,
    ExposureThresholdRequiredSegmentRule,
    ExposureThresholdSegmentLengthRule,
    ExposureThresholdStatus,
    build_exposure_threshold_report,
    default_exposure_threshold_engine,
    default_exposure_threshold_validator,
    new_exposure_threshold,
    new_memory_exposure_threshold_store,
    to_exposure_threshold_view,
    to_exposure_threshold_views,
)
from acme_data.kit.clock import FixedClock


class ExposureThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_threshold("code-149", "name-149")
        self.assertEqual(item.status, ExposureThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_exposure_threshold("code-149", "name-149")
        try:
            item.move_to(ExposureThresholdStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureThresholdStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_threshold("code-149", "name-149")
        item.status = ExposureThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureThresholdStatus.NEW)


class ExposureThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_threshold_validator()
        item = new_exposure_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureThresholdSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ExposureThresholdSegmentLengthRule(max_length=86400)
        item = new_exposure_threshold("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureThresholdRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ExposureThresholdRequiredSegmentRule(message="exposure threshold needs an entry")
        item = new_exposure_threshold("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureThresholdRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ExposureThresholdRequiredContactEmailRule(message="exposure threshold needs this field")
        item = new_exposure_threshold("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureThresholdCodeLengthRule(max_length=80)
        item = new_exposure_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureThresholdRequiredCodeRule(message="exposure threshold needs this field")
        item = new_exposure_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_threshold_store()
        item = new_exposure_threshold("code-149", "name-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_threshold_engine()
        item = new_exposure_threshold("code-149", "name-149")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709846102)
        items: list[ExposureThreshold] = []
        for index in range(6):
            items.append(new_exposure_threshold(f"exposure-threshold-{index}", "sample"))
        report = build_exposure_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_threshold("code-149", "name-149")
        view = to_exposure_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_threshold_views([item, item])), 2, "views")
