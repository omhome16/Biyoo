import json
import re
from urllib.parse import quote

import httpx


async def gemini_turn(client, key, state, messages, tools, emit_text):
    from .providers import Proposal, ProviderError

    if not key:
        raise ProviderError("Gemini needs an API key on the control service.")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", state["model"]):
        raise ProviderError("Gemini needs a model ID such as gemini-3.1-flash-lite.")
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           + quote(state["model"], safe="") + ":streamGenerateContent")
    contents = [{"role": "model" if message["role"] == "assistant" else "user",
                 "parts": [{"text": message["content"]}]} for message in messages]
    for step in state["steps"]:
        call = {"name": step["name"], "args": step["requested_args"]}
        result = {"name": step["name"], "response": {"result": json.dumps(step["result"])[:16_000]}}
        if step.get("provider_id"):
            call["id"] = result["id"] = step["provider_id"]
        contents.extend([
            {"role": "model", "parts": [{"functionCall": call, **(step.get("provider_context") or {})}]},
            {"role": "user", "parts": [{"functionResponse": result}]},
        ])
    payload = {
        "systemInstruction": {"parts": [{"text": state["instruction"]}]},
        "contents": contents,
        "tools": [{"functionDeclarations": [
            {"name": tool["function"]["name"], "description": tool["function"]["description"],
             "parametersJsonSchema": tool["function"]["parameters"]} for tool in tools
        ]}],
        "generationConfig": {"maxOutputTokens": 2048},
    }
    if state["model"].startswith("gemini-3.1-flash-lite"):
        payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
    parts, calls, finish = [], [], None
    try:
        async with client.stream("POST", url, params={"alt": "sse"}, json=payload,
                                 headers={"x-goog-api-key": key}, timeout=httpx.Timeout(45, connect=5)) as response:
            if response.is_error:
                raise ProviderError(f"Gemini returned HTTP {response.status_code}.")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = json.loads(line[5:])
                if chunk.get("error"):
                    raise ProviderError("Gemini reported an error during generation.")
                for candidate in chunk.get("candidates", [])[:1]:
                    finish = candidate.get("finishReason") or finish
                    for part in candidate.get("content", {}).get("parts", []):
                        if call := part.get("functionCall"):
                            signature = {"thoughtSignature": part["thoughtSignature"]} if part.get("thoughtSignature") else None
                            calls.append(Proposal(call["name"], call.get("args", {}), call.get("id", ""), signature))
                        if not part.get("thought") and (text := part.get("text")):
                            parts.append(text)
                            await emit_text(text)
    except httpx.RequestError as exc:
        raise ProviderError("Could not reach Gemini.") from exc
    except (AttributeError, TypeError, KeyError, ValueError) as exc:
        raise ProviderError("Gemini returned an invalid tool call or message.") from exc
    if finish != "STOP":
        raise ProviderError("Gemini did not finish the response normally.")
    if calls:
        if len(calls) != 1 or not isinstance(calls[0].arguments, dict):
            raise ProviderError("Gemini must return one valid tool call per turn.")
        return calls[0]
    if answer := "".join(parts).strip():
        return answer
    raise ProviderError("Gemini returned an empty message.")
