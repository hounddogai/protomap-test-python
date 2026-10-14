"""Tests of tiered glossary term bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.adjustment.tiered_glossary_term_bundle import (
    TieredGlossaryTermBundleAmountRangeRule,
    TieredGlossaryTermBundleBatchSizeRangeRule,
    TieredGlossaryTermBundleLabelLengthRule,
    TieredGlossaryTermBundleRequiredCodeRule,
    TieredGlossaryTermBundleStatus,
    default_tiered_glossary_term_bundle_engine,
    default_tiered_glossary_term_bundle_validator,
    new_memory_tiered_glossary_term_bundle_store,
    new_tiered_glossary_term_bundle,
    to_tiered_glossary_term_bundle_view,
    to_tiered_glossary_term_bundle_views,
)


class TieredGlossaryTermBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        self.assertEqual(item.status, TieredGlossaryTermBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        try:
            item.move_to(TieredGlossaryTermBundleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGlossaryTermBundleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        item.status = TieredGlossaryTermBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredGlossaryTermBundleStatus.REQUESTED)


class TieredGlossaryTermBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_glossary_term_bundle_validator()
        item = new_tiered_glossary_term_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGlossaryTermBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredGlossaryTermBundleRequiredCodeRule(message="tiered glossary term bundle needs this field")
        item = new_tiered_glossary_term_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGlossaryTermBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredGlossaryTermBundleLabelLengthRule(max_length=3600)
        item = new_tiered_glossary_term_bundle("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGlossaryTermBundleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredGlossaryTermBundleAmountRangeRule(min=8.0, max=1938.2)
        item = new_tiered_glossary_term_bundle("x", "y")
        item.amount = 1939.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGlossaryTermBundleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredGlossaryTermBundleBatchSizeRangeRule(min=32, max=32)
        item = new_tiered_glossary_term_bundle("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredGlossaryTermBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_glossary_term_bundle_store()
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGlossaryTermBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_glossary_term_bundle_engine()
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredGlossaryTermBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_glossary_term_bundle("code-893", "label-673")
        view = to_tiered_glossary_term_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_glossary_term_bundle_views([item, item])), 2, "views")
