"""Rolling backfill rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingBackfillRuleStatus(StrEnum):
    """Where a rolling backfill rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingBackfillRule:
    """A rolling backfill rule as the backfill team keeps it."""

    code: str
    name: str
    active: bool
    owner_id: str
    retries: int
    contact_email: str
    status: RollingBackfillRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBackfillRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingBackfillRuleStatus) -> bool:
        match self.status:
            case RollingBackfillRuleStatus.CREATED:
                match next_:
                    case RollingBackfillRuleStatus.PUBLISHED | RollingBackfillRuleStatus.RETIRED:
                        return True
                return False
            case RollingBackfillRuleStatus.VALIDATED:
                match next_:
                    case RollingBackfillRuleStatus.PUBLISHED | RollingBackfillRuleStatus.RETIRED:
                        return True
                return False
            case RollingBackfillRuleStatus.PUBLISHED:
                match next_:
                    case RollingBackfillRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingBackfillRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling backfill rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> RollingBackfillRule:
        return RollingBackfillRule(
            code=self.code,
            name=self.name,
            active=self.active,
            owner_id=self.owner_id,
            retries=self.retries,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_backfill_rule(code: str, name: str) -> RollingBackfillRule:
    """Starts a rolling backfill rule in status created."""
    return RollingBackfillRule(
        code=code,
        name=name,
        active=False,
        owner_id="",
        retries=0,
        contact_email="",
        status=RollingBackfillRuleStatus.CREATED,
    )


class RollingBackfillRuleRule(Protocol):
    """A rule a rolling backfill rule must pass. Check returns its problems, or none."""

    def check(self, item: RollingBackfillRule) -> list[str]: ...


@dataclass
class RollingBackfillRuleRequiredContactEmailRule:
    message: str

    def check(self, item: RollingBackfillRule) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillRuleCodePrefixRule:
    prefix: str

    def check(self, item: RollingBackfillRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingBackfillRuleCodeLengthRule:
    max_length: int

    def check(self, item: RollingBackfillRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBackfillRuleAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: RollingBackfillRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is expired"]
        return []


@dataclass
class RollingBackfillRuleRequiredOwnerIdRule:
    message: str

    def check(self, item: RollingBackfillRule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillRuleValidator:
    """Runs every rule of a rolling backfill rule."""

    rules: list[RollingBackfillRuleRule]

    def validate(self, item: RollingBackfillRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingBackfillRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBackfillRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_backfill_rule_validator() -> RollingBackfillRuleValidator:
    return RollingBackfillRuleValidator(
        rules=[RollingBackfillRuleRequiredContactEmailRule(message="rolling backfill rule needs a value"), RollingBackfillRuleCodePrefixRule(prefix="OPS"), RollingBackfillRuleCodeLengthRule(max_length=255), RollingBackfillRuleAllowedContactEmailRule(allowed=["scheduled"]), RollingBackfillRuleRequiredOwnerIdRule(message="rolling backfill rule needs an entry")],
    )


class RollingBackfillRuleStore(Protocol):
    """Keeps rolling backfill rules by code."""

    def find(self, code: str) -> RollingBackfillRule | None: ...

    def save(self, item: RollingBackfillRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingBackfillRule]: ...


@dataclass
class MemoryRollingBackfillRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingBackfillRule]
    order: list[str]

    def find(self, code: str) -> RollingBackfillRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingBackfillRule) -> None:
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

    def list(self) -> list[RollingBackfillRule]:
        out: list[RollingBackfillRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_backfill_rule_store() -> RollingBackfillRuleStore:
    return MemoryRollingBackfillRuleStore(items={}, order=[])


@dataclass
class CachedRollingBackfillRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingBackfillRuleStore
    entries: dict[str, RollingBackfillRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingBackfillRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingBackfillRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingBackfillRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingBackfillRule]:
        return self.inner.list()


def new_cached_rolling_backfill_rule_store(
    inner: MemoryRollingBackfillRuleStore,
    ttl: int,
    clock: Clock,
) -> RollingBackfillRuleStore:
    return CachedRollingBackfillRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingBackfillRuleQuery:
    """Selects rolling backfill rules. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingBackfillRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingBackfillRule]) -> list[RollingBackfillRule]:
        matched: list[RollingBackfillRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_backfill_rules(
    store: RollingBackfillRuleStore,
    query: RollingBackfillRuleQuery,
) -> list[RollingBackfillRule]:
    return query.apply(store.list())


@dataclass
class RollingBackfillRuleView:
    """How screens and exports show a rolling backfill rule."""

    code_text: str
    name: str
    active_text: str
    owner_id_text: str
    retries: str
    contact_email: str
    status_label: str


def to_rolling_backfill_rule_view(item: RollingBackfillRule) -> RollingBackfillRuleView:
    return RollingBackfillRuleView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 80),
        active_text=f"{item.active}",
        owner_id_text=truncate(item.owner_id, 80),
        retries=str(item.retries),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_backfill_rule_views(items: list[RollingBackfillRule]) -> list[RollingBackfillRuleView]:
    views: list[RollingBackfillRuleView] = []
    for item in items:
        views.append(to_rolling_backfill_rule_view(item))
    return views


def sum_rolling_backfill_rule_view(view: RollingBackfillRuleView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class RollingBackfillRuleWorkflow:
    """Moves rolling backfill rules through their life cycle and keeps a journal of what it did."""

    store: RollingBackfillRuleStore
    validator: RollingBackfillRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling backfill rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingBackfillRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling backfill rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingBackfillRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_rolling_backfill_rule_workflow(
    store: RollingBackfillRuleStore,
    clock: Clock,
) -> RollingBackfillRuleWorkflow:
    return RollingBackfillRuleWorkflow(
        store=store,
        validator=default_rolling_backfill_rule_validator(),
        clock=clock,
        journal=[],
    )


def merge_rolling_backfill_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_backfill_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-backfill-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_backfill_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_backfill_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
