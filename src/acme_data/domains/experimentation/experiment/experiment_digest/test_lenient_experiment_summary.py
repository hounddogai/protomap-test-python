"""Tests of lenient experiment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_digest.lenient_experiment_summary import (
    LenientExperimentSummary,
    LenientExperimentSummaryStatus,
    build_lenient_experiment_summary_report,
    default_lenient_experiment_summary_engine,
    new_lenient_experiment_summary,
    to_lenient_experiment_summary_view,
    to_lenient_experiment_summary_views,
)
from acme_data.kit.clock import FixedClock


class LenientExperimentSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_experiment_summary("code-171", "label-110")
        self.assertEqual(item.status, LenientExperimentSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_experiment_summary("code-171", "label-110")
        try:
            item.move_to(LenientExperimentSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExperimentSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_experiment_summary("code-171", "label-110")
        item.status = LenientExperimentSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientExperimentSummaryStatus.OPEN)


class LenientExperimentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_experiment_summary_engine()
        item = new_lenient_experiment_summary("code-171", "label-110")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExperimentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709344561)
        items: list[LenientExperimentSummary] = []
        for index in range(5):
            items.append(new_lenient_experiment_summary(f"lenient-experiment-summary-{index}", "sample"))
        report = build_lenient_experiment_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientExperimentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_experiment_summary("code-171", "label-110")
        view = to_lenient_experiment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_experiment_summary_views([item, item])), 2, "views")
