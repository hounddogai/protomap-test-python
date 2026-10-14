"""Feature flags with rollout strategies."""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Protocol


class Strategy(Protocol):
    """Strategy decides whether a flag is on for a subject."""

    def allows(self, subject: str) -> bool: ...


@dataclass
class PercentStrategy:
    rollout: int
    salt: str

    def allows(self, subject: str) -> bool:
        bucket = zlib.crc32((self.salt + subject).encode()) % 100
        return bucket < self.rollout


@dataclass
class AllowListStrategy:
    subjects: list[str]

    def allows(self, subject: str) -> bool:
        return subject in self.subjects


@dataclass
class PrefixStrategy:
    prefix: str

    def allows(self, subject: str) -> bool:
        return subject.startswith(self.prefix)


@dataclass
class AllOf:
    parts: list[Strategy]

    def allows(self, subject: str) -> bool:
        for part in self.parts:
            if not part.allows(subject):
                return False
        return True


@dataclass
class AnyOf:
    parts: list[Strategy]

    def allows(self, subject: str) -> bool:
        for part in self.parts:
            if part.allows(subject):
                return True
        return False


@dataclass
class Flag:
    name: str
    enabled: bool
    strategy: Strategy


@dataclass
class Registry:
    """Registry holds the flags of a process by name."""

    flags: dict[str, Flag]

    def register(self, flag: Flag) -> None:
        self.flags[flag.name] = flag

    def enabled(self, name: str, subject: str) -> bool:
        found = self.flags.get(name)
        if found is None:
            return False
        if not found.enabled:
            return False
        return found.strategy.allows(subject)

    def names(self) -> list[str]:
        return sorted(self.flags)


def new_registry() -> Registry:
    return Registry(flags={})
