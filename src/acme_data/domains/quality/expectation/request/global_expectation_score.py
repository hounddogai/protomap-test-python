"""Global expectation scores: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalExpectationScoreStatus(StrEnum):
    """Where a global expectation score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalExpectationScore:
    """A global expectation score as the expectation team keeps it."""

    code: str
    label: str
    channel: str
    owner_team: str
    job_id: str
    quantity: int
    status: GlobalExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExpectationScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalExpectationScoreStatus) -> bool:
        match self.status:
            case GlobalExpectationScoreStatus.NEW:
                match next_:
                    case GlobalExpectationScoreStatus.QUEUED | GlobalExpectationScoreStatus.RUNNING:
                        return True
                return False
            case GlobalExpectationScoreStatus.QUEUED:
                return next_ == GlobalExpectationScoreStatus.DONE or next_ == GlobalExpectationScoreStatus.FAILED
            case GlobalExpectationScoreStatus.RUNNING:
                match next_:
                    case GlobalExpectationScoreStatus.FAILED:
                        return True
                return False
            case GlobalExpectationScoreStatus.DONE:
                match next_:
                    case GlobalExpectationScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> GlobalExpectationScore:
        return GlobalExpectationScore(
            code=self.code,
            label=self.label,
            channel=self.channel,
            owner_team=self.owner_team,
            job_id=self.job_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_expectation_score(code: str, label: str) -> GlobalExpectationScore:
    """Starts a global expectation score in status new."""
    return GlobalExpectationScore(
        code=code,
        label=label,
        channel="",
        owner_team="",
        job_id="",
        quantity=0,
        status=GlobalExpectationScoreStatus.NEW,
    )


class GlobalExpectationScoreRule(Protocol):
    """A rule a global expectation score must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExpectationScore) -> list[str]: ...


@dataclass
class GlobalExpectationScoreRequiredLabelRule:
    message: str

    def check(self, item: GlobalExpectationScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationScoreCodeLengthRule:
    max_length: int

    def check(self, item: GlobalExpectationScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExpectationScoreCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExpectationScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExpectationScoreOwnerTeamLengthRule:
    max_length: int

    def check(self, item: GlobalExpectationScore) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExpectationScoreChannelLengthRule:
    max_length: int

    def check(self, item: GlobalExpectationScore) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExpectationScoreRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalExpectationScore) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationScoreValidator:
    """Runs every rule of a global expectation score."""

    rules: list[GlobalExpectationScoreRule]

    def validate(self, item: GlobalExpectationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExpectationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExpectationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_expectation_score_validator() -> GlobalExpectationScoreValidator:
    return GlobalExpectationScoreValidator(
        rules=[GlobalExpectationScoreRequiredLabelRule(message="global expectation score needs an entry"), GlobalExpectationScoreCodeLengthRule(max_length=32), GlobalExpectationScoreCodePrefixRule(prefix="REF"), GlobalExpectationScoreOwnerTeamLengthRule(max_length=120), GlobalExpectationScoreChannelLengthRule(max_length=1000), GlobalExpectationScoreRequiredOwnerTeamRule(message="global expectation score needs a value")],
    )


class GlobalExpectationScoreStore(Protocol):
    """Keeps global expectation scores by code."""

    def find(self, code: str) -> GlobalExpectationScore | None: ...

    def save(self, item: GlobalExpectationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExpectationScore]: ...


@dataclass
class MemoryGlobalExpectationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExpectationScore]
    order: list[str]

    def find(self, code: str) -> GlobalExpectationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExpectationScore) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[GlobalExpectationScore]:
        out: list[GlobalExpectationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_expectation_score_store() -> GlobalExpectationScoreStore:
    return MemoryGlobalExpectationScoreStore(items={}, order=[])


@dataclass
class CachedGlobalExpectationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExpectationScoreStore
    entries: dict[str, GlobalExpectationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExpectationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExpectationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExpectationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExpectationScore]:
        return self.inner.list()


def new_cached_global_expectation_score_store(
    inner: MemoryGlobalExpectationScoreStore,
    ttl: int,
    clock: Clock,
) -> GlobalExpectationScoreStore:
    return CachedGlobalExpectationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExpectationScoreQuery:
    """Selects global expectation scores. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExpectationScore) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExpectationScore]) -> list[GlobalExpectationScore]:
        matched: list[GlobalExpectationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_expectation_scores(
    store: GlobalExpectationScoreStore,
    query: GlobalExpectationScoreQuery,
) -> list[GlobalExpectationScore]:
    return query.apply(store.list())


@dataclass
class GlobalExpectationScoreCoordinator:
    """Moves global expectation scores through their life cycle and keeps a journal of what it did."""

    store: GlobalExpectationScoreStore
    validator: GlobalExpectationScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation score {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExpectationScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExpectationScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_expectation_score_coordinator(
    store: GlobalExpectationScoreStore,
    clock: Clock,
) -> GlobalExpectationScoreCoordinator:
    return GlobalExpectationScoreCoordinator(
        store=store,
        validator=default_global_expectation_score_validator(),
        clock=clock,
        journal=[],
    )


def global_expectation_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_global_expectation_score(score: float) -> str:
    """Names the band a global expectation score score falls in."""
    if score < 34.0:
        return "minimal"
    if score < 69.2:
        return "elevated"
    if score < 87.3:
        return "watch"
    return "critical"


def global_expectation_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_global_expectation_score_code(code: str) -> str:
    """Puts a global expectation score code in its canonical GES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GES-"):
        return clean
    return f"GES-{clean.replace(' ', '-')}"
