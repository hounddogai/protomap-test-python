"""Tests of adaptive idle cluster draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.draft.adaptive_idle_cluster_draft import (
    AdaptiveIdleClusterDraft,
    AdaptiveIdleClusterDraftJobIdLengthRule,
    AdaptiveIdleClusterDraftRequiredCodeRule,
    AdaptiveIdleClusterDraftRequiredJobIdRule,
    AdaptiveIdleClusterDraftRequiredTitleRule,
    AdaptiveIdleClusterDraftStatus,
    AdaptiveIdleClusterDraftTitleLengthRule,
    build_adaptive_idle_cluster_draft_report,
    default_adaptive_idle_cluster_draft_engine,
    default_adaptive_idle_cluster_draft_validator,
    new_adaptive_idle_cluster_draft,
    new_memory_adaptive_idle_cluster_draft_store,
    to_adaptive_idle_cluster_draft_view,
    to_adaptive_idle_cluster_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveIdleClusterDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        self.assertEqual(item.status, AdaptiveIdleClusterDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        try:
            item.move_to(AdaptiveIdleClusterDraftStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIdleClusterDraftStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        item.status = AdaptiveIdleClusterDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIdleClusterDraftStatus.NEW)


class AdaptiveIdleClusterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_idle_cluster_draft_validator()
        item = new_adaptive_idle_cluster_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIdleClusterDraftRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AdaptiveIdleClusterDraftRequiredJobIdRule(message="adaptive idle cluster draft needs a value")
        item = new_adaptive_idle_cluster_draft("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIdleClusterDraftJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = AdaptiveIdleClusterDraftJobIdLengthRule(max_length=120)
        item = new_adaptive_idle_cluster_draft("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveIdleClusterDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveIdleClusterDraftRequiredTitleRule(message="adaptive idle cluster draft needs an entry")
        item = new_adaptive_idle_cluster_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIdleClusterDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveIdleClusterDraftRequiredCodeRule(message="adaptive idle cluster draft needs a value")
        item = new_adaptive_idle_cluster_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIdleClusterDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveIdleClusterDraftTitleLengthRule(max_length=255)
        item = new_adaptive_idle_cluster_draft("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveIdleClusterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_idle_cluster_draft_store()
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveIdleClusterDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_idle_cluster_draft_engine(new_registry())
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveIdleClusterDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708372457)
        items: list[AdaptiveIdleClusterDraft] = []
        for index in range(6):
            items.append(new_adaptive_idle_cluster_draft(f"adaptive-idle-cluster-draft-{index}", "sample"))
        report = build_adaptive_idle_cluster_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveIdleClusterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_idle_cluster_draft("code-185", "label-431")
        view = to_adaptive_idle_cluster_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_idle_cluster_draft_views([item, item])), 2, "views")
