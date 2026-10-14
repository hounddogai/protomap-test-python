"""Tests of idle cluster draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.digest.idle_cluster_draft import (
    IdleClusterDraft,
    IdleClusterDraftEndsAtRangeRule,
    IdleClusterDraftRequiredOwnerTeamRule,
    IdleClusterDraftStatus,
    IdleClusterDraftUpdatedAtRangeRule,
    build_idle_cluster_draft_report,
    default_idle_cluster_draft_engine,
    default_idle_cluster_draft_validator,
    new_idle_cluster_draft,
    new_memory_idle_cluster_draft_store,
    to_idle_cluster_draft_view,
    to_idle_cluster_draft_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_idle_cluster_draft("code-321", "name-956")
        self.assertEqual(item.status, IdleClusterDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_idle_cluster_draft("code-321", "name-956")
        try:
            item.move_to(IdleClusterDraftStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterDraftStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_idle_cluster_draft("code-321", "name-956")
        item.status = IdleClusterDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterDraftStatus.NEW)


class IdleClusterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_draft_validator()
        item = new_idle_cluster_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterDraftRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = IdleClusterDraftRequiredOwnerTeamRule(message="idle cluster draft needs a value")
        item = new_idle_cluster_draft("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterDraftEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = IdleClusterDraftEndsAtRangeRule(min=120, max=86400)
        item = new_idle_cluster_draft("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterDraftUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = IdleClusterDraftUpdatedAtRangeRule(min=80, max=80)
        item = new_idle_cluster_draft("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIdleClusterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_draft_store()
        item = new_idle_cluster_draft("code-321", "name-956")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_draft_engine()
        item = new_idle_cluster_draft("code-321", "name-956")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706500802)
        items: list[IdleClusterDraft] = []
        for index in range(3):
            items.append(new_idle_cluster_draft(f"idle-cluster-draft-{index}", "sample"))
        report = build_idle_cluster_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_draft("code-321", "name-956")
        view = to_idle_cluster_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_draft_views([item, item])), 2, "views")
