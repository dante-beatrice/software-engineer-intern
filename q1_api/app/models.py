"""Request bodies validated by FastAPI."""

from typing import Literal

from pydantic import BaseModel


class ReviewRequest(BaseModel):
    stage: Literal[1, 2]
    decision: Literal["approve", "reject"]
