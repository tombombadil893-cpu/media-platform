import uuid
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator

from media_platform.schemas import Input


class AssistantRequest(Input):
    message: SecretStr = Field(min_length=2, max_length=1000)
    episode_id: uuid.UUID | None = None

    @field_validator("message")
    @classmethod
    def bounded_text(cls, value: SecretStr) -> SecretStr:
        text = value.get_secret_value().strip()
        if len(text) < 2 or "://" in text or any(ord(c) < 32 for c in text):
            raise ValueError("Enter a short media request without URLs or control characters")
        return SecretStr(text)


class ModelProposal(Input):
    action: Literal[
        "search_local",
        "search_provider",
        "review_candidate",
        "explain_options",
        "show_downloads",
        "show_library",
        "show_watches",
        "clarify",
    ]
    query: str | None = Field(default=None, min_length=2, max_length=160)
    candidate_ref: str | None = Field(default=None, pattern=r"^c[0-9]{1,2}$")
    clarification: Literal["needs_episode", "unclear_request", "unsupported_action"] | None = None

    @model_validator(mode="after")
    def shape(self) -> ModelProposal:
        if self.action in {"search_local", "search_provider"}:
            if (
                not self.query
                or self.query != self.query.strip()
                or self.query.startswith("/")
                or "://" in self.query
                or any(ord(c) < 32 for c in self.query)
            ):
                raise ValueError("A title search requires bounded text")
        elif self.query is not None:
            raise ValueError("Unexpected query")
        if (self.action == "review_candidate") != (self.candidate_ref is not None):
            raise ValueError("Candidate reference is required only for selection")
        if (self.action == "clarify") != (self.clarification is not None):
            raise ValueError("Clarification requires a fixed reason")
        return self


def parse_command(words: list[str]) -> tuple[str, dict] | None:
    try:
        if words and words[0] in {"/ask", "/askep"}:
            episode_id = uuid.UUID(words[1]) if words[0] == "/askep" else None
            data = AssistantRequest(
                message=SecretStr(" ".join(words[2:] if episode_id else words[1:])),
                episode_id=episode_id,
            )
            return "assistant_ask", {
                "message": data.message.get_secret_value(),
                "episode_id": str(episode_id) if episode_id else None,
            }
        if len(words) == 2 and words[0] == "/proposal":
            return "assistant_read", {"turn_id": str(uuid.UUID(words[1]))}
    except ValueError, IndexError:
        pass
    return None
