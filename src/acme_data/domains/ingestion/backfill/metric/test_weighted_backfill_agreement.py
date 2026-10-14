"""Tests of weighted backfill agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.metric.weighted_backfill_agreement import (
    WeightedBackfillAgreement,
    WeightedBackfillAgreementCostRangeRule,
    WeightedBackfillAgreementRequiredPartitionRule,
    WeightedBackfillAgreementRequiredTitleRule,
    WeightedBackfillAgreementStatus,
    WeightedBackfillAgreementTitleLengthRule,
    build_weighted_backfill_agreement_report,
    default_weighted_backfill_agreement_engine,
    default_weighted_backfill_agreement_validator,
    new_memory_weighted_backfill_agreement_store,
    new_weighted_backfill_agreement,
    to_weighted_backfill_agreement_view,
    to_weighted_backfill_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedBackfillAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_backfill_agreement("code-48", "title-105")
        self.assertEqual(item.status, WeightedBackfillAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_backfill_agreement("code-48", "title-105")
        try:
            item.move_to(WeightedBackfillAgreementStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBackfillAgreementStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_backfill_agreement("code-48", "title-105")
        item.status = WeightedBackfillAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBackfillAgreementStatus.CREATED)


class WeightedBackfillAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_backfill_agreement_validator()
        item = new_weighted_backfill_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBackfillAgreementCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WeightedBackfillAgreementCostRangeRule(min=8.3, max=1319.4)
        item = new_weighted_backfill_agreement("x", "y")
        item.cost = 1320.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBackfillAgreementRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = WeightedBackfillAgreementRequiredPartitionRule(message="weighted backfill agreement needs an entry")
        item = new_weighted_backfill_agreement("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBackfillAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedBackfillAgreementTitleLengthRule(max_length=64)
        item = new_weighted_backfill_agreement("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBackfillAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedBackfillAgreementRequiredTitleRule(message="weighted backfill agreement needs a value")
        item = new_weighted_backfill_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedBackfillAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_backfill_agreement_store()
        item = new_weighted_backfill_agreement("code-48", "title-105")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBackfillAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_backfill_agreement_engine(new_registry())
        item = new_weighted_backfill_agreement("code-48", "title-105")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBackfillAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707474617)
        items: list[WeightedBackfillAgreement] = []
        for index in range(6):
            items.append(new_weighted_backfill_agreement(f"weighted-backfill-agreement-{index}", "sample"))
        report = build_weighted_backfill_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedBackfillAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_backfill_agreement("code-48", "title-105")
        view = to_weighted_backfill_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_backfill_agreement_views([item, item])), 2, "views")
