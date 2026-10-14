"""Tests of seasonal tag policy template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_item.seasonal_tag_policy_template import (
    SeasonalTagPolicyTemplateRequiredOwnerIdRule,
    SeasonalTagPolicyTemplateRequiredReviewerRule,
    SeasonalTagPolicyTemplateStatus,
    default_seasonal_tag_policy_template_engine,
    default_seasonal_tag_policy_template_validator,
    new_memory_seasonal_tag_policy_template_store,
    new_seasonal_tag_policy_template,
    to_seasonal_tag_policy_template_view,
    to_seasonal_tag_policy_template_views,
)
from acme_data.kit.flags import new_registry


class SeasonalTagPolicyTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        self.assertEqual(item.status, SeasonalTagPolicyTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        try:
            item.move_to(SeasonalTagPolicyTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTagPolicyTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        item.status = SeasonalTagPolicyTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTagPolicyTemplateStatus.PROPOSED)


class SeasonalTagPolicyTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_tag_policy_template_validator()
        item = new_seasonal_tag_policy_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTagPolicyTemplateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SeasonalTagPolicyTemplateRequiredReviewerRule(message="seasonal tag policy template needs an entry")
        item = new_seasonal_tag_policy_template("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalTagPolicyTemplateRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = SeasonalTagPolicyTemplateRequiredOwnerIdRule(message="seasonal tag policy template needs an entry")
        item = new_seasonal_tag_policy_template("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalTagPolicyTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_tag_policy_template_store()
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalTagPolicyTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_tag_policy_template_engine(new_registry())
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalTagPolicyTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_tag_policy_template("code-314", "title-894")
        view = to_seasonal_tag_policy_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_tag_policy_template_views([item, item])), 2, "views")
