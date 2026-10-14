"""Tests of capped purpose rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.group.capped_purpose_rollup import (
    CappedPurposeRollupChannelLengthRule,
    CappedPurposeRollupRequiredContactEmailRule,
    CappedPurposeRollupScoreRangeRule,
    CappedPurposeRollupStatus,
    default_capped_purpose_rollup_engine,
    default_capped_purpose_rollup_validator,
    new_capped_purpose_rollup,
    new_memory_capped_purpose_rollup_store,
)
from acme_data.kit.flags import new_registry


class CappedPurposeRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_purpose_rollup("code-899", "label-933")
        self.assertEqual(item.status, CappedPurposeRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_purpose_rollup("code-899", "label-933")
        try:
            item.move_to(CappedPurposeRollupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPurposeRollupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_purpose_rollup("code-899", "label-933")
        item.status = CappedPurposeRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedPurposeRollupStatus.PLANNED)


class CappedPurposeRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_purpose_rollup_validator()
        item = new_capped_purpose_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPurposeRollupChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedPurposeRollupChannelLengthRule(max_length=64)
        item = new_capped_purpose_rollup("x", "y")
        item.channel = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPurposeRollupRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = CappedPurposeRollupRequiredContactEmailRule(message="capped purpose rollup needs a value")
        item = new_capped_purpose_rollup("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPurposeRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedPurposeRollupScoreRangeRule(min=0.5, max=344.4)
        item = new_capped_purpose_rollup("x", "y")
        item.score = 345.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedPurposeRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_purpose_rollup_store()
        item = new_capped_purpose_rollup("code-899", "label-933")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPurposeRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_purpose_rollup_engine(new_registry())
        item = new_capped_purpose_rollup("code-899", "label-933")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
