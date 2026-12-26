"""Integer microdollars avoid cumulative rounding drift. Limits are per session."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    exploration_actions: PositiveInt
    revisions: PositiveInt
    clarifications: PositiveInt
    investigations_per_failure: PositiveInt
    model_calls: PositiveInt
    graph_steps: PositiveInt
    tokens: PositiveInt
    active_seconds: PositiveInt
    cost_microusd: PositiveInt

    @classmethod
    def defaults(cls):
        return cls.model_validate_json(
            (Path(__file__).resolve().parents[3] / "config/limits.json").read_bytes()
        )


class LimitReached(Exception):
    """Stop without scheduling another action or paid model call."""


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    exploration_actions: int = 0
    revisions: int = 0
    clarifications: int = 0
    investigations: dict[str, int] = Field(default_factory=dict)
    graph_steps: int = 0
    active_seconds: float = 0.0
    model_calls: int = 0
    tokens: int = 0
    cost_microusd: int = 0

    def charge(self, limits: Limits, *, failure_id: str | None = None, **increments):
        """Check the whole requested operation before debiting any counter."""
        for name in type(limits).model_fields:
            if name != "investigations_per_failure" and getattr(self, name) >= getattr(
                limits, name
            ):
                raise LimitReached(name)
        if (
            failure_id is not None
            and self.investigations.get(failure_id, 0)
            >= limits.investigations_per_failure
        ):
            raise LimitReached("investigations_per_failure")
        for name, amount in increments.items():
            if (
                name not in type(self).model_fields
                or name == "investigations"
                or type(amount) is not int
                or amount < 0
            ):
                raise ValueError(f"Invalid charge for {name}")
            if getattr(self, name) + amount > getattr(limits, name):
                raise LimitReached(name)
        if failure_id is not None:
            self.investigations[failure_id] = self.investigations.get(failure_id, 0) + 1
        for name, amount in increments.items():
            setattr(self, name, getattr(self, name) + amount)
