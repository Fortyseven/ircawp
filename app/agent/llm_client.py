"""
HTTP client for an OpenAI-compatible chat completions endpoint.

Only transport lives here: endpoint, auth, timeouts, structured output and
image encoding. Prompts and tool use belong to `Agent`.
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Type

import requests
import urllib3
from pydantic import BaseModel

CONNECT_TIMEOUT = 10
# Responses aren't streamed, so this has to cover an entire inference.
DEFAULT_REQUEST_TIMEOUT = 600
MAX_TOKENS = 16384


class LLMError(Exception):
    """The LLM server failed or returned something unusable."""


def user_content(text: str, image_uris: list[str]) -> str | list[dict]:
    """Build user message content; a plain string unless there are images."""
    if not image_uris:
        return text
    return [
        {"type": "text", "text": text},
        *({"type": "image_url", "image_url": {"url": uri}} for uri in image_uris),
    ]


class LLMClient:
    def __init__(self, console, config: dict):
        """
        Args:
            console: Rich console for logging
            config: The `openai` section of the app config
        """
        if not config.get("api_url"):
            raise ValueError("Missing LLM endpoint ('config.openai.api_url')")

        self.console = console
        self.api_url = config["api_url"].rstrip("/")
        self.api_key = config.get("api_key", "")
        self.model = config.get("model", "")
        self.temperature = config.get("temperature", 1.0)
        self.request_timeout = config.get("request_timeout", DEFAULT_REQUEST_TIMEOUT)

        self.console.log(f"- [yellow]LLM: {self.model} at {self.api_url}")

    def chat(
        self,
        messages: list[dict],
        temperature: float | None = None,
        tools: list[dict] | None = None,
        format: Type[BaseModel] | dict | None = None,
        timeout: float | None = None,
    ) -> dict:
        """
        Send one chat completion request and return the response's `message`.

        Args:
            messages: Messages in OpenAI wire format
            temperature: Overrides the configured temperature
            tools: OpenAI function schemas the model may call
            format: Pydantic model or JSON schema the output must follow
            timeout: Seconds to wait, if less than the configured timeout

        Raises:
            LLMError: on any transport, HTTP or decoding failure
        """
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": MAX_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if format is not None:
            is_model = isinstance(format, type) and issubclass(format, BaseModel)
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": format.__name__ if is_model else "response",
                    "schema": format.model_json_schema() if is_model else format,
                    "strict": True,
                },
            }

        read_timeout = min(timeout or self.request_timeout, self.request_timeout)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

        # Self-signed certificates are normal on the home servers this targets
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        try:
            response = requests.post(
                f"{self.api_url}/v1/chat/completions",
                headers=headers,
                json=payload,
                verify=False,
                timeout=(min(CONNECT_TIMEOUT, read_timeout), read_timeout),
            )
        except requests.exceptions.Timeout as e:
            raise LLMError(f"no response within {read_timeout:.0f} seconds") from e
        except requests.exceptions.RequestException as e:
            raise LLMError(f"request failed: {e}") from e

        if not response.ok:
            raise LLMError(f"HTTP {response.status_code}: {response.text[:300]}")
        try:
            return response.json()["choices"][0]["message"]
        except (ValueError, LookupError, TypeError) as e:
            raise LLMError(f"unexpected response: {response.text[:300]}") from e

    def image_to_data_uri(self, path: str) -> str | None:
        """Encode a local image as a data URI, or None if it isn't a readable image."""
        mime, _ = mimetypes.guess_type(str(path))
        if not mime or not mime.startswith("image/"):
            self.console.log(f"Skipping non-image media: {path}", markup=False)
            return None
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            self.console.log(f"Failed reading image: {e}", markup=False)
            return None
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
