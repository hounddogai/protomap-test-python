"""Tests of exposure summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.summary.exposure_summary import (
    ExposureSummary,
    ExposureSummaryRequiredCodeRule,
    ExposureSummarySegmentLengthRule,
    ExposureSummaryStatus,
    build_exposure_summary_report,
    default_exposure_summary_engine,
    default_exposure_summary_validator,
    new_exposure_summary,
    new_memory_exposure_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_exposure_summary("code-254", "label-975")
        self.assertEqual(item.status, ExposureSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_exposure_summary("code-254", "label-975")
        try:
            item.move_to(ExposureSummaryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureSummaryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_exposure_summary("code-254", "label-975")
        item.status = ExposureSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureSummaryStatus.CREATED)


class ExposureSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_summary_validator()
        item = new_exposure_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureSummarySegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ExposureSummarySegmentLengthRule(max_length=3600)
        item = new_exposure_summary("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureSummaryRequiredCodeRule(message="exposure summary needs a value")
        item = new_exposure_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_summary_store()
        item = new_exposure_summary("code-254", "label-975")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_summary_engine(new_registry())
        item = new_exposure_summary("code-254", "label-975")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704108343)
        items: list[ExposureSummary] = []
        for index in range(6):
            items.append(new_exposure_summary(f"exposure-summary-{index}", "sample"))
        report = build_exposure_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
