"""Tests of rule set summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.profile.rule_set_summary import (
    RuleSetSummaryStatus,
    new_memory_rule_set_summary_store,
    new_rule_set_summary,
)


class RuleSetSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rule_set_summary("code-190", "label-931")
        self.assertEqual(item.status, RuleSetSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_rule_set_summary("code-190", "label-931")
        try:
            item.move_to(RuleSetSummaryStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetSummaryStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rule_set_summary("code-190", "label-931")
        item.status = RuleSetSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RuleSetSummaryStatus.PROPOSED)


class MemoryRuleSetSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_summary_store()
        item = new_rule_set_summary("code-190", "label-931")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
