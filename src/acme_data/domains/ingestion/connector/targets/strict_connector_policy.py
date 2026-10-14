"""Strict connector policies: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConnectorPolicyStatus(StrEnum):
    """Where a strict connector policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictConnectorPolicy:
    """The record of a strict connector policy and its current status."""

    code: str
    name: str
    revision: int
    title: str
    null_ratio: float
    status: StrictConnectorPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConnectorPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictConnectorPolicyStatus) -> bool:
        match self.status:
            case StrictConnectorPolicyStatus.PROPOSED:
                return next_ == StrictConnectorPolicyStatus.REJECTED
            case StrictConnectorPolicyStatus.APPROVED:
                return next_ == StrictConnectorPolicyStatus.REJECTED
            case StrictConnectorPolicyStatus.REJECTED:
                match next_:
                    case StrictConnectorPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConnectorPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict connector policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'strict connector policy'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> StrictConnectorPolicy:
        return StrictConnectorPolicy(
            code=self.code,
            name=self.name,
            revision=self.revision,
            title=self.title,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_connector_policy(code: str, name: str) -> StrictConnectorPolicy:
    """Starts a strict connector policy in status proposed."""
    return StrictConnectorPolicy(
        code=code,
        name=name,
        revision=0,
        title="",
        null_ratio=0.0,
        status=StrictConnectorPolicyStatus.PROPOSED,
    )


class StrictConnectorPolicyRule(Protocol):
    """A rule a strict connector policy must pass. Check returns its problems, or none."""

    def check(self, item: StrictConnectorPolicy) -> list[str]: ...


@dataclass
class StrictConnectorPolicyCodePrefixRule:
    prefix: str

    def check(self, item: StrictConnectorPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictConnectorPolicyNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictConnectorPolicy) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictConnectorPolicyNameLengthRule:
    max_length: int

    def check(self, item: StrictConnectorPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConnectorPolicyValidator:
    """Runs every rule of a strict connector policy."""

    rules: list[StrictConnectorPolicyRule]

    def validate(self, item: StrictConnectorPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConnectorPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConnectorPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_connector_policy_validator() -> StrictConnectorPolicyValidator:
    return StrictConnectorPolicyValidator(
        rules=[StrictConnectorPolicyCodePrefixRule(prefix="Q"), StrictConnectorPolicyNullRatioRangeRule(min=2.4, max=1205.6), StrictConnectorPolicyNameLengthRule(max_length=1000)],
    )


class StrictConnectorPolicyStore(Protocol):
    """Keeps strict connector policies by code."""

    def find(self, code: str) -> StrictConnectorPolicy | None: ...

    def save(self, item: StrictConnectorPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConnectorPolicy]: ...


@dataclass
class MemoryStrictConnectorPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConnectorPolicy]
    order: list[str]

    def find(self, code: str) -> StrictConnectorPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConnectorPolicy) -> None:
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

    def list(self) -> list[StrictConnectorPolicy]:
        out: list[StrictConnectorPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_connector_policy_store() -> StrictConnectorPolicyStore:
    return MemoryStrictConnectorPolicyStore(items={}, order=[])


@dataclass
class CachedStrictConnectorPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConnectorPolicyStore
    entries: dict[str, StrictConnectorPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConnectorPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConnectorPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConnectorPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConnectorPolicy]:
        return self.inner.list()


def new_cached_strict_connector_policy_store(
    inner: MemoryStrictConnectorPolicyStore,
    ttl: int,
    clock: Clock,
) -> StrictConnectorPolicyStore:
    return CachedStrictConnectorPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConnectorPolicyQuery:
    """Selects strict connector policies. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConnectorPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConnectorPolicy]) -> list[StrictConnectorPolicy]:
        matched: list[StrictConnectorPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_connector_policies(
    store: StrictConnectorPolicyStore,
    query: StrictConnectorPolicyQuery,
) -> list[StrictConnectorPolicy]:
    return query.apply(store.list())


@dataclass
class StrictConnectorPolicyView:
    """How screens and exports show a strict connector policy."""

    code: str
    name: str
    revision: str
    title: str
    null_ratio_text: str
    status_label: str


def to_strict_connector_policy_view(item: StrictConnectorPolicy) -> StrictConnectorPolicyView:
    return StrictConnectorPolicyView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 120),
        revision=str(item.revision),
        title=item.title,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_connector_policy_views(items: list[StrictConnectorPolicy]) -> list[StrictConnectorPolicyView]:
    views: list[StrictConnectorPolicyView] = []
    for item in items:
        views.append(to_strict_connector_policy_view(item))
    return views


def sum_strict_connector_policy_view(view: StrictConnectorPolicyView) -> float:
    parsed_revision = int(view.revision)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_revision) + parsed_null_ratio


@dataclass
class StrictConnectorPolicyReport:
    """Totals of strict connector policies by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_strict_connector_policy_report(
    title: str,
    items: list[StrictConnectorPolicy],
    clock: Clock,
) -> StrictConnectorPolicyReport:
    groups: dict[str, list[StrictConnectorPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConnectorPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StrictConnectorPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConnectorPolicyWorkflow:
    """Moves strict connector policies through their life cycle and keeps a journal of what it did."""

    store: StrictConnectorPolicyStore
    validator: StrictConnectorPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConnectorPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConnectorPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_strict_connector_policy_workflow(
    store: StrictConnectorPolicyStore,
    clock: Clock,
) -> StrictConnectorPolicyWorkflow:
    return StrictConnectorPolicyWorkflow(
        store=store,
        validator=default_strict_connector_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_strict_connector_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-connector-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_connector_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_connector_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_connector_policy_code(code: str) -> str:
    """Puts a strict connector policy code in its canonical SCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCP-"):
        return clean
    return f"SCP-{clean.replace(' ', '-')}"
