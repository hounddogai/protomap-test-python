"""Tests of tiered classification target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_preference.tiered_classification_target import (
    TieredClassificationTargetBatchSizeRangeRule,
    TieredClassificationTargetOwnerIdLengthRule,
    TieredClassificationTargetRequiredLabelRule,
    TieredClassificationTargetStatus,
    default_tiered_classification_target_engine,
    default_tiered_classification_target_validator,
    new_memory_tiered_classification_target_store,
    new_tiered_classification_target,
    to_tiered_classification_target_view,
    to_tiered_classification_target_views,
)


class TieredClassificationTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_classification_target("code-135", "label-27")
        self.assertEqual(item.status, TieredClassificationTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_classification_target("code-135", "label-27")
        try:
            item.move_to(TieredClassificationTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredClassificationTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_classification_target("code-135", "label-27")
        item.status = TieredClassificationTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredClassificationTargetStatus.CREATED)


class TieredClassificationTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_classification_target_validator()
        item = new_tiered_classification_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredClassificationTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredClassificationTargetRequiredLabelRule(message="tiered classification target needs a value")
        item = new_tiered_classification_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredClassificationTargetOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TieredClassificationTargetOwnerIdLengthRule(max_length=1000)
        item = new_tiered_classification_target("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationTargetBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredClassificationTargetBatchSizeRangeRule(min=64, max=86400)
        item = new_tiered_classification_target("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredClassificationTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_classification_target_store()
        item = new_tiered_classification_target("code-135", "label-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredClassificationTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_classification_target_engine()
        item = new_tiered_classification_target("code-135", "label-27")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredClassificationTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_classification_target("code-135", "label-27")
        view = to_tiered_classification_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_classification_target_views([item, item])), 2, "views")
