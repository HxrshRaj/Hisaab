"""Hisaab must not contain or call any AI model. Claude does that, on the customer's own plan."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AI_PACKAGES = re.compile(
    r"\b(openai|anthropic|google[-_.]?generativeai|google[-_.]genai|langchain|llama[-_]?index|"
    r"cohere|mistralai|groq|together|replicate|huggingface|transformers|ollama|litellm)\b",
    re.IGNORECASE,
)
KEY_NAMES = re.compile(r"(OPENAI|ANTHROPIC|GEMINI|GOOGLE|COHERE|MISTRAL|GROQ|HF)_[A-Z_]*KEY")


def shipped_files():
    for folder in ("app", "scripts"):
        yield from (p for p in (ROOT / folder).rglob("*") if p.is_file() and p.suffix != ".pyc")
    for name in ("requirements.txt", "requirements-dev.txt", "Dockerfile", "render.yaml", ".env.example"):
        if (ROOT / name).exists():
            yield ROOT / name


def test_no_ai_packages_or_keys_in_shipped_code():
    for path in shipped_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not AI_PACKAGES.search(text), f"{path.name} mentions an AI package"
        assert not KEY_NAMES.search(text), f"{path.name} mentions an AI API key"
