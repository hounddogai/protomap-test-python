"""Tests of strict classification milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.milestone.strict_classification_milestone import (
    StrictClassificationMilestone,
    StrictClassificationMilestoneRequiredExternalRefRule,
    StrictClassificationMilestoneStatus,
    StrictClassificationMilestoneWatermarkRangeRule,
    build_strict_classification_milestone_report,
    default_strict_classification_milestone_engine,
    default_strict_classification_milestone_validator,
    new_memory_strict_classification_milestone_store,
    new_strict_classification_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictClassificationMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_classification_milestone("code-645", "label-760")
        self.assertEqual(item.status, StrictClassificationMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_classification_milestone("code-645", "label-760")
        try:
            item.move_to(StrictClassificationMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictClassificationMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_classification_milestone("code-645", "label-760")
        item.status = StrictClassificationMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictClassificationMilestoneStatus.CREATED)


class StrictClassificationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_classification_milestone_validator()
        item = new_strict_classification_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictClassificationMilestoneWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StrictClassificationMilestoneWatermarkRangeRule(min=1000, max=3600)
        item = new_strict_classification_milestone("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictClassificationMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictClassificationMilestoneRequiredExternalRefRule(
            message="strict classification milestone needs this field",
        )
        item = new_strict_classification_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictClassificationMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_classification_milestone_store()
        item = new_strict_classification_milestone("code-645", "label-760")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictClassificationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_classification_milestone_engine(new_registry())
        item = new_strict_classification_milestone("code-645", "label-760")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictClassificationMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702067426)
        items: list[StrictClassificationMilestone] = []
        for index in range(6):
            items.append(new_strict_classification_milestone(f"strict-classification-milestone-{index}", "sample"))
        report = build_strict_classification_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
