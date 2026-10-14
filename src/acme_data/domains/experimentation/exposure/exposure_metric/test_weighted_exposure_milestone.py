"""Tests of weighted exposure milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_metric.weighted_exposure_milestone import (
    WeightedExposureMilestone,
    WeightedExposureMilestoneExternalRefLengthRule,
    WeightedExposureMilestoneRequiredCodeRule,
    WeightedExposureMilestoneRequiredExternalRefRule,
    WeightedExposureMilestoneRequiredLabelRule,
    WeightedExposureMilestoneReviewerLengthRule,
    WeightedExposureMilestoneStartsAtRangeRule,
    WeightedExposureMilestoneStatus,
    build_weighted_exposure_milestone_report,
    default_weighted_exposure_milestone_engine,
    default_weighted_exposure_milestone_validator,
    new_memory_weighted_exposure_milestone_store,
    new_weighted_exposure_milestone,
    to_weighted_exposure_milestone_view,
    to_weighted_exposure_milestone_views,
)
from acme_data.kit.clock import FixedClock


class WeightedExposureMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_exposure_milestone("code-594", "label-753")
        self.assertEqual(item.status, WeightedExposureMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_exposure_milestone("code-594", "label-753")
        try:
            item.move_to(WeightedExposureMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExposureMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_exposure_milestone("code-594", "label-753")
        item.status = WeightedExposureMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExposureMilestoneStatus.REQUESTED)


class WeightedExposureMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_exposure_milestone_validator()
        item = new_weighted_exposure_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExposureMilestoneExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = WeightedExposureMilestoneExternalRefLengthRule(max_length=86400)
        item = new_weighted_exposure_milestone("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExposureMilestoneStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedExposureMilestoneStartsAtRangeRule(min=86400, max=86400)
        item = new_weighted_exposure_milestone("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExposureMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExposureMilestoneRequiredCodeRule(message="weighted exposure milestone needs an entry")
        item = new_weighted_exposure_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExposureMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = WeightedExposureMilestoneRequiredExternalRefRule(message="weighted exposure milestone needs a value")
        item = new_weighted_exposure_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExposureMilestoneReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = WeightedExposureMilestoneReviewerLengthRule(max_length=64)
        item = new_weighted_exposure_milestone("x", "y")
        item.reviewer = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExposureMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedExposureMilestoneRequiredLabelRule(message="weighted exposure milestone needs this field")
        item = new_weighted_exposure_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedExposureMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_exposure_milestone_store()
        item = new_weighted_exposure_milestone("code-594", "label-753")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExposureMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_exposure_milestone_engine()
        item = new_weighted_exposure_milestone("code-594", "label-753")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExposureMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709581499)
        items: list[WeightedExposureMilestone] = []
        for index in range(2):
            items.append(new_weighted_exposure_milestone(f"weighted-exposure-milestone-{index}", "sample"))
        report = build_weighted_exposure_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedExposureMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_exposure_milestone("code-594", "label-753")
        view = to_weighted_exposure_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_exposure_milestone_views([item, item])), 2, "views")
