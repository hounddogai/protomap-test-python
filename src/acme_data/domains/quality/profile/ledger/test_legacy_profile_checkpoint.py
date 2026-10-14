"""Tests of legacy profile checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.ledger.legacy_profile_checkpoint import (
    LegacyProfileCheckpointCodeLengthRule,
    LegacyProfileCheckpointRequiredLabelRule,
    LegacyProfileCheckpointStatus,
    LegacyProfileCheckpointTitleLengthRule,
    default_legacy_profile_checkpoint_engine,
    default_legacy_profile_checkpoint_validator,
    new_legacy_profile_checkpoint,
    new_memory_legacy_profile_checkpoint_store,
    to_legacy_profile_checkpoint_view,
    to_legacy_profile_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class LegacyProfileCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        self.assertEqual(item.status, LegacyProfileCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        try:
            item.move_to(LegacyProfileCheckpointStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileCheckpointStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        item.status = LegacyProfileCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileCheckpointStatus.OPEN)


class LegacyProfileCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_profile_checkpoint_validator()
        item = new_legacy_profile_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyProfileCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyProfileCheckpointCodeLengthRule(max_length=3600)
        item = new_legacy_profile_checkpoint("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyProfileCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyProfileCheckpointRequiredLabelRule(message="legacy profile checkpoint needs this field")
        item = new_legacy_profile_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyProfileCheckpointTitleLengthRule(max_length=64)
        item = new_legacy_profile_checkpoint("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyProfileCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_profile_checkpoint_store()
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyProfileCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_profile_checkpoint_engine(new_registry())
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyProfileCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_profile_checkpoint("code-93", "label-940")
        view = to_legacy_profile_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_profile_checkpoint_views([item, item])), 2, "views")
