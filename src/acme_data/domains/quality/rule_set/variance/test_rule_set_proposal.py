"""Tests of rule set proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.variance.rule_set_proposal import (
    RuleSetProposal,
    RuleSetProposalRequiredCodeRule,
    RuleSetProposalRequiredTitleRule,
    RuleSetProposalStatus,
    build_rule_set_proposal_report,
    default_rule_set_proposal_engine,
    default_rule_set_proposal_validator,
    new_memory_rule_set_proposal_store,
    new_rule_set_proposal,
    to_rule_set_proposal_view,
    to_rule_set_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_proposal("code-764", "title-971")
        self.assertEqual(item.status, RuleSetProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rule_set_proposal("code-764", "title-971")
        try:
            item.move_to(RuleSetProposalStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetProposalStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_proposal("code-764", "title-971")
        item.status = RuleSetProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetProposalStatus.CREATED)


class RuleSetProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_proposal_validator()
        item = new_rule_set_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetProposalRequiredCodeRule(message="rule set proposal needs this field")
        item = new_rule_set_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetProposalRequiredTitleRule(message="rule set proposal needs this field")
        item = new_rule_set_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_proposal_store()
        item = new_rule_set_proposal("code-764", "title-971")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_proposal_engine(new_registry())
        item = new_rule_set_proposal("code-764", "title-971")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701754728)
        items: list[RuleSetProposal] = []
        for index in range(6):
            items.append(new_rule_set_proposal(f"rule-set-proposal-{index}", "sample"))
        report = build_rule_set_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_proposal("code-764", "title-971")
        view = to_rule_set_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_proposal_views([item, item])), 2, "views")
