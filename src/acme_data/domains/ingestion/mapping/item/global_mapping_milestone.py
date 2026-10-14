"""Global mapping milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalMappingMilestoneStatus(StrEnum):
    """Where a global mapping milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalMappingMilestone:
    """A global mapping milestone as the mapping team keeps it."""

    code: str
    title: str
    rate: float
    visible: bool
    minimum: float
    tags: list[str]
    unit: str
    label: str
    ratio: float
    owner_team: str
    dataset_id: str
    status: GlobalMappingMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingMilestoneStatus) -> bool:
        match self.status:
            case GlobalMappingMilestoneStatus.REQUESTED:
                match next_:
                    case GlobalMappingMilestoneStatus.GRANTED | GlobalMappingMilestoneStatus.EXPIRED:
                        return True
                return False
            case GlobalMappingMilestoneStatus.GRANTED:
                return next_ == GlobalMappingMilestoneStatus.REVOKED or next_ == GlobalMappingMilestoneStatus.EXPIRED
            case GlobalMappingMilestoneStatus.REVOKED:
                match next_:
                    case GlobalMappingMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMappingMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.rate * self.minimum, 2)

    def copy(self) -> GlobalMappingMilestone:
        return GlobalMappingMilestone(
            code=self.code,
            title=self.title,
            rate=self.rate,
            visible=self.visible,
            minimum=self.minimum,
            tags=self.tags,
            unit=self.unit,
            label=self.label,
            ratio=self.ratio,
            owner_team=self.owner_team,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_mapping_milestone(code: str, title: str) -> GlobalMappingMilestone:
    """Starts a global mapping milestone in status requested."""
    return GlobalMappingMilestone(
        code=code,
        title=title,
        rate=0.0,
        visible=False,
        minimum=0.0,
        tags=[],
        unit="",
        label="",
        ratio=0.0,
        owner_team="",
        dataset_id="",
        status=GlobalMappingMilestoneStatus.REQUESTED,
    )


class GlobalMappingMilestoneRule(Protocol):
    """A rule a global mapping milestone must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingMilestone) -> list[str]: ...


@dataclass
class GlobalMappingMilestoneTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalMappingMilestone) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalMappingMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: GlobalMappingMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalMappingMilestoneVisibleGuardRule:
    limit: float

    def check(self, item: GlobalMappingMilestone) -> list[str]:
        if item.visible and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlobalMappingMilestoneRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMappingMilestone) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class GlobalMappingMilestoneRequiredLabelRule:
    message: str

    def check(self, item: GlobalMappingMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingMilestoneValidator:
    """Runs every rule of a global mapping milestone."""

    rules: list[GlobalMappingMilestoneRule]

    def validate(self, item: GlobalMappingMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMappingMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_milestone_validator() -> GlobalMappingMilestoneValidator:
    return GlobalMappingMilestoneValidator(
        rules=[GlobalMappingMilestoneTagsLimitRule(max_count=1000, banned=[]), GlobalMappingMilestoneCodePrefixRule(prefix="X"), GlobalMappingMilestoneVisibleGuardRule(limit=2.4), GlobalMappingMilestoneRatioRangeRule(min=3.8, max=530.1), GlobalMappingMilestoneRequiredLabelRule(message="global mapping milestone needs this field")],
    )


class GlobalMappingMilestoneStore(Protocol):
    """Keeps global mapping milestones by code."""

    def find(self, code: str) -> GlobalMappingMilestone | None: ...

    def save(self, item: GlobalMappingMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMappingMilestone]: ...


@dataclass
class MemoryGlobalMappingMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMappingMilestone]
    order: list[str]

    def find(self, code: str) -> GlobalMappingMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMappingMilestone) -> None:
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

    def list(self) -> list[GlobalMappingMilestone]:
        out: list[GlobalMappingMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_mapping_milestone_store() -> GlobalMappingMilestoneStore:
    return MemoryGlobalMappingMilestoneStore(items={}, order=[])


@dataclass
class CachedGlobalMappingMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMappingMilestoneStore
    entries: dict[str, GlobalMappingMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMappingMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMappingMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMappingMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMappingMilestone]:
        return self.inner.list()


def new_cached_global_mapping_milestone_store(
    inner: MemoryGlobalMappingMilestoneStore,
    ttl: int,
    clock: Clock,
) -> GlobalMappingMilestoneStore:
    return CachedGlobalMappingMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMappingMilestoneQuery:
    """Selects global mapping milestones. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMappingMilestone) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMappingMilestone]) -> list[GlobalMappingMilestone]:
        matched: list[GlobalMappingMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_mapping_milestones(
    store: GlobalMappingMilestoneStore,
    query: GlobalMappingMilestoneQuery,
) -> list[GlobalMappingMilestone]:
    return query.apply(store.list())


@dataclass
class GlobalMappingMilestoneView:
    """How screens and exports show a global mapping milestone."""

    code_text: str
    title_text: str
    rate: str
    visible: str
    minimum: str
    unit_text: str
    label: str
    ratio: str
    owner_team_text: str
    dataset_id_text: str
    status_label: str


def to_global_mapping_milestone_view(item: GlobalMappingMilestone) -> GlobalMappingMilestoneView:
    return GlobalMappingMilestoneView(
        code_text=item.code,
        title_text=item.title,
        rate=format(item.rate, ".2f"),
        visible=f"{item.visible}",
        minimum=format(item.minimum, ".2f"),
        unit_text=truncate(item.unit, 40),
        label=truncate(item.label, 120),
        ratio=format(item.ratio, ".2f"),
        owner_team_text=item.owner_team,
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_mapping_milestone_views(items: list[GlobalMappingMilestone]) -> list[GlobalMappingMilestoneView]:
    views: list[GlobalMappingMilestoneView] = []
    for item in items:
        views.append(to_global_mapping_milestone_view(item))
    return views


def sum_global_mapping_milestone_view(view: GlobalMappingMilestoneView) -> float:
    parsed_rate = float(view.rate)
    parsed_minimum = float(view.minimum)
    parsed_ratio = float(view.ratio)
    return parsed_rate + parsed_minimum + parsed_ratio


@dataclass
class GlobalMappingMilestoneReport:
    """Totals of global mapping milestones by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_global_mapping_milestone_report(
    title: str,
    items: list[GlobalMappingMilestone],
    clock: Clock,
) -> GlobalMappingMilestoneReport:
    groups: dict[str, list[GlobalMappingMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMappingMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return GlobalMappingMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalMappingMilestoneManager:
    """Moves global mapping milestones through their life cycle and keeps a journal of what it did."""

    store: GlobalMappingMilestoneStore
    validator: GlobalMappingMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMappingMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMappingMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_global_mapping_milestone_manager(
    store: GlobalMappingMilestoneStore,
    clock: Clock,
) -> GlobalMappingMilestoneManager:
    return GlobalMappingMilestoneManager(
        store=store,
        validator=default_global_mapping_milestone_validator(),
        clock=clock,
        journal=[],
    )


def global_mapping_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_mapping_milestone_code(code: str) -> str:
    """Puts a global mapping milestone code in its canonical GMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GMM-"):
        return clean
    return f"GMM-{clean.replace(' ', '-')}"


def global_mapping_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_mapping_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25807.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25807.0:
            break
        spent += amount
        accepted += 1
    return accepted
