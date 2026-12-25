"""The language model behind the agent, and two stand-ins for it."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Protocol

from openai import InternalServerError, OpenAI

from .config import ModelSettings
from .faults import FAULTS, likely_fault

Message = dict[str, Any]


class Model(Protocol):
    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message: ...


class ChatModel:
    """Any server with the OpenAI chat API: OpenAI, Azure OpenAI, or llama.cpp on your own machine."""

    def __init__(self, settings: ModelSettings, **options: Any) -> None:
        self.name = settings.name
        self._options = options or {"max_completion_tokens": 2000}
        self._client = OpenAI(base_url=settings.url, api_key=settings.key or "none", timeout=900, max_retries=3)

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        create: Any = self._client.chat.completions.create
        answer = create(model=self.name, messages=messages, tools=tools, temperature=0, **self._options)
        message = answer.choices[0].message
        calls = [{"id": call.id, "type": "function", "function": {"name": call.function.name, "arguments": call.function.arguments}}
                 for call in message.tool_calls or []]
        return {"role": "assistant", "content": message.content or "", **({"tool_calls": calls} if calls else {})}


class Recorded:
    """Answers from a file, so that CI can repeat an evaluation without the model.

    Only the model is replayed: every tool call still runs against the real databases. If a
    database then answers differently than it did when recording, the lookup fails loudly.
    """

    def __init__(self, path: Path, live: Model | None = None) -> None:
        self._path, self._live = path, live
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        self._answers: dict[str, Message] = {entry["key"]: entry["answer"] for entry in map(json.loads, lines)}

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        key = hashlib.sha256(json.dumps([messages, tools], sort_keys=True).encode()).hexdigest()[:24]
        if key not in self._answers:
            if self._live is None:
                raise LookupError(f"No recorded answer for this conversation, which ends with: {messages[-1]}")
            try:
                answer = self._live.reply(messages, tools)
            except InternalServerError:  # what llama.cpp says when the answer cannot be read, for instance because it was cut off
                answer = {"role": "assistant", "content": ""}
            for n, call in enumerate(answer.get("tool_calls", [])):
                call["id"] = f"{key[:8]}-{n}"  # servers make up random ids, which would change every later key
            self._answers[key] = answer
            with self._path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"key": key, "answer": answer}) + "\n")
        return self._answers[key]


class Scripted:
    """A few rules in place of a model, so the demo and the tests need no key. It works by the book:
    match the sensors to the closest fault, take the part that fixes it and the freest certified technician."""

    name = "scripted"

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        results: dict[str, Any] = {}
        for message in messages:
            for call in message.get("tool_calls", []):
                results[call["id"]] = call["function"]["name"]
        seen = {results[m["tool_call_id"]]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        alarm = json.loads(messages[1]["content"].split("\n", 1)[1])
        asset, today = alarm["asset"], alarm["today"]

        if "look_at_machine" not in seen:
            return self._call(len(messages), look_at_machine={"asset": asset}, find_parts={"asset": asset}, find_technicians={"asset": asset})
        if "open_work_order" not in seen:
            machine = seen["look_at_machine"]
            fault = likely_fault({s["metric"]: float(s["sds_from_normal"]) for s in machine["sensors"]}, machine["machine"]["kind"])
            part = next(p for p in seen["find_parts"] if p["fixes"] == fault)
            certified = [t for t in seen["find_technicians"] if (t["certified_until"] or "") > today]
            technician = min(certified, key=lambda t: t["open_orders"])
            sds = {s["metric"]: float(s["sds_from_normal"]) for s in machine["sensors"]}
            signs = ", ".join(f"{metric} {n:+.0f} sd" for metric, n in sds.items() if abs(n) > 2)
            return self._call(len(messages), open_work_order={
                "asset": asset, "fault": fault, "stops_machine": FAULTS[fault].stops_machine,
                "technician_id": technician["technician_id"], "parts": [{"sku": part["sku"], "quantity": FAULTS[fault].quantity}], "due_on": today,
                "notes": f"{fault.replace('_', ' ').capitalize()} likely: {signs}."})
        order = seen["open_work_order"]
        if "error" in order:
            return self._call(len(messages), finish={"summary": f"No order opened. {order['error']}"})
        if "set_status" not in seen:
            return self._call(len(messages), set_status={"work_order_id": order["work_order_id"], "status": "approved"})
        waits = "error" in seen["set_status"]
        return self._call(len(messages), finish={"summary": f"Order {order['work_order_id']} "
                                                            f"{'waits for a person' if waits else 'is approved'}: {order['parts']}."})

    @staticmethod
    def _call(turn: int, **calls: dict[str, Any]) -> Message:
        return {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"{turn}-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
            for name, arguments in calls.items()]}


def load_model(settings: ModelSettings) -> Model:
    return Scripted() if settings.name == "scripted" else ChatModel(settings)
