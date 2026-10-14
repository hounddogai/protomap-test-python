"""Global rule set targets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalRuleSetTargetStatus(StrEnum):
    """Where a global rule set target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalRuleSetTarget:
    """The record of a global rule set target and its current status."""

    code: str
    name: str
    retries: int
    minimum: float
    dataset_id: str
    timezone: str
    status: GlobalRuleSetTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetTargetStatus) -> bool:
        match self.status:
            case GlobalRuleSetTargetStatus.CREATED:
                return next_ == GlobalRuleSetTargetStatus.VALIDATED or next_ == GlobalRuleSetTargetStatus.PUBLISHED
            case GlobalRuleSetTargetStatus.VALIDATED:
                match next_:
                    case GlobalRuleSetTargetStatus.PUBLISHED:
                        return True
                return False
            case GlobalRuleSetTargetStatus.PUBLISHED:
                return next_ == GlobalRuleSetTargetStatus.RETIRED
        return False

    def move_to(self, next_: GlobalRuleSetTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global rule set target'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.retries) + self.minimum, 2)

    def copy(self) -> GlobalRuleSetTarget:
        return GlobalRuleSetTarget(
            code=self.code,
            name=self.name,
            retries=self.retries,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_rule_set_target(code: str, name: str) -> GlobalRuleSetTarget:
    """Starts a global rule set target in status created."""
    return GlobalRuleSetTarget(
        code=code,
        name=name,
        retries=0,
        minimum=0.0,
        dataset_id="",
        timezone="",
        status=GlobalRuleSetTargetStatus.CREATED,
    )


class GlobalRuleSetTargetRule(Protocol):
    """A rule a global rule set target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetTarget) -> list[str]: ...


@dataclass
class GlobalRuleSetTargetRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetTargetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetTargetNameLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetTargetCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRuleSetTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRuleSetTargetValidator:
    """Runs every rule of a global rule set target."""

    rules: list[GlobalRuleSetTargetRule]

    def validate(self, item: GlobalRuleSetTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRuleSetTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_target_validator() -> GlobalRuleSetTargetValidator:
    return GlobalRuleSetTargetValidator(
        rules=[GlobalRuleSetTargetRequiredTimezoneRule(message="global rule set target needs an entry"), GlobalRuleSetTargetDatasetIdLengthRule(max_length=120), GlobalRuleSetTargetRequiredDatasetIdRule(message="global rule set target needs this field"), GlobalRuleSetTargetCodeLengthRule(max_length=3600), GlobalRuleSetTargetNameLengthRule(max_length=80), GlobalRuleSetTargetCodePrefixRule(prefix="ACM")],
    )


class GlobalRuleSetTargetStore(Protocol):
    """Keeps global rule set targets by code."""

    def find(self, code: str) -> GlobalRuleSetTarget | None: ...

    def save(self, item: GlobalRuleSetTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetTarget]: ...


@dataclass
class MemoryGlobalRuleSetTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetTarget]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetTarget) -> None:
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

    def list(self) -> list[GlobalRuleSetTarget]:
        out: list[GlobalRuleSetTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_target_store() -> GlobalRuleSetTargetStore:
    return MemoryGlobalRuleSetTargetStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetTargetStore
    entries: dict[str, GlobalRuleSetTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetTarget]:
        return self.inner.list()


def new_cached_global_rule_set_target_store(
    inner: MemoryGlobalRuleSetTargetStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetTargetStore:
    return CachedGlobalRuleSetTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetTargetQuery:
    """Selects global rule set targets. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetTarget]) -> list[GlobalRuleSetTarget]:
        matched: list[GlobalRuleSetTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_targets(
    store: GlobalRuleSetTargetStore,
    query: GlobalRuleSetTargetQuery,
) -> list[GlobalRuleSetTarget]:
    return query.apply(store.list())


@dataclass
class GlobalRuleSetTargetService:
    """Moves global rule set targets through their life cycle and keeps a journal of what it did."""

    store: GlobalRuleSetTargetStore
    validator: GlobalRuleSetTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set target {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRuleSetTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRuleSetTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_global_rule_set_target_service(store: GlobalRuleSetTargetStore, clock: Clock) -> GlobalRuleSetTargetService:
    return GlobalRuleSetTargetService(
        store=store,
        validator=default_global_rule_set_target_validator(),
        clock=clock,
        journal=[],
    )


def global_rule_set_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_global_rule_set_target_code(code: str) -> str:
    """Puts a global rule set target code in its canonical GRST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRST-"):
        return clean
    return f"GRST-{clean.replace(' ', '-')}"
