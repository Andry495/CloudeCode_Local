"""LiteLLM guardrail that records the checks this gateway actually runs.

The window fit and dangerous-tool verdicts live in cloudcode_hooks. This class
does not change the request. It writes those decisions into spend-log metadata
so the admin Guardrails page and Guardrails Monitor show the same process.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from litellm.integrations.custom_guardrail import CustomGuardrail

from cloudcode_hooks import asked_safeguards, body_prompt_tokens, safeguard_results, tool_uses_from_content


def _response_content(response: Any) -> Any:
    if isinstance(response, dict):
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict):
                return message.get("content") or message.get("tool_calls")
        return response.get("content")
    content = getattr(response, "content", None)
    if content is not None:
        return content
    choices = getattr(response, "choices", None)
    if choices:
        message = getattr(choices[0], "message", None)
        if message is not None:
            return getattr(message, "content", None) or getattr(message, "tool_calls", None)
    return None


class CloudCodeLocalGuardrail(CustomGuardrail):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        started = time.time()
        payload = data if isinstance(data, dict) else {}
        asked = asked_safeguards(payload) or bool(payload.get("cloudcode_safeguards"))
        detail = {
            "check": "local-window",
            "model": payload.get("model"),
            "call_type": call_type,
            "prompt_tokens": body_prompt_tokens(payload) if payload else 0,
            "max_tokens": payload.get("max_tokens"),
            "safeguards_requested": asked,
        }
        self.add_standard_logging_guardrail_information_to_request_data(
            guardrail_json_response=detail,
            request_data=payload,
            guardrail_status="success",
            start_time=started,
            end_time=time.time(),
            event_type="pre_call",
        )
        return data

    async def async_post_call_success_hook(self, data, user_api_key_dict, response):
        started = time.time()
        payload = data if isinstance(data, dict) else {}
        asked = bool(payload.get("cloudcode_safeguards")) or asked_safeguards(payload)
        status: Literal["success", "guardrail_flagged"] = "success"
        detail: dict[str, Any] = {"check": "dangerous-tool-use", "safeguards_requested": asked}
        if asked:
            results = safeguard_results(tool_uses_from_content(_response_content(response)))
            detail["safeguard_results"] = results
            flagged = False
            for item in results:
                tool_status = item.get("status") if isinstance(item, dict) else None
                uses = tool_status.get("tool_uses") if isinstance(tool_status, dict) else None
                if isinstance(uses, dict):
                    for verdict in uses.values():
                        if isinstance(verdict, dict) and verdict.get("outcome") == "flagged":
                            flagged = True
            if flagged:
                status = "guardrail_flagged"
        self.add_standard_logging_guardrail_information_to_request_data(
            guardrail_json_response=detail,
            request_data=payload,
            guardrail_status=status,
            start_time=started,
            end_time=time.time(),
            event_type="post_call",
        )
        return response
