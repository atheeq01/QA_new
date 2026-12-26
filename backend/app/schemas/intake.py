"""User-supplied scope. No target files are opened or commands executed at intake."""

from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    DirectoryPath,
    Field,
    FilePath,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)
]


class Intake(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    repo: DirectoryPath
    target: HttpUrl
    instructions: Text
    criteria: dict[Text, Text] = Field(min_length=1)
    role: Text | None = None
    classification: Literal["unknown", "public", "confidential"] = "unknown"
    client_project: bool = Field(default=True, strict=True)
    client_consent: bool = Field(default=False, strict=True)
    branch: Text | None = None
    diff: FilePath | None = None
    ba_report: FilePath | None = None

    @field_validator("target", mode="before")
    @classmethod
    def web_only(cls, value):
        if not isinstance(value, str) or any(
            c.isspace() or c == "\\" or ord(c) < 32 for c in value
        ):
            raise ValueError("Use an absolute web URL")
        parts = urlsplit(value)
        if (
            not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or parts.port == 0
        ):
            raise ValueError(
                "Target must have a host, without credentials, query or fragment"
            )
        return value

    @model_validator(mode="after")
    def normalize_paths(self):
        self.repo = self.repo.resolve()
        for field in ("diff", "ba_report"):
            path = getattr(self, field)
            if path:
                setattr(self, field, path.resolve())
        return self

    @property
    def origin(self) -> str:
        target = urlsplit(str(self.target))
        return f"{target.scheme}://{target.netloc}"

    def permits_navigation(self, url: str) -> bool:
        try:
            parsed = urlsplit(str(HttpUrl(self.web_only(url))))
            return self.origin == f"{parsed.scheme}://{parsed.netloc}"
        except ValueError:
            return False


BuildId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")]
CommandName = Annotated[str, Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.:|-]{0,127}$")]


class IPCContract(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    payload: dict
    result: object
    rust_args: list[str] | None = None

    @model_validator(mode="after")
    def check_shapes(self):
        from .._ipc import valid_shape

        if not valid_shape(self.payload) or not valid_shape(self.result):
            raise ValueError("Use JSON type names for IPC shapes")
        if self.rust_args is not None and sorted(self.rust_args) != sorted(
            self.payload
        ):
            raise ValueError("Rust argument order must list each payload key once")
        return self


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    requirement: Text
    data: dict[Text, Annotated[str, Field(max_length=1024)]] = Field(max_length=30)
    button: Text
    expected_command: CommandName | None = None
    ipc_contract: IPCContract | None = None
    expected: Text
    priority: Literal["high", "medium", "low"] = "medium"
    result_role: Literal["status", "alert", "heading"] = "status"

    @model_validator(mode="after")
    def require_command(self):
        if self.ipc_contract and not self.expected_command:
            raise ValueError("IPC contracts require an expected command")
        return self


class Request(Intake):
    scenarios: list[Scenario] = Field(default_factory=list, max_length=100)
    non_destructive_buttons: list[Text] = Field(default_factory=list)
    use_gemini: bool = Field(default=False, strict=True)
    build_id: BuildId | None = None
    runtime: Literal["web", "tauri-mock"] = "web"

    @model_validator(mode="after")
    def check_demo_boundary(self):
        root = Path(__file__).resolve().parents[3]
        if self.runtime != "tauri-mock" and (
            self.build_id or any(s.expected_command for s in self.scenarios)
        ):
            raise ValueError("Build and IPC expectations require tauri-mock")
        # The evaluator and agent code must never become demo source context.
        if (
            self.repo == root
            or self.repo == root / "validation"
            or self.repo == root / "validation/demo_app"
            or self.repo.is_relative_to(root / "validation/evaluation")
        ):
            raise ValueError("Use only the public directory for demo intake")
        return self


class Step(BaseModel):
    action: Literal["fill", "select", "click"]
    label: Text
    value: str = ""


class Case(BaseModel):
    build_id: BuildId | None = None
    expected_command: CommandName | None = None
    ipc_contract: IPCContract | None = None
    id: str
    requirement: Text
    priority: Text
    preconditions: list[Text]
    data: dict[str, str]
    evidence: list[Text] = Field(min_length=1)
    steps: list[Step] = Field(min_length=1)
    expected: Text
    result_role: Text
