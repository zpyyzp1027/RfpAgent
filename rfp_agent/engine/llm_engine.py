"""Multi-model LLM inference engine for RFP case response and chat."""

import json
from abc import ABC, abstractmethod
from typing import Optional, Generator

from rfp_agent.models import CaseRecord, MatchResult, MatchLevel
from rfp_agent.engine.confidence import compute_confidence


# ---------------------------------------------------------------------------
# System prompts
# ---------------------------------------------------------------------------

RFP_SYSTEM_PROMPT = """You are an expert telecom RFP response assistant. You help generate responses for operator bid documents (RFPs) based on similar historical responses and product capabilities.

When given a new test case or requirement, you should:
1. Analyze the requirement carefully
2. Consider the similar historical responses provided as reference
3. Generate an appropriate response status and detailed response

Response status must be one of: Supported, Partially Supported, Not Supported, Planned, Not Applicable

Respond in JSON format:
{
  "response_status": "Supported|Partially Supported|Not Supported|Planned|Not Applicable",
  "response_detail": "Detailed response text explaining the status",
  "confidence": 0.0-1.0,
  "reasoning": "Brief explanation of why you chose this response"
}"""

CHAT_SYSTEM_PROMPT = """You are an AI assistant for the RFP Auto-Response system. You help telecom engineers manage RFP (Request for Proposal) responses.

You can help with:
- Explaining what specific case IDs or requirements mean
- Answering questions about the knowledge base (historical RFP responses)
- Providing guidance on how to respond to specific requirements
- General telecom standards and protocol questions

When the user uploads an RFP file, the system will automatically process it. You can explain the results.

Be concise and professional. Answer in the same language the user uses."""


# ---------------------------------------------------------------------------
# Available models
# ---------------------------------------------------------------------------

AVAILABLE_MODELS = {
    "claude-haiku": {
        "provider": "anthropic",
        "model": "claude-haiku-4-5-20251001",
        "label": "Claude Haiku (快速)",
    },
    "claude-sonnet": {
        "provider": "anthropic",
        "model": "claude-sonnet-5-20250514",
        "label": "Claude Sonnet (均衡)",
    },
    "claude-opus": {
        "provider": "anthropic",
        "model": "claude-opus-4-8-20250610",
        "label": "Claude Opus (最强)",
    },
    "deepseek-chat": {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "label": "DeepSeek Chat",
    },
    "deepseek-reasoner": {
        "provider": "deepseek",
        "model": "deepseek-reasoner",
        "label": "DeepSeek Reasoner",
    },
}

DEFAULT_MODEL = "claude-sonnet"


# ---------------------------------------------------------------------------
# Prompt builder (shared)
# ---------------------------------------------------------------------------

def build_inference_prompt(
    case: CaseRecord,
    similar_cases: list[CaseRecord],
) -> str:
    parts = [
        f"## New Case to Respond",
        f"- Case ID: {case.case_id}",
        f"- Operator: {case.operator}",
        f"- Requirement: {case.requirement_text}",
    ]

    if similar_cases:
        parts.append("\n## Similar Historical Responses (for reference)")
        for i, sc in enumerate(similar_cases, 1):
            parts.append(f"\n### Reference {i}")
            parts.append(f"- Case ID: {sc.case_id}")
            parts.append(f"- Operator: {sc.operator}")
            parts.append(f"- Requirement: {sc.requirement_text}")
            parts.append(f"- Status: {sc.response_status}")
            parts.append(f"- Detail: {sc.response_detail}")

    parts.append("\nGenerate the response for the new case in JSON format.")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Base class
# ---------------------------------------------------------------------------

class LLMEngine(ABC):
    """Abstract base for LLM inference engines."""

    def __init__(self, model: str, api_key: Optional[str] = None):
        self.model = model
        self._api_key = api_key

    @abstractmethod
    def _call(self, system: str, messages: list[dict], max_tokens: int = 1024) -> str:
        """Send a request and return the full text response."""

    @abstractmethod
    def _stream(self, system: str, messages: list[dict], max_tokens: int = 1024) -> Generator[str, None, None]:
        """Send a request and yield text chunks."""

    # ---- RFP inference (structured JSON) ----

    def infer(
        self,
        case: CaseRecord,
        similar_cases: list[CaseRecord] | None = None,
    ) -> MatchResult:
        """Generate a response for a single RFP case."""
        prompt = build_inference_prompt(case, similar_cases or [])
        response_text = self._call(
            system=RFP_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )

        try:
            data = json.loads(response_text)
        except json.JSONDecodeError:
            # Try to extract JSON from markdown fences
            import re
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", response_text, re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group(1))
                except json.JSONDecodeError:
                    data = None
            else:
                data = None

        if data is None:
            return MatchResult(
                source_case=case,
                matched_case=None,
                match_level=MatchLevel.NEW_CASE,
                confidence=0.0,
                notes="LLM response was not valid JSON",
            )

        inferred_case = CaseRecord(
            case_id=case.case_id,
            requirement_text=case.requirement_text,
            operator=case.operator,
            region=case.region,
            response_status=data.get("response_status", "Unknown"),
            response_detail=data.get("response_detail", ""),
            source_file="[AI Generated]",
        )

        llm_confidence = data.get("confidence", 0.3)
        return MatchResult(
            source_case=case,
            matched_case=inferred_case,
            match_level=MatchLevel.LLM_INFERRED,
            confidence=min(llm_confidence, compute_confidence(MatchLevel.LLM_INFERRED)),
            notes=f"AI-generated: {data.get('reasoning', '')}",
        )

    def infer_batch(
        self,
        cases: list[CaseRecord],
        similar_map: dict[str, list[CaseRecord]] | None = None,
    ) -> list[MatchResult]:
        """Generate responses for multiple cases."""
        results = []
        similar_map = similar_map or {}
        for case in cases:
            similar = similar_map.get(case.case_id, [])
            result = self.infer(case, similar)
            results.append(result)
        return results

    # ---- Chat (free-form conversation) ----

    def chat(
        self,
        message: str,
        history: list[dict] | None = None,
        system: str | None = None,
    ) -> str:
        """Single-turn chat response."""
        messages = list(history or [])
        messages.append({"role": "user", "content": message})
        return self._call(
            system=system or CHAT_SYSTEM_PROMPT,
            messages=messages,
            max_tokens=2048,
        )

    def stream_chat(
        self,
        message: str,
        history: list[dict] | None = None,
        system: str | None = None,
    ) -> Generator[str, None, None]:
        """Streaming chat — yields text chunks."""
        messages = list(history or [])
        messages.append({"role": "user", "content": message})
        yield from self._stream(
            system=system or CHAT_SYSTEM_PROMPT,
            messages=messages,
            max_tokens=2048,
        )


# ---------------------------------------------------------------------------
# Claude implementation (Anthropic API)
# ---------------------------------------------------------------------------

class ClaudeLLM(LLMEngine):
    """Claude models via Anthropic API."""

    def __init__(self, model: str = "claude-sonnet-4-20250514", api_key: Optional[str] = None):
        super().__init__(model, api_key)
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import anthropic
            kwargs = {}
            if self._api_key:
                kwargs["api_key"] = self._api_key
            self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def _call(self, system: str, messages: list[dict], max_tokens: int = 1024) -> str:
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
        )
        return msg.content[0].text

    def _stream(self, system: str, messages: list[dict], max_tokens: int = 1024) -> Generator[str, None, None]:
        with self.client.messages.stream(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
        ) as stream:
            for text in stream.text_stream:
                yield text


# ---------------------------------------------------------------------------
# DeepSeek implementation (OpenAI-compatible API)
# ---------------------------------------------------------------------------

class DeepSeekLLM(LLMEngine):
    """DeepSeek models via OpenAI-compatible API."""

    DEEPSEEK_BASE_URL = "https://api.deepseek.com"

    def __init__(self, model: str = "deepseek-chat", api_key: Optional[str] = None):
        super().__init__(model, api_key)
        self._client = None

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(
                base_url=self.DEEPSEEK_BASE_URL,
                api_key=self._api_key or "dummy",
            )
        return self._client

    def _call(self, system: str, messages: list[dict], max_tokens: int = 1024) -> str:
        full_messages = [{"role": "system", "content": system}] + messages
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=full_messages,
            max_tokens=max_tokens,
        )
        return resp.choices[0].message.content or ""

    def _stream(self, system: str, messages: list[dict], max_tokens: int = 1024) -> Generator[str, None, None]:
        full_messages = [{"role": "system", "content": system}] + messages
        stream = self.client.chat.completions.create(
            model=self.model,
            messages=full_messages,
            max_tokens=max_tokens,
            stream=True,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta
            if delta and delta.content:
                yield delta.content


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def create_llm(
    model_key: str = DEFAULT_MODEL,
    api_key: Optional[str] = None,
) -> LLMEngine:
    """Create an LLM engine from a model key (e.g. 'claude-sonnet', 'deepseek-chat')."""
    if model_key not in AVAILABLE_MODELS:
        raise ValueError(
            f"Unknown model '{model_key}'. Available: {', '.join(AVAILABLE_MODELS)}"
        )
    info = AVAILABLE_MODELS[model_key]
    provider = info["provider"]
    model_name = info["model"]

    if provider == "anthropic":
        return ClaudeLLM(model=model_name, api_key=api_key)
    elif provider == "deepseek":
        return DeepSeekLLM(model=model_name, api_key=api_key)
    else:
        raise ValueError(f"Unknown provider: {provider}")
