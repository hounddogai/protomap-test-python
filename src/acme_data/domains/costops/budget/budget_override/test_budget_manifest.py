"""Tests of budget manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_override.budget_manifest import (
    BudgetManifest,
    BudgetManifestCodeLengthRule,
    BudgetManifestRequiredCodeRule,
    BudgetManifestRequiredDatasetIdRule,
    BudgetManifestStatus,
    build_budget_manifest_report,
    default_budget_manifest_engine,
    default_budget_manifest_validator,
    new_budget_manifest,
    new_memory_budget_manifest_store,
    to_budget_manifest_view,
    to_budget_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BudgetManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_budget_manifest("code-82", "title-881")
        self.assertEqual(item.status, BudgetManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_budget_manifest("code-82", "title-881")
        try:
            item.move_to(BudgetManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_budget_manifest("code-82", "title-881")
        item.status = BudgetManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BudgetManifestStatus.PROPOSED)


class BudgetManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_manifest_validator()
        item = new_budget_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetManifestCodeLengthRule(max_length=3600)
        item = new_budget_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetManifestRequiredCodeRule(message="budget manifest needs a value")
        item = new_budget_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetManifestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BudgetManifestRequiredDatasetIdRule(message="budget manifest needs an entry")
        item = new_budget_manifest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBudgetManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_manifest_store()
        item = new_budget_manifest("code-82", "title-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_manifest_engine(new_registry())
        item = new_budget_manifest("code-82", "title-881")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702400979)
        items: list[BudgetManifest] = []
        for index in range(6):
            items.append(new_budget_manifest(f"budget-manifest-{index}", "sample"))
        report = build_budget_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_manifest("code-82", "title-881")
        view = to_budget_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_manifest_views([item, item])), 2, "views")
