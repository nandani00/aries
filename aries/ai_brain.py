"""Real AI brain client for ARIES — supports local Ollama and OpenAI-compatible endpoints.

Never fabricates or fakes AI responses when no model is connected.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from aries.config import AIConfig


@dataclass
class AIResponse:
    ok: bool
    text: str = ""
    error: str = ""
    model: str = ""
    provider: str = ""


@dataclass
class AIStatus:
    connected: bool
    provider: str
    active_model: str
    available_models: List[str]
    message: str


class AIBrain:
    """Communicates with a real local or configured LLM backend."""

    def __init__(self, config: Optional[AIConfig] = None) -> None:
        self.config = config or AIConfig()

    def update_config(self, config: AIConfig) -> None:
        self.config = config

    def unload_model(self, model_name: str) -> None:
        """Immediately unload a loaded Ollama model (keep_alive=0) to free RAM on 8GB laptops."""
        name = (model_name or "").strip()
        if not name or self.config.provider != "ollama":
            return
        url = f"{self.config.ollama_url.rstrip('/')}/api/generate"
        try:
            body = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
            req = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
        except Exception:
            pass

    def describe_image_plain(
        self,
        image_base64: str,
        prompt: str = "Describe this image briefly.",
        num_predict: int = 80,
    ) -> AIResponse:
        """Use Ollama /api/generate plain caption (reliable 4/4 on Moondream) and unload immediately."""
        if not image_base64:
            return AIResponse(ok=False, provider=self.config.provider, error="No image frame supplied.")
        if self.config.provider != "ollama":
            return self.chat("Describe this image briefly and plainly.", [{"role": "user", "content": prompt}], image_base64=image_base64)
        requested = self.config.vision_model.strip() or "moondream:latest"
        model = self._resolve_ollama_model(requested, want_vision=True)
        url = f"{self.config.ollama_url.rstrip('/')}/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "images": [image_base64],
            "stream": False,
            "keep_alive": "0",
            "options": {
                "temperature": 0.0,
                "num_predict": int(num_predict),
                "num_ctx": 1024,
            },
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=max(60, self.config.timeout_sec)) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if "error" in data:
                return AIResponse(ok=False, provider="ollama", model=model, error=str(data["error"]))
            text = str(data.get("response") or "").strip()
            if not text:
                return AIResponse(ok=False, provider="ollama", model=model, error="Vision model returned an empty caption.")
            return AIResponse(ok=True, text=text, model=model, provider="ollama")
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return AIResponse(ok=False, provider="ollama", model=model, error=f"Vision caption error: {exc}")

    # ── Status & Model Discovery ─────────────────────────────────────────────

    def check_status(self) -> AIStatus:
        if self.config.provider == "openai_compatible":
            return self._check_openai_compatible()
        return self._check_ollama()

    def _check_ollama(self) -> AIStatus:
        url = f"{self.config.ollama_url.rstrip('/')}/api/tags"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            if not models:
                return AIStatus(
                    connected=False,
                    provider="ollama",
                    active_model=self.config.ollama_model,
                    available_models=[],
                    message=(
                        "Ollama is running, but no models are installed yet. "
                        "Run: ollama pull llama3.2:3b"
                    ),
                )
            active = (
                self.config.ollama_model
                if self.config.ollama_model in models
                else models[0]
            )
            return AIStatus(
                connected=True,
                provider="ollama",
                active_model=active,
                available_models=models,
                message=f"Connected to local Ollama ({active})",
            )
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return AIStatus(
                connected=False,
                provider="ollama",
                active_model=self.config.ollama_model,
                available_models=[],
                message=(
                    "Local Ollama server is not reachable at "
                    f"{self.config.ollama_url}. Install Ollama and run "
                    "`ollama pull llama3.2:3b`, or configure an OpenAI-compatible "
                    f"endpoint in Settings. ({exc})"
                ),
            )

    def _check_openai_compatible(self) -> AIStatus:
        base = self.config.openai_base_url.rstrip("/")
        if not base:
            return AIStatus(
                connected=False,
                provider="openai_compatible",
                active_model="",
                available_models=[],
                message="No base URL configured for OpenAI-compatible endpoint.",
            )
        url = f"{base}/models"
        headers: Dict[str, str] = {}
        if self.config.openai_api_key.strip():
            headers["Authorization"] = f"Bearer {self.config.openai_api_key.strip()}"
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            active = self.config.openai_model or (models[0] if models else "")
            if not active:
                return AIStatus(
                    connected=False,
                    provider="openai_compatible",
                    active_model="",
                    available_models=models,
                    message="Endpoint reachable, but no model is selected.",
                )
            return AIStatus(
                connected=True,
                provider="openai_compatible",
                active_model=active,
                available_models=models,
                message=f"Connected to {base} ({active})",
            )
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return AIStatus(
                connected=False,
                provider="openai_compatible",
                active_model=self.config.openai_model,
                available_models=[],
                message=f"Could not connect to {base}: {exc}",
            )

    # ── Chat Completion ──────────────────────────────────────────────────────

    def chat(
        self,
        system_prompt: str,
        messages: List[Dict[str, str]],
        image_base64: Optional[str] = None,
        num_predict: Optional[int] = None,
        num_ctx: int = 1024,
        on_token: Optional[Callable[[str], None]] = None,
    ) -> AIResponse:
        if self.config.provider == "openai_compatible":
            return self._chat_openai_compatible(system_prompt, messages, image_base64)
        return self._chat_ollama(
            system_prompt,
            messages,
            image_base64,
            num_predict=num_predict,
            num_ctx=num_ctx,
            on_token=on_token,
        )

    def _resolve_ollama_model(self, requested: str, want_vision: bool = False) -> str:
        """Return requested model if installed, else auto-select a valid local Ollama model."""
        url = f"{self.config.ollama_url.rstrip('/')}/api/tags"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = data.get("models") or []
            names = [m.get("name", "") for m in models if m.get("name")]
            if not names:
                return requested
            for n in names:
                if n == requested or n.startswith(requested + ":"):
                    return n
            if want_vision:
                for m in models:
                    caps = m.get("capabilities") or []
                    n = m.get("name", "")
                    if "vision" in caps or any(k in n.lower() for k in ("moondream", "llava", "vl")):
                        return n
            # Prefer non-vision text models for chat if available
            for m in models:
                caps = m.get("capabilities") or []
                n = m.get("name", "")
                if "vision" not in caps and n:
                    return n
            return names[0]
        except Exception:
            return requested

    def _chat_ollama(
        self,
        system_prompt: str,
        messages: List[Dict[str, str]],
        image_base64: Optional[str] = None,
        num_predict: Optional[int] = None,
        num_ctx: int = 1024,
        on_token: Optional[Callable[[str], None]] = None,
    ) -> AIResponse:
        want_vision = bool(image_base64)
        requested_model = (
            self.config.vision_model.strip()
            if (want_vision and self.config.vision_model.strip())
            else self.config.ollama_model.strip()
        )
        if not requested_model and not want_vision:
            return AIResponse(
                ok=False,
                provider="ollama",
                error="No Ollama model configured. Select or pull a model in Settings.",
            )
        model = self._resolve_ollama_model(requested_model, want_vision=want_vision)
        if not model:
            return AIResponse(
                ok=False,
                provider="ollama",
                error="No Ollama model found locally. Run: ollama pull llama3.2:1b",
            )

        payload_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        for idx, msg in enumerate(messages):
            entry: Dict[str, Any] = {
                "role": msg.get("role", "user"),
                "content": msg.get("content", ""),
            }
            if image_base64 and idx == len(messages) - 1 and entry["role"] == "user":
                entry["images"] = [image_base64]
            payload_messages.append(entry)

        use_stream = on_token is not None
        # Unload vision model immediately after use so 8GB RAM laptops don't keep two models pinned
        keep_alive = "0" if want_vision else "15m"
        payload = {
            "model": model,
            "messages": payload_messages,
            "stream": use_stream,
            "keep_alive": keep_alive,
            "options": {
                "temperature": float(self.config.temperature),
                "num_predict": int(num_predict or self.config.max_tokens),
                "num_ctx": 1024,
            },
        }
        url = f"{self.config.ollama_url.rstrip('/')}/api/chat"
        try:
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.config.timeout_sec) as resp:
                if use_stream:
                    parts: List[str] = []
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line:
                            continue
                        chunk = json.loads(line)
                        if "error" in chunk:
                            return AIResponse(
                                ok=False, provider="ollama", model=model, error=str(chunk["error"])
                            )
                        tok = (chunk.get("message") or {}).get("content") or ""
                        if tok:
                            parts.append(tok)
                            if on_token:
                                on_token(tok)
                        if chunk.get("done"):
                            break
                    text = "".join(parts).strip()
                else:
                    data = json.loads(resp.read().decode("utf-8"))
                    if "error" in data:
                        return AIResponse(
                            ok=False,
                            provider="ollama",
                            model=model,
                            error=str(data["error"]),
                        )
                    text = (data.get("message") or {}).get("content", "").strip()
            if not text:
                return AIResponse(
                    ok=False,
                    provider="ollama",
                    model=model,
                    error="Model returned an empty response.",
                )
            return AIResponse(ok=True, text=text, model=model, provider="ollama")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            return AIResponse(
                ok=False,
                provider="ollama",
                model=model,
                error=f"Ollama HTTP {exc.code}: {detail or exc.reason}",
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return AIResponse(
                ok=False,
                provider="ollama",
                model=model,
                error=(
                    f"AI backend offline — Ollama is not reachable at {self.config.ollama_url}. "
                    "Start Ollama and pull a lightweight model like `llama3.2:3b`, "
                    f"or configure another endpoint in Settings. ({exc})"
                ),
            )
        except json.JSONDecodeError as exc:
            return AIResponse(
                ok=False,
                provider="ollama",
                model=model,
                error=f"Invalid JSON from Ollama: {exc}",
            )

    def _chat_openai_compatible(
        self,
        system_prompt: str,
        messages: List[Dict[str, str]],
        image_base64: Optional[str] = None,
    ) -> AIResponse:
        base = self.config.openai_base_url.rstrip("/")
        model = self.config.openai_model.strip()
        if not base or not model:
            return AIResponse(
                ok=False,
                provider="openai_compatible",
                error="Configure both Base URL and Model in Settings for the OpenAI-compatible backend.",
            )

        payload_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        for idx, msg in enumerate(messages):
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if image_base64 and idx == len(messages) - 1 and role == "user":
                payload_messages.append(
                    {
                        "role": role,
                        "content": [
                            {"type": "text", "text": content},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"},
                            },
                        ],
                    }
                )
            else:
                payload_messages.append({"role": role, "content": content})

        payload = {
            "model": model,
            "messages": payload_messages,
            "temperature": float(self.config.temperature),
            "max_tokens": int(self.config.max_tokens),
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if self.config.openai_api_key.strip():
            headers["Authorization"] = f"Bearer {self.config.openai_api_key.strip()}"

        url = f"{base}/chat/completions"
        try:
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=self.config.timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if not choices:
                return AIResponse(
                    ok=False,
                    provider="openai_compatible",
                    model=model,
                    error="Endpoint returned no choices.",
                )
            text = ((choices[0].get("message") or {}).get("content") or "").strip()
            if not text:
                return AIResponse(
                    ok=False,
                    provider="openai_compatible",
                    model=model,
                    error="Endpoint returned an empty reply.",
                )
            return AIResponse(
                ok=True, text=text, model=model, provider="openai_compatible"
            )
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            return AIResponse(
                ok=False,
                provider="openai_compatible",
                model=model,
                error=f"API HTTP {exc.code}: {detail or exc.reason}",
            )
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return AIResponse(
                ok=False,
                provider="openai_compatible",
                model=model,
                error=f"Could not reach {base}: {exc}",
            )
