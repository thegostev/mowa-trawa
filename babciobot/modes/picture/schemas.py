"""Pydantic schemas for the picture mode's LLM jobs (AGENTS.md: JSON only at the edge)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ScenePrompt(BaseModel):
    """The image-generation prompt for one picture task.

    The same text is the answer key: the coach compares the learner's Polish description
    against it, so it must name the people, place, action and visible details.
    """

    prompt: str = Field(
        description="One detailed, photorealistic image prompt in English, 80-140 words."
    )
