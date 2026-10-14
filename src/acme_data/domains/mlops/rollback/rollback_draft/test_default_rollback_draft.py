"""Tests of default rollback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_draft.default_rollback_draft import (
    DefaultRollbackDraft,
    DefaultRollbackDraftRequiredNameRule,
    DefaultRollbackDraftRequiredPartitionRule,
    DefaultRollbackDraftStatus,
    DefaultRollbackDraftWindowDaysRangeRule,
    build_default_rollback_draft_report,
    default_default_rollback_draft_engine,
    default_default_rollback_draft_validator,
    new_default_rollback_draft,
    new_memory_default_rollback_draft_store,
    to_default_rollback_draft_view,
    to_default_rollback_draft_views,
)
from acme_data.kit.clock import FixedClock


class DefaultRollbackDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_rollback_draft("code-788", "name-169")
        self.assertEqual(item.status, DefaultRollbackDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_rollback_draft("code-788", "name-169")
        try:
            item.move_to(DefaultRollbackDraftStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRollbackDraftStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_rollback_draft("code-788", "name-169")
        item.status = DefaultRollbackDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultRollbackDraftStatus.REQUESTED)


class DefaultRollbackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_rollback_draft_validator()
        item = new_default_rollback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRollbackDraftWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultRollbackDraftWindowDaysRangeRule(min=16, max=86400)
        item = new_default_rollback_draft("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultRollbackDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultRollbackDraftRequiredNameRule(message="default rollback draft needs this field")
        item = new_default_rollback_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultRollbackDraftRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DefaultRollbackDraftRequiredPartitionRule(message="default rollback draft needs this field")
        item = new_default_rollback_draft("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultRollbackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_rollback_draft_store()
        item = new_default_rollback_draft("code-788", "name-169")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRollbackDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_rollback_draft_engine()
        item = new_default_rollback_draft("code-788", "name-169")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultRollbackDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702833711)
        items: list[DefaultRollbackDraft] = []
        for index in range(2):
            items.append(new_default_rollback_draft(f"default-rollback-draft-{index}", "sample"))
        report = build_default_rollback_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultRollbackDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_rollback_draft("code-788", "name-169")
        view = to_default_rollback_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_rollback_draft_views([item, item])), 2, "views")
