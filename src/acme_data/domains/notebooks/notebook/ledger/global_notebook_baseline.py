"""Global notebook baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.snapshot.schedule_budget import classify_schedule_budget
from acme_data.domains.notebooks.schedule.snapshot.schedule_override import ScheduleOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalNotebookBaselineStatus(StrEnum):
    """Where a global notebook baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalNotebookBaseline:
    """A global notebook baseline as the notebook team keeps it."""

    code: str
    label: str
    drift: float
    owner_team: str
    owner_id: str
    description: str
    archived: bool
    revision: int
    tags: list[str]
    name: str
    status: GlobalNotebookBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalNotebookBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalNotebookBaselineStatus) -> bool:
        match self.status:
            case GlobalNotebookBaselineStatus.OPEN:
                match next_:
                    case GlobalNotebookBaselineStatus.REOPENED | GlobalNotebookBaselineStatus.ARCHIVED:
                        return True
                return False
            case GlobalNotebookBaselineStatus.IN_REVIEW:
                match next_:
                    case GlobalNotebookBaselineStatus.RESOLVED:
                        return True
                return False
            case GlobalNotebookBaselineStatus.RESOLVED:
                match next_:
                    case GlobalNotebookBaselineStatus.ARCHIVED:
                        return True
                return False
            case GlobalNotebookBaselineStatus.REOPENED:
                match next_:
                    case GlobalNotebookBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalNotebookBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global notebook baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(self.drift * float(self.revision), 2)

    def copy(self) -> GlobalNotebookBaseline:
        return GlobalNotebookBaseline(
            code=self.code,
            label=self.label,
            drift=self.drift,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            description=self.description,
            archived=self.archived,
            revision=self.revision,
            tags=self.tags,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_notebook_baseline(code: str, label: str) -> GlobalNotebookBaseline:
    """Starts a global notebook baseline in status open."""
    return GlobalNotebookBaseline(
        code=code,
        label=label,
        drift=0.0,
        owner_team="",
        owner_id="",
        description="",
        archived=False,
        revision=0,
        tags=[],
        name="",
        status=GlobalNotebookBaselineStatus.OPEN,
    )


class GlobalNotebookBaselineRule(Protocol):
    """A rule a global notebook baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalNotebookBaseline) -> list[str]: ...


@dataclass
class GlobalNotebookBaselineDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalNotebookBaseline) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalNotebookBaselineAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalNotebookBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class GlobalNotebookBaselineRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalNotebookBaseline) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalNotebookBaselineRevisionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalNotebookBaseline) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalNotebookBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalNotebookBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalNotebookBaselineValidator:
    """Runs every rule of a global notebook baseline."""

    rules: list[GlobalNotebookBaselineRule]

    def validate(self, item: GlobalNotebookBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalNotebookBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalNotebookBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_notebook_baseline_validator() -> GlobalNotebookBaselineValidator:
    return GlobalNotebookBaselineValidator(
        rules=[GlobalNotebookBaselineDriftRangeRule(min=3.1, max=188.7), GlobalNotebookBaselineAllowedLabelRule(allowed=["scheduled", "adaptive"]), GlobalNotebookBaselineRequiredOwnerTeamRule(message="global notebook baseline needs this field"), GlobalNotebookBaselineRevisionRangeRule(min=64, max=3600), GlobalNotebookBaselineTagsLimitRule(max_count=120, banned=["global", "batched", "strict"])],
    )


class GlobalNotebookBaselineStore(Protocol):
    """Keeps global notebook baselines by code."""

    def find(self, code: str) -> GlobalNotebookBaseline | None: ...

    def save(self, item: GlobalNotebookBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalNotebookBaseline]: ...


@dataclass
class MemoryGlobalNotebookBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalNotebookBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalNotebookBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalNotebookBaseline) -> None:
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

    def list(self) -> list[GlobalNotebookBaseline]:
        out: list[GlobalNotebookBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_notebook_baseline_store() -> GlobalNotebookBaselineStore:
    return MemoryGlobalNotebookBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalNotebookBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalNotebookBaselineStore
    entries: dict[str, GlobalNotebookBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalNotebookBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalNotebookBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalNotebookBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalNotebookBaseline]:
        return self.inner.list()


def new_cached_global_notebook_baseline_store(
    inner: MemoryGlobalNotebookBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalNotebookBaselineStore:
    return CachedGlobalNotebookBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalNotebookBaselineQuery:
    """Selects global notebook baselines. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalNotebookBaseline) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalNotebookBaseline]) -> list[GlobalNotebookBaseline]:
        matched: list[GlobalNotebookBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_notebook_baselines(
    store: GlobalNotebookBaselineStore,
    query: GlobalNotebookBaselineQuery,
) -> list[GlobalNotebookBaseline]:
    return query.apply(store.list())


class GlobalNotebookBaselineFactor(Protocol):
    """One step of the global notebook baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalNotebookBaseline, value: float) -> float: ...


@dataclass
class CapGlobalNotebookBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalNotebookBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalNotebookBaselineRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: GlobalNotebookBaseline, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TieredGlobalNotebookBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalNotebookBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalNotebookBaselineEngine:
    """Runs the global notebook baseline steps in order and keeps a trace of each."""

    steps: list[GlobalNotebookBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalNotebookBaseline) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalNotebookBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_notebook_baseline_engine() -> GlobalNotebookBaselineEngine:
    return GlobalNotebookBaselineEngine(
        steps=[CapGlobalNotebookBaselineAdjuster(cap=17599.0), GlobalNotebookBaselineRevisionOffsetAdjuster(weight=0.96), TieredGlobalNotebookBaselineAdjuster(bounds=[5205.0, 5772.0, 6738.0], rates=[0.95, 1.04, 1.14])],
        trace=[],
        floor=1.4,
        ceiling=49633.4,
    )


@dataclass
class GlobalNotebookBaselineView:
    """How screens and exports show a global notebook baseline."""

    code: str
    label: str
    drift: str
    owner_team: str
    owner_id_text: str
    description: str
    archived: str
    revision: str
    name: str
    status_label: str


def to_global_notebook_baseline_view(item: GlobalNotebookBaseline) -> GlobalNotebookBaselineView:
    return GlobalNotebookBaselineView(
        code=item.code,
        label=item.label,
        drift=format(item.drift, ".2f"),
        owner_team=item.owner_team,
        owner_id_text=truncate(item.owner_id, 120),
        description=truncate(item.description, 64),
        archived=f"{item.archived}",
        revision=str(item.revision),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_global_notebook_baseline_views(items: list[GlobalNotebookBaseline]) -> list[GlobalNotebookBaselineView]:
    views: list[GlobalNotebookBaselineView] = []
    for item in items:
        views.append(to_global_notebook_baseline_view(item))
    return views


def sum_global_notebook_baseline_view(view: GlobalNotebookBaselineView) -> float:
    parsed_drift = float(view.drift)
    parsed_revision = int(view.revision)
    return parsed_drift + float(parsed_revision)


@dataclass
class GlobalNotebookBaselineReport:
    """Totals of global notebook baselines by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_global_notebook_baseline_report(
    title: str,
    items: list[GlobalNotebookBaseline],
    clock: Clock,
) -> GlobalNotebookBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalNotebookBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalNotebookBaselineCoordinator:
    """Moves global notebook baselines through their life cycle and keeps a journal of what it did."""

    store: GlobalNotebookBaselineStore
    validator: GlobalNotebookBaselineValidator
    clock: Clock
    journal: list[str]
    engine: GlobalNotebookBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global notebook baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalNotebookBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global notebook baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalNotebookBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global notebook baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_global_notebook_baseline_coordinator(
    store: GlobalNotebookBaselineStore,
    clock: Clock,
) -> GlobalNotebookBaselineCoordinator:
    return GlobalNotebookBaselineCoordinator(
        store=store,
        validator=default_global_notebook_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_global_notebook_baseline_engine(),
    )


def classify_global_notebook_baseline(score: float) -> str:
    """Names the band a global notebook baseline score falls in."""
    if score < 59.1:
        return "critical"
    if score < 63.6:
        return "high"
    if score < 76.1:
        return "elevated"
    return "low"


def global_notebook_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_notebook_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_schedule_overrides_for_baseline(items: list[ScheduleOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_global_notebook_baselines_from_override(items: list[ScheduleOverride]) -> list[GlobalNotebookBaseline]:
    out: list[GlobalNotebookBaseline] = []
    for item in items:
        derived = new_global_notebook_baseline(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_global_notebook_baseline(item: GlobalNotebookBaseline) -> str:
    return classify_schedule_budget(item.weighted_volume())
