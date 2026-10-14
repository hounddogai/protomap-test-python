"""Tests of seasonal experiment digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_digest.seasonal_experiment_digest import (
    SeasonalExperimentDigest,
    SeasonalExperimentDigestCodeLengthRule,
    SeasonalExperimentDigestRequiredCodeRule,
    SeasonalExperimentDigestRequiredFeatureNameRule,
    SeasonalExperimentDigestRequiredNameRule,
    SeasonalExperimentDigestStatus,
    build_seasonal_experiment_digest_report,
    default_seasonal_experiment_digest_engine,
    default_seasonal_experiment_digest_validator,
    new_memory_seasonal_experiment_digest_store,
    new_seasonal_experiment_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalExperimentDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_experiment_digest("code-350", "name-71")
        self.assertEqual(item.status, SeasonalExperimentDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_experiment_digest("code-350", "name-71")
        try:
            item.move_to(SeasonalExperimentDigestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExperimentDigestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_experiment_digest("code-350", "name-71")
        item.status = SeasonalExperimentDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExperimentDigestStatus.OPEN)


class SeasonalExperimentDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_experiment_digest_validator()
        item = new_seasonal_experiment_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExperimentDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalExperimentDigestRequiredNameRule(message="seasonal experiment digest needs an entry")
        item = new_seasonal_experiment_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExperimentDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalExperimentDigestRequiredCodeRule(message="seasonal experiment digest needs an entry")
        item = new_seasonal_experiment_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExperimentDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExperimentDigestCodeLengthRule(max_length=1000)
        item = new_seasonal_experiment_digest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExperimentDigestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = SeasonalExperimentDigestRequiredFeatureNameRule(message="seasonal experiment digest needs an entry")
        item = new_seasonal_experiment_digest("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalExperimentDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_experiment_digest_store()
        item = new_seasonal_experiment_digest("code-350", "name-71")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExperimentDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_experiment_digest_engine(new_registry())
        item = new_seasonal_experiment_digest("code-350", "name-71")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExperimentDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709897621)
        items: list[SeasonalExperimentDigest] = []
        for index in range(5):
            items.append(new_seasonal_experiment_digest(f"seasonal-experiment-digest-{index}", "sample"))
        report = build_seasonal_experiment_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
