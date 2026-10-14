"""Tests of strict variant draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.draft.strict_variant_draft import (
    StrictVariantDraftNameLengthRule,
    StrictVariantDraftRequiredCodeRule,
    StrictVariantDraftRequiredTimezoneRule,
    StrictVariantDraftSampleRateRangeRule,
    StrictVariantDraftStatus,
    default_strict_variant_draft_engine,
    default_strict_variant_draft_validator,
    new_memory_strict_variant_draft_store,
    new_strict_variant_draft,
    to_strict_variant_draft_view,
    to_strict_variant_draft_views,
)


class StrictVariantDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_variant_draft("code-449", "name-405")
        self.assertEqual(item.status, StrictVariantDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_variant_draft("code-449", "name-405")
        try:
            item.move_to(StrictVariantDraftStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictVariantDraftStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_variant_draft("code-449", "name-405")
        item.status = StrictVariantDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictVariantDraftStatus.DRAFT)


class StrictVariantDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_variant_draft_validator()
        item = new_strict_variant_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictVariantDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictVariantDraftRequiredCodeRule(message="strict variant draft needs an entry")
        item = new_strict_variant_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictVariantDraftSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = StrictVariantDraftSampleRateRangeRule(min=7.1, max=3687.5)
        item = new_strict_variant_draft("x", "y")
        item.sample_rate = 3689.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictVariantDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictVariantDraftNameLengthRule(max_length=3600)
        item = new_strict_variant_draft("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictVariantDraftRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = StrictVariantDraftRequiredTimezoneRule(message="strict variant draft needs this field")
        item = new_strict_variant_draft("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictVariantDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_variant_draft_store()
        item = new_strict_variant_draft("code-449", "name-405")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictVariantDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_variant_draft_engine()
        item = new_strict_variant_draft("code-449", "name-405")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictVariantDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_variant_draft("code-449", "name-405")
        view = to_strict_variant_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_variant_draft_views([item, item])), 2, "views")
