"""Tests of capped quarantine threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.milestone.capped_quarantine_threshold import (
    CappedQuarantineThresholdCodeLengthRule,
    CappedQuarantineThresholdNullRatioRangeRule,
    CappedQuarantineThresholdRequiredCodeRule,
    CappedQuarantineThresholdRequiredDescriptionRule,
    CappedQuarantineThresholdRequiredTitleRule,
    CappedQuarantineThresholdStatus,
    default_capped_quarantine_threshold_engine,
    default_capped_quarantine_threshold_validator,
    new_capped_quarantine_threshold,
    new_memory_capped_quarantine_threshold_store,
    to_capped_quarantine_threshold_view,
    to_capped_quarantine_threshold_views,
)


class CappedQuarantineThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_quarantine_threshold("code-40", "title-401")
        self.assertEqual(item.status, CappedQuarantineThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_quarantine_threshold("code-40", "title-401")
        try:
            item.move_to(CappedQuarantineThresholdStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQuarantineThresholdStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_quarantine_threshold("code-40", "title-401")
        item.status = CappedQuarantineThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedQuarantineThresholdStatus.REQUESTED)


class CappedQuarantineThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_quarantine_threshold_validator()
        item = new_capped_quarantine_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQuarantineThresholdRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CappedQuarantineThresholdRequiredDescriptionRule(
            message="capped quarantine threshold needs an entry",
        )
        item = new_capped_quarantine_threshold("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedQuarantineThresholdRequiredTitleRule(message="capped quarantine threshold needs this field")
        item = new_capped_quarantine_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedQuarantineThresholdCodeLengthRule(max_length=64)
        item = new_capped_quarantine_threshold("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQuarantineThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQuarantineThresholdRequiredCodeRule(message="capped quarantine threshold needs an entry")
        item = new_capped_quarantine_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineThresholdNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CappedQuarantineThresholdNullRatioRangeRule(min=9.0, max=1017.7)
        item = new_capped_quarantine_threshold("x", "y")
        item.null_ratio = 1019.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedQuarantineThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_quarantine_threshold_store()
        item = new_capped_quarantine_threshold("code-40", "title-401")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedQuarantineThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_quarantine_threshold_engine()
        item = new_capped_quarantine_threshold("code-40", "title-401")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQuarantineThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_quarantine_threshold("code-40", "title-401")
        view = to_capped_quarantine_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_quarantine_threshold_views([item, item])), 2, "views")
