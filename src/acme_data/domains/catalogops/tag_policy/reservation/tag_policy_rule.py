"""Tag policy rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TagPolicyRuleStatus(StrEnum):
    """Where a tag policy rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TagPolicyRule:
    """One tag policy rule, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    pinned: bool
    null_ratio: float
    status: TagPolicyRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyRuleStatus) -> bool:
        match self.status:
            case TagPolicyRuleStatus.CREATED:
                return next_ == TagPolicyRuleStatus.VALIDATED
            case TagPolicyRuleStatus.VALIDATED:
                return next_ == TagPolicyRuleStatus.PUBLISHED or next_ == TagPolicyRuleStatus.RETIRED
            case TagPolicyRuleStatus.PUBLISHED:
                return next_ == TagPolicyRuleStatus.RETIRED
        return False

    def move_to(self, next_: TagPolicyRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tag policy rule'} {self.code}"

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.retries), 2)

    def copy(self) -> TagPolicyRule:
        return TagPolicyRule(
            code=self.code,
            name=self.name,
            retries=self.retries,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_rule(code: str, name: str) -> TagPolicyRule:
    """Starts a tag policy rule in status created."""
    return TagPolicyRule(
        code=code,
        name=name,
        retries=0,
        pinned=False,
        null_ratio=0.0,
        status=TagPolicyRuleStatus.CREATED,
    )


class TagPolicyRuleRule(Protocol):
    """A rule a tag policy rule must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyRule) -> list[str]: ...


@dataclass
class TagPolicyRuleNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyRuleRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyRuleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyRule) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyRuleValidator:
    """Runs every rule of a tag policy rule."""

    rules: list[TagPolicyRuleRule]

    def validate(self, item: TagPolicyRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_rule_validator() -> TagPolicyRuleValidator:
    return TagPolicyRuleValidator(
        rules=[TagPolicyRuleNameLengthRule(max_length=16), TagPolicyRuleRequiredCodeRule(message="tag policy rule needs this field"), TagPolicyRuleNullRatioRangeRule(min=2.7, max=1046.3)],
    )


class TagPolicyRuleStore(Protocol):
    """Keeps tag policy rules by code."""

    def find(self, code: str) -> TagPolicyRule | None: ...

    def save(self, item: TagPolicyRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyRule]: ...


@dataclass
class MemoryTagPolicyRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyRule]
    order: list[str]

    def find(self, code: str) -> TagPolicyRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyRule) -> None:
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

    def list(self) -> list[TagPolicyRule]:
        out: list[TagPolicyRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_rule_store() -> TagPolicyRuleStore:
    return MemoryTagPolicyRuleStore(items={}, order=[])


@dataclass
class CachedTagPolicyRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyRuleStore
    entries: dict[str, TagPolicyRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyRule]:
        return self.inner.list()


def new_cached_tag_policy_rule_store(inner: MemoryTagPolicyRuleStore, ttl: int, clock: Clock) -> TagPolicyRuleStore:
    return CachedTagPolicyRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyRuleQuery:
    """Selects tag policy rules. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyRule]) -> list[TagPolicyRule]:
        matched: list[TagPolicyRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_rules(store: TagPolicyRuleStore, query: TagPolicyRuleQuery) -> list[TagPolicyRule]:
    return query.apply(store.list())


class TagPolicyRuleFactor(Protocol):
    """One step of the tag policy rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyRule, value: float) -> float: ...


@dataclass
class NameTagPolicyRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TagPolicyRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTagPolicyRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTagPolicyRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyRuleEngine:
    """Runs the tag policy rule steps in order and keeps a trace of each."""

    steps: list[TagPolicyRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyRule) -> float:
        current = item.effective_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_rule_engine() -> TagPolicyRuleEngine:
    return TagPolicyRuleEngine(
        steps=[NameTagPolicyRuleAdjuster(factors={"west": 1.04}), CapTagPolicyRuleAdjuster(cap=20327.0), MinimumTagPolicyRuleAdjuster(minimum=16.8)],
        trace=[],
        floor=0.9,
        ceiling=8170.8,
    )


@dataclass
class TagPolicyRuleCoordinator:
    """Moves tag policy rules through their life cycle and keeps a journal of what it did."""

    store: TagPolicyRuleStore
    validator: TagPolicyRuleValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_tag_policy_rule_coordinator(store: TagPolicyRuleStore, clock: Clock) -> TagPolicyRuleCoordinator:
    return TagPolicyRuleCoordinator(
        store=store,
        validator=default_tag_policy_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_rule_engine(),
    )


def probe_tag_policy_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tag_policy_rule_code(code: str) -> str:
    """Puts a tag policy rule code in its canonical TPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPR-"):
        return clean
    return f"TPR-{clean.replace(' ', '-')}"
