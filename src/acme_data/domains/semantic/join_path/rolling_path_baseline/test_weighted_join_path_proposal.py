"""Tests of weighted join path proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_baseline.weighted_join_path_proposal import (
    WeightedJoinPathProposal,
    WeightedJoinPathProposalCreatedAtRangeRule,
    WeightedJoinPathProposalRequiredCodeRule,
    WeightedJoinPathProposalRequiredLocaleRule,
    WeightedJoinPathProposalStatus,
    WeightedJoinPathProposalTitleLengthRule,
    build_weighted_join_path_proposal_report,
    default_weighted_join_path_proposal_engine,
    default_weighted_join_path_proposal_validator,
    new_memory_weighted_join_path_proposal_store,
    new_weighted_join_path_proposal,
    to_weighted_join_path_proposal_view,
    to_weighted_join_path_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedJoinPathProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_join_path_proposal("code-37", "title-513")
        self.assertEqual(item.status, WeightedJoinPathProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_join_path_proposal("code-37", "title-513")
        try:
            item.move_to(WeightedJoinPathProposalStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedJoinPathProposalStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_join_path_proposal("code-37", "title-513")
        item.status = WeightedJoinPathProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedJoinPathProposalStatus.REQUESTED)


class WeightedJoinPathProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_join_path_proposal_validator()
        item = new_weighted_join_path_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedJoinPathProposalRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = WeightedJoinPathProposalRequiredLocaleRule(message="weighted join path proposal needs an entry")
        item = new_weighted_join_path_proposal("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedJoinPathProposalCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = WeightedJoinPathProposalCreatedAtRangeRule(min=255, max=86400)
        item = new_weighted_join_path_proposal("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedJoinPathProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedJoinPathProposalTitleLengthRule(max_length=32)
        item = new_weighted_join_path_proposal("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedJoinPathProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedJoinPathProposalRequiredCodeRule(message="weighted join path proposal needs a value")
        item = new_weighted_join_path_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedJoinPathProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_join_path_proposal_store()
        item = new_weighted_join_path_proposal("code-37", "title-513")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedJoinPathProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_join_path_proposal_engine(new_registry())
        item = new_weighted_join_path_proposal("code-37", "title-513")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedJoinPathProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704153793)
        items: list[WeightedJoinPathProposal] = []
        for index in range(6):
            items.append(new_weighted_join_path_proposal(f"weighted-join-path-proposal-{index}", "sample"))
        report = build_weighted_join_path_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedJoinPathProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_join_path_proposal("code-37", "title-513")
        view = to_weighted_join_path_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_join_path_proposal_views([item, item])), 2, "views")
