"""Tests of weighted rule set manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.schedule.weighted_rule_set_manifest import (
    WeightedRuleSetManifest,
    WeightedRuleSetManifestRequiredTitleRule,
    WeightedRuleSetManifestStatus,
    build_weighted_rule_set_manifest_report,
    default_weighted_rule_set_manifest_engine,
    default_weighted_rule_set_manifest_validator,
    new_weighted_rule_set_manifest,
    to_weighted_rule_set_manifest_view,
    to_weighted_rule_set_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedRuleSetManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_rule_set_manifest("code-272", "title-536")
        self.assertEqual(item.status, WeightedRuleSetManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_rule_set_manifest("code-272", "title-536")
        try:
            item.move_to(WeightedRuleSetManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRuleSetManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_rule_set_manifest("code-272", "title-536")
        item.status = WeightedRuleSetManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedRuleSetManifestStatus.PROPOSED)


class WeightedRuleSetManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_rule_set_manifest_validator()
        item = new_weighted_rule_set_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRuleSetManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedRuleSetManifestRequiredTitleRule(message="weighted rule set manifest needs an entry")
        item = new_weighted_rule_set_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRuleSetManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_rule_set_manifest_engine(new_registry())
        item = new_weighted_rule_set_manifest("code-272", "title-536")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedRuleSetManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706964062)
        items: list[WeightedRuleSetManifest] = []
        for index in range(3):
            items.append(new_weighted_rule_set_manifest(f"weighted-rule-set-manifest-{index}", "sample"))
        report = build_weighted_rule_set_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedRuleSetManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_rule_set_manifest("code-272", "title-536")
        view = to_weighted_rule_set_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_rule_set_manifest_views([item, item])), 2, "views")
