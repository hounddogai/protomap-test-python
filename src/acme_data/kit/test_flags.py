"""Tests of flags."""

from __future__ import annotations

import unittest

from acme_data.kit.flags import AllowListStrategy, Flag, new_registry


class FlagsTests(unittest.TestCase):
    def test_honors_allow_lists(self) -> None:
        registry = new_registry()
        registry.register(Flag(name="beta", enabled=True, strategy=AllowListStrategy(subjects=["tenant-a"])))
        self.assertTrue(registry.enabled("beta", "tenant-a"), "tenant-a")
        self.assertTrue(not registry.enabled("beta", "tenant-b"), "tenant-b")
        self.assertTrue(not registry.enabled("missing", "tenant-a"), "missing flag")
