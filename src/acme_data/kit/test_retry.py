"""Tests of retry."""

from __future__ import annotations

import unittest

from acme_data.kit.retry import ConstantBackoff, Policy


class RetryTests(unittest.TestCase):
    def test_stops_at_the_first_success(self) -> None:
        policy = Policy(attempts=4, backoff=ConstantBackoff(millis=10))
        try:
            used = policy.run(lambda attempt: attempt == 2)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(used, 3, "attempts")
        self.assertEqual(policy.total_delay(), 40, "total delay")
