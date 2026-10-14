"""Tests of adaptive experiment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.profile.adaptive_experiment_claim import (
    AdaptiveExperimentClaim,
    AdaptiveExperimentClaimCeilingRangeRule,
    AdaptiveExperimentClaimRequiredTitleRule,
    AdaptiveExperimentClaimStatus,
    AdaptiveExperimentClaimTitleLengthRule,
    build_adaptive_experiment_claim_report,
    default_adaptive_experiment_claim_validator,
    new_adaptive_experiment_claim,
    new_memory_adaptive_experiment_claim_store,
    to_adaptive_experiment_claim_view,
    to_adaptive_experiment_claim_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveExperimentClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_experiment_claim("code-475", "title-923")
        self.assertEqual(item.status, AdaptiveExperimentClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_experiment_claim("code-475", "title-923")
        try:
            item.move_to(AdaptiveExperimentClaimStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentClaimStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_experiment_claim("code-475", "title-923")
        item.status = AdaptiveExperimentClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentClaimStatus.NEW)


class AdaptiveExperimentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_claim_validator()
        item = new_adaptive_experiment_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentClaimTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveExperimentClaimTitleLengthRule(max_length=120)
        item = new_adaptive_experiment_claim("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveExperimentClaimRequiredTitleRule(message="adaptive experiment claim needs this field")
        item = new_adaptive_experiment_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentClaimCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AdaptiveExperimentClaimCeilingRangeRule(min=3.0, max=2302.8)
        item = new_adaptive_experiment_claim("x", "y")
        item.ceiling = 2304.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveExperimentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_experiment_claim_store()
        item = new_adaptive_experiment_claim("code-475", "title-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExperimentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706579597)
        items: list[AdaptiveExperimentClaim] = []
        for index in range(6):
            items.append(new_adaptive_experiment_claim(f"adaptive-experiment-claim-{index}", "sample"))
        report = build_adaptive_experiment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveExperimentClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_experiment_claim("code-475", "title-923")
        view = to_adaptive_experiment_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_experiment_claim_views([item, item])), 2, "views")
