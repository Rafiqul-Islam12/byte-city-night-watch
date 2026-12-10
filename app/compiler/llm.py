"""OpenAI-compatible chat client over LLM_PROVIDERS (tried in order) for rule compilation.

LLM_PROVIDERS = JSON list of {"name","base_url","api_key","model"} plus optional
  "json_mode" (default true: response_format json_object), "reasoning_effort" (e.g. "none"/"low"),
  "extra" (dict merged into the request body), "timeout_s".
Works with Gemini's OpenAI-compatible endpoint, Groq, OpenRouter and OpenAI.

Per rule: provider 1 -> verify -> one retry with the verifier errors -> provider 2 -> ...
429/5xx/timeout -> next provider immediately. Auth / model-not-found -> provider disabled for the process.
API keys are never logged, printed or put in error messages.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.compiler import prompt
from app.compiler.verifier import structure_errors, verify

log = logging.getLogger("nightwatch.compiler")

PER_PROVIDER_CONCURRENCY = 4
RATE_LIMIT_COOLDOWN_S = 10.0
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


def load_local_env() -> None:
    """Local runs only: read the repo-root .env (python-dotenv) without overriding real env vars."""
    if os.environ.get("LLM_PROVIDERS"):
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=False)


def llm_timeout() -> float:
    try:
        return float(os.environ.get("LLM_TIMEOUT_S", "3.5"))
    except ValueError:
        return 3.5


class LLMError(Exception):
    """kind: auth | model_not_found | rate_limit | server | timeout | network | bad_request | bad_output."""

    def __init__(self, kind: str, status: int | None = None):
        super().__init__(f"{kind}" + (f" (HTTP {status})" if status else ""))
        self.kind, self.status = kind, status


@dataclass
class Provider:
    name: str
    base_url: str
    model: str
    api_key: str = field(repr=False)
    json_mode: bool = True
    reasoning_effort: str | None = None
    extra: dict = field(default_factory=dict)
    timeout_s: float | None = None
    disabled: str | None = None          # auth | model_not_found
    cooldown_until: float = 0.0
    stats: dict = field(default_factory=lambda: {"calls": 0, "ok": 0, "errors": {}, "latency_ms": []})

    def usable(self) -> bool:
        return self.disabled is None and time.monotonic() >= self.cooldown_until

    def record(self, ms: float, error: str | None = None) -> None:
        self.stats["calls"] += 1
        lat = self.stats["latency_ms"]
        lat.append(round(ms))
        del lat[:-200]
        if error:
            self.stats["errors"][error] = self.stats["errors"].get(error, 0) + 1
        else:
            self.stats["ok"] += 1


def default_reasoning_effort(base_url: str, model: str) -> str | None:
    """Measured defaults (Dec 2026): thinking pushed these models past 3 s per rule. An explicit
    "reasoning_effort" in LLM_PROVIDERS (null = send none) always wins."""
    m = model.lower()
    if "generativelanguage.googleapis.com" in base_url and "flash" in m:
        return "none"
    if "gpt-oss" in m:
        return "low"
    if "qwen3" in m:
        return "none"
    return None


_PROVIDERS: list[Provider] = []
_PROVIDERS_SRC: str | None = None


def providers() -> list[Provider]:
    """Providers from LLM_PROVIDERS (parsed once per distinct value). Invalid entries are skipped."""
    global _PROVIDERS, _PROVIDERS_SRC
    load_local_env()
    raw = os.environ.get("LLM_PROVIDERS", "")
    if raw == _PROVIDERS_SRC:
        return _PROVIDERS
    out: list[Provider] = []
    try:
        items = json.loads(raw) if raw.strip() else []
    except ValueError:
        log.warning("LLM_PROVIDERS is not valid JSON; LLM compilation disabled")
        items = []
    for i, p in enumerate(items if isinstance(items, list) else []):
        if not isinstance(p, dict) or not all(isinstance(p.get(k), str) and p.get(k) for k in
                                              ("base_url", "api_key", "model")):
            log.warning("LLM_PROVIDERS entry %d skipped (needs base_url, api_key, model)", i)
            continue
        out.append(Provider(name=str(p.get("name") or f"provider{i + 1}"), base_url=p["base_url"].rstrip("/"),
                            model=p["model"], api_key=p["api_key"], json_mode=p.get("json_mode", True) is not False,
                            reasoning_effort=(p["reasoning_effort"] if "reasoning_effort" in p
                                              else default_reasoning_effort(p["base_url"], p["model"])),
                            extra=p.get("extra") if isinstance(p.get("extra"), dict) else {},
                            timeout_s=p.get("timeout_s") if isinstance(p.get("timeout_s"), (int, float)) else None))
    _PROVIDERS, _PROVIDERS_SRC = out, raw
    return out


# ---------------------------------------------------------------- HTTP
_clients: dict[int, httpx.AsyncClient] = {}
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests inject an httpx.MockTransport here
_sems: dict[tuple[int, str], asyncio.Semaphore] = {}


def _client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    c = _clients.get(id(loop))
    if c is None or c.is_closed:
        for k in [k for k, v in _clients.items() if v.is_closed]:
            _clients.pop(k, None)
        c = _clients[id(loop)] = httpx.AsyncClient(transport=TRANSPORT, limits=httpx.Limits(max_connections=32))
    return c


def _sem(p: Provider) -> asyncio.Semaphore:
    key = (id(asyncio.get_running_loop()), p.name)
    s = _sems.get(key)
    if s is None:
        s = _sems[key] = asyncio.Semaphore(PER_PROVIDER_CONCURRENCY)
    return s


_MODEL_NOT_FOUND_RE = re.compile(r"model.{0,80}(?:not\s*found|does\s+not\s+exist|not\s+exist|is\s+not\s+supported|"
                                 r"decommissioned|invalid|unknown)|(?:not\s*found|no\s+such|unknown).{0,40}model",
                                 re.I | re.S)


def _classify(status: int, body: str) -> LLMError:
    if status in (401, 403):
        return LLMError("auth", status)
    if status == 429:
        return LLMError("rate_limit", status)
    if status >= 500:
        return LLMError("server", status)
    if status == 404 or _MODEL_NOT_FOUND_RE.search(body or ""):
        return LLMError("model_not_found", status)
    return LLMError("bad_request", status)


async def chat(p: Provider, messages: list[dict], timeout: float) -> str:
    """One chat completion; returns the message content. Raises LLMError (never with the key in it)."""
    body = {"model": p.model, "messages": messages, "temperature": 0}
    if p.json_mode:
        body["response_format"] = {"type": "json_object"}
    if p.reasoning_effort:
        body["reasoning_effort"] = p.reasoning_effort
    body.update(p.extra)
    headers = {"Authorization": f"Bearer {p.api_key}", "Content-Type": "application/json"}
    t0 = time.monotonic()
    async with _sem(p):
        try:
            r = await asyncio.wait_for(
                _client().post(f"{p.base_url}/chat/completions", json=body, headers=headers,
                               timeout=max(0.2, timeout)), timeout=max(0.2, timeout) + 0.05)
        except (httpx.TimeoutException, asyncio.TimeoutError):
            p.record((time.monotonic() - t0) * 1000, "timeout")
            raise LLMError("timeout") from None
        except httpx.HTTPError:
            p.record((time.monotonic() - t0) * 1000, "network")
            raise LLMError("network") from None
    ms = (time.monotonic() - t0) * 1000
    if r.status_code != 200:
        err = _classify(r.status_code, r.text[:2000])
        if err.kind == "bad_request" and p.json_mode and re.search(r"response_format|json", r.text[:2000], re.I):
            p.json_mode = False  # endpoint/model without JSON mode: ask again in plain mode
            p.record(ms, "json_mode_unsupported")
            return await chat(p, messages, max(0.2, timeout - ms / 1000))
        if err.kind == "bad_request" and p.reasoning_effort and re.search(r"reasoning|thinking", r.text[:2000], re.I):
            p.reasoning_effort = None  # model without that reasoning setting: ask again without it
            p.record(ms, "reasoning_effort_unsupported")
            return await chat(p, messages, max(0.2, timeout - ms / 1000))
        p.record(ms, err.kind)
        raise err
    try:
        content = r.json()["choices"][0]["message"]["content"]
    except Exception:
        p.record(ms, "bad_output")
        raise LLMError("bad_output") from None
    if not isinstance(content, str):
        p.record(ms, "bad_output")
        raise LLMError("bad_output")
    p.record(ms)
    return content


def parse_when(content: str):
    """The condition from a model answer: {"when": c} (or a bare condition), code fences tolerated."""
    s = content.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()
    try:
        obj = json.loads(s)
    except ValueError:
        i, j = s.find("{"), s.rfind("}")
        if i < 0 or j <= i:
            raise LLMError("bad_output") from None
        try:
            obj = json.loads(s[i:j + 1])
        except ValueError:
            raise LLMError("bad_output") from None
    if isinstance(obj, dict) and "when" in obj:
        return obj["when"]
    if isinstance(obj, dict) and ({"fact", "op"} <= set(obj) or {"all"} == set(obj) or {"any"} == set(obj)
                                  or {"not"} == set(obj)):
        return obj
    raise LLMError("bad_output")


# ---------------------------------------------------------------- compile chain
@dataclass
class LLMResult:
    when: dict | None = None          # verified condition
    source: str | None = None         # llm:<name>
    unverified: dict | None = None    # best schema-valid but rejected answer (best-effort fallback)
    unverified_source: str | None = None
    attempts: list = field(default_factory=list)  # [{"provider","ms","result"}]


async def compile_when(text: str, deadline: float, provider_list: list[Provider] | None = None) -> LLMResult:
    """Run the provider chain for one rule text until a verified condition or the deadline (monotonic)."""
    res = LLMResult()
    system = prompt.system_prompt()
    for p in provider_list if provider_list is not None else providers():
        if not p.usable():
            continue
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt.user_prompt(text)}]
        for attempt in range(2):  # first answer + one retry with the verifier errors
            left = deadline - time.monotonic()
            if left < 0.3:
                return res
            t0 = time.monotonic()
            try:
                content = await chat(p, messages, min(p.timeout_s or llm_timeout(), left))
                when = parse_when(content)
            except LLMError as e:
                res.attempts.append({"provider": p.name, "ms": round((time.monotonic() - t0) * 1000),
                                     "result": e.kind})
                if e.kind in ("auth", "model_not_found"):
                    p.disabled = e.kind
                    log.warning("LLM provider %s disabled: %s", p.name, e.kind)
                elif e.kind == "rate_limit":
                    p.cooldown_until = time.monotonic() + RATE_LIMIT_COOLDOWN_S
                if e.kind == "bad_output" and attempt == 0:
                    messages += [{"role": "user", "content": prompt.retry_prompt(["the answer was not valid JSON"])}]
                    continue
                break  # next provider immediately
            errors = verify(text, when)
            res.attempts.append({"provider": p.name, "ms": round((time.monotonic() - t0) * 1000),
                                 "result": "ok" if not errors else "rejected", "errors": errors[:5]})
            if not errors:
                res.when, res.source = when, f"llm:{p.name}"
                return res
            if res.unverified is None and not structure_errors(when):
                res.unverified, res.unverified_source = when, f"llm:{p.name}?"
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": prompt.retry_prompt(errors)}]
    return res
