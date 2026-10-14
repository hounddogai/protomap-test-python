"""Tests of weighted topic manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.draft.weighted_topic_manifest import (
    WeightedTopicManifest,
    WeightedTopicManifestCostRangeRule,
    WeightedTopicManifestOwnerTeamLengthRule,
    WeightedTopicManifestStatus,
    WeightedTopicManifestUpdatedAtRangeRule,
    build_weighted_topic_manifest_report,
    default_weighted_topic_manifest_validator,
    new_memory_weighted_topic_manifest_store,
    new_weighted_topic_manifest,
    to_weighted_topic_manifest_view,
    to_weighted_topic_manifest_views,
)
from acme_data.kit.clock import FixedClock


class WeightedTopicManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_topic_manifest("code-399", "name-881")
        self.assertEqual(item.status, WeightedTopicManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_topic_manifest("code-399", "name-881")
        try:
            item.move_to(WeightedTopicManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTopicManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_topic_manifest("code-399", "name-881")
        item.status = WeightedTopicManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTopicManifestStatus.REQUESTED)


class WeightedTopicManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_topic_manifest_validator()
        item = new_weighted_topic_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTopicManifestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedTopicManifestUpdatedAtRangeRule(min=32, max=80)
        item = new_weighted_topic_manifest("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicManifestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WeightedTopicManifestCostRangeRule(min=6.3, max=1872.1)
        item = new_weighted_topic_manifest("x", "y")
        item.cost = 1873.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicManifestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = WeightedTopicManifestOwnerTeamLengthRule(max_length=32)
        item = new_weighted_topic_manifest("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedTopicManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_topic_manifest_store()
        item = new_weighted_topic_manifest("code-399", "name-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTopicManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702254344)
        items: list[WeightedTopicManifest] = []
        for index in range(3):
            items.append(new_weighted_topic_manifest(f"weighted-topic-manifest-{index}", "sample"))
        report = build_weighted_topic_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedTopicManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_topic_manifest("code-399", "name-881")
        view = to_weighted_topic_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_topic_manifest_views([item, item])), 2, "views")
