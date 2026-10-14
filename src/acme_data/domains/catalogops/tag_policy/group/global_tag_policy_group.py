"""Global tag policy groups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalTagPolicyGroupStatus(StrEnum):
    """Where a global tag policy group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalTagPolicyGroup:
    """A global tag policy group as the tag policy team keeps it."""

    code: str
    name: str
    ceiling: float
    row_count: int
    owner_id: str
    category: str
    status: GlobalTagPolicyGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyGroupStatus) -> bool:
        match self.status:
            case GlobalTagPolicyGroupStatus.REQUESTED:
                return next_ == GlobalTagPolicyGroupStatus.REVOKED
            case GlobalTagPolicyGroupStatus.GRANTED:
                match next_:
                    case GlobalTagPolicyGroupStatus.REVOKED | GlobalTagPolicyGroupStatus.EXPIRED:
                        return True
                return False
            case GlobalTagPolicyGroupStatus.REVOKED:
                match next_:
                    case GlobalTagPolicyGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTagPolicyGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global tag policy group'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling - float(self.row_count), 2)

    def copy(self) -> GlobalTagPolicyGroup:
        return GlobalTagPolicyGroup(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            row_count=self.row_count,
            owner_id=self.owner_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_tag_policy_group(code: str, name: str) -> GlobalTagPolicyGroup:
    """Starts a global tag policy group in status requested."""
    return GlobalTagPolicyGroup(
        code=code,
        name=name,
        ceiling=0.0,
        row_count=0,
        owner_id="",
        category="",
        status=GlobalTagPolicyGroupStatus.REQUESTED,
    )


class GlobalTagPolicyGroupRule(Protocol):
    """A rule a global tag policy group must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyGroup) -> list[str]: ...


@dataclass
class GlobalTagPolicyGroupCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalTagPolicyGroup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTagPolicyGroupRequiredNameRule:
    message: str

    def check(self, item: GlobalTagPolicyGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyGroupAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: GlobalTagPolicyGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is out of range"]
        return []


@dataclass
class GlobalTagPolicyGroupValidator:
    """Runs every rule of a global tag policy group."""

    rules: list[GlobalTagPolicyGroupRule]

    def validate(self, item: GlobalTagPolicyGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTagPolicyGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_group_validator() -> GlobalTagPolicyGroupValidator:
    return GlobalTagPolicyGroupValidator(
        rules=[GlobalTagPolicyGroupCategoryLengthRule(max_length=1000), GlobalTagPolicyGroupRequiredNameRule(message="global tag policy group needs an entry"), GlobalTagPolicyGroupAllowedOwnerIdRule(allowed=["scheduled", "regional"])],
    )


class GlobalTagPolicyGroupStore(Protocol):
    """Keeps global tag policy groups by code."""

    def find(self, code: str) -> GlobalTagPolicyGroup | None: ...

    def save(self, item: GlobalTagPolicyGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTagPolicyGroup]: ...


@dataclass
class MemoryGlobalTagPolicyGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTagPolicyGroup]
    order: list[str]

    def find(self, code: str) -> GlobalTagPolicyGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTagPolicyGroup) -> None:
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

    def list(self) -> list[GlobalTagPolicyGroup]:
        out: list[GlobalTagPolicyGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_tag_policy_group_store() -> GlobalTagPolicyGroupStore:
    return MemoryGlobalTagPolicyGroupStore(items={}, order=[])


@dataclass
class CachedGlobalTagPolicyGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTagPolicyGroupStore
    entries: dict[str, GlobalTagPolicyGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTagPolicyGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTagPolicyGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTagPolicyGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTagPolicyGroup]:
        return self.inner.list()


def new_cached_global_tag_policy_group_store(
    inner: MemoryGlobalTagPolicyGroupStore,
    ttl: int,
    clock: Clock,
) -> GlobalTagPolicyGroupStore:
    return CachedGlobalTagPolicyGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTagPolicyGroupQuery:
    """Selects global tag policy groups. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTagPolicyGroup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTagPolicyGroup]) -> list[GlobalTagPolicyGroup]:
        matched: list[GlobalTagPolicyGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_tag_policy_groups(
    store: GlobalTagPolicyGroupStore,
    query: GlobalTagPolicyGroupQuery,
) -> list[GlobalTagPolicyGroup]:
    return query.apply(store.list())


class GlobalTagPolicyGroupModifier(Protocol):
    """One step of the global tag policy group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float: ...


@dataclass
class GlobalTagPolicyGroupCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedGlobalTagPolicyGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryGlobalTagPolicyGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalTagPolicyGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalTagPolicyGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTagPolicyGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalTagPolicyGroupEngine:
    """Runs the global tag policy group steps in order and keeps a trace of each."""

    steps: list[GlobalTagPolicyGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalTagPolicyGroup) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[GlobalTagPolicyGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_tag_policy_group_engine(flags: Registry) -> GlobalTagPolicyGroupEngine:
    return GlobalTagPolicyGroupEngine(
        steps=[GlobalTagPolicyGroupCeilingOffsetAdjuster(weight=0.73), FlaggedGlobalTagPolicyGroupAdjuster(flags=flags, flag="global-tag-policy-group-rolling", percent=7.9), CategoryGlobalTagPolicyGroupAdjuster(factors={"south": 1.16, "east": 1.23, "online": 1.26}), MinimumGlobalTagPolicyGroupAdjuster(minimum=49.1), PercentGlobalTagPolicyGroupAdjuster(percent=-14.6)],
        trace=[],
        floor=4.4,
        ceiling=38963.0,
    )


@dataclass
class GlobalTagPolicyGroupView:
    """How screens and exports show a global tag policy group."""

    code_text: str
    name: str
    ceiling: str
    row_count_text: str
    owner_id: str
    category: str
    status_label: str


def to_global_tag_policy_group_view(item: GlobalTagPolicyGroup) -> GlobalTagPolicyGroupView:
    return GlobalTagPolicyGroupView(
        code_text=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        row_count_text=str(item.row_count),
        owner_id=item.owner_id,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_global_tag_policy_group_views(items: list[GlobalTagPolicyGroup]) -> list[GlobalTagPolicyGroupView]:
    views: list[GlobalTagPolicyGroupView] = []
    for item in items:
        views.append(to_global_tag_policy_group_view(item))
    return views


def sum_global_tag_policy_group_view(view: GlobalTagPolicyGroupView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_row_count = int(view.row_count_text)
    return parsed_ceiling + float(parsed_row_count)


@dataclass
class GlobalTagPolicyGroupReport:
    """Totals of global tag policy groups by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_global_tag_policy_group_report(
    title: str,
    items: list[GlobalTagPolicyGroup],
    clock: Clock,
) -> GlobalTagPolicyGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalTagPolicyGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalTagPolicyGroupCoordinator:
    """Moves global tag policy groups through their life cycle and keeps a journal of what it did."""

    store: GlobalTagPolicyGroupStore
    validator: GlobalTagPolicyGroupValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTagPolicyGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy group {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTagPolicyGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTagPolicyGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy group {code} not found")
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


def new_global_tag_policy_group_coordinator(
    store: GlobalTagPolicyGroupStore,
    clock: Clock,
    flags: Registry,
) -> GlobalTagPolicyGroupCoordinator:
    return GlobalTagPolicyGroupCoordinator(
        store=store,
        validator=default_global_tag_policy_group_validator(),
        clock=clock,
        journal=[],
        engine=default_global_tag_policy_group_engine(flags),
    )


def probe_global_tag_policy_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-tag-policy-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_tag_policy_group_code(code: str) -> str:
    """Puts a global tag policy group code in its canonical GTPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTPG-"):
        return clean
    return f"GTPG-{clean.replace(' ', '-')}"
