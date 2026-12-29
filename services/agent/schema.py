from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Source(Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    kind: Literal["pdf", "note", "caption"]
    page: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=1600)
    seconds: int | None = Field(default=None, ge=0)


class Task(Strict):
    query: str = Field(min_length=1, max_length=500)
    mode: Literal["ask", "compare", "cards"] = "ask"
    sources: list[Source] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def bound(self):
        if len({s.id for s in self.sources}) != len(self.sources):
            raise ValueError("duplicate source")
        if sum(len(s.text) for s in self.sources) > 50000:
            raise ValueError("source budget exceeded")
        return self


class Decision(Strict):
    action: Literal["search", "read", "finish", "clarify"]
    query: str = Field(default="", max_length=300)
    ids: list[str] = Field(default_factory=list, max_length=5)
    answer: str = Field(default="", max_length=4000)


class Step(Strict):
    tool: str
    hits: int = 0
    elapsed_ms: int = Field(default=0, ge=0)


class Result(Strict):
    run_id: str
    status: Literal["completed", "needs_input", "draft", "stopped"]
    answer: str
    citations: list[str]
    steps: list[Step]
    usage: dict[str, int]
    policy: str
    duration_ms: int
    first_retrieval: list[str] = Field(default_factory=list, max_length=5)
    version: str
