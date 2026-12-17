#!/usr/bin/env python3
"""
Example 2: when the caller asks for a human, switch to a second AI context
that takes a callback request: the caller's name, callback number and
reference numbers.

How it works
  - The agent uses two contexts:
      "default"   the normal assistant
      "callback"  a focused intake flow with its own instructions and tools
  - In "default", the only way out is the request_human function. The prompt
    tells the agent to call it as soon as the caller asks for a person.
    request_human returns a `change_context` action, so the switch is made by
    our code, not left to the model's judgment.
  - request_human also reads the caller ID from the call and passes it on,
    so the agent can offer it as the callback number instead of asking cold.
  - In "callback", the agent can only call save_callback_request, which
    validates the details, stores them, and moves to the closing step.

Where to plug in your systems: save_callback_request currently appends to
callback_requests.jsonl. Replace _store() with a call to your CRM or
ticketing system.

Run:  python human_handoff_agent.py   (serves SWML on http://0.0.0.0:3000/)
"""

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from signalwire_agents import AgentBase
from signalwire_agents.core.function_result import SwaigFunctionResult

log = logging.getLogger("human_handoff")
logging.basicConfig(level=logging.INFO)

STORE_PATH = Path(__file__).with_name("callback_requests.jsonl")


class HumanHandoffAgent(AgentBase):
    def __init__(self):
        super().__init__(name="payquad-human-handoff", route="/")

        # Base prompt: applies in every context.
        self.prompt_add_section(
            "Personality",
            "You are the Payquad virtual assistant, speaking with a resident on the phone. "
            "Be warm and brief. Ask one question at a time.",
        )
        self.add_language("English", "en-US", "rime.spore")

        contexts = self.define_contexts()

        # --- Context 1: the normal assistant --------------------------------
        default = contexts.add_context("default")
        default.add_step("assist") \
            .set_text(
                "Help the caller with questions about paying rent and other charges through Payquad. "
                "If the caller asks for a person, a human, an agent, a representative, or to speak "
                "with someone, call request_human right away. Do not try to talk them out of it "
                "and do not ask why first. "
                "When the caller has nothing else, say goodbye and call end_call."
            ) \
            .set_functions(["request_human", "end_call"])

        # --- Context 2: callback intake -------------------------------------
        callback = contexts.add_context("callback")
        callback.add_step("collect_details") \
            .set_text(
                "The caller wants a person. Explain that a Payquad team member will call them back, "
                "and that you will take a few details so they don't have to repeat themselves. "
                "Collect, one at a time:\n"
                "1. Their full name. Ask them to spell the last name.\n"
                "2. The best callback number. If a caller ID number was provided, offer it: "
                "'Is the number you're calling from the best one to reach you?'\n"
                "3. Any reference numbers: Payquad account or resident ID, property and unit, "
                "payment confirmation number, or a previous ticket number. "
                "They may have several, or none.\n"
                "4. In one sentence, what they need help with. Use what they already told you; "
                "don't make them repeat it.\n"
                "Read the name, number and references back to confirm, then call save_callback_request."
            ) \
            .set_step_criteria("save_callback_request has succeeded.") \
            .set_functions(["save_callback_request"])

        callback.add_step("wrap_up") \
            .set_text(
                "Tell the caller their request is logged and a team member will call them back. "
                "Ask if there is anything else; if not, say goodbye and call end_call."
            ) \
            .set_functions(["end_call"])

    # --- Switch to the callback context -------------------------------------

    @AgentBase.tool(
        name="request_human",
        description="The caller asked to speak with a person. Starts taking a callback request.",
        parameters={"type": "object", "properties": {}},
    )
    def request_human(self, args, raw_data):
        caller_number = (raw_data or {}).get("caller_id_num") or ""
        if caller_number:
            note = f"The caller is calling from {caller_number}; offer it as the callback number."
        else:
            note = "No caller ID is available; ask for the callback number."
        return (
            SwaigFunctionResult(f"Switching to callback intake. {note}")
            .update_global_data({"caller_number": caller_number})
            .swml_change_context("callback")
        )

    # --- Save the callback request ------------------------------------------

    @AgentBase.tool(
        name="save_callback_request",
        description="Save the caller's callback request once name, number and references are confirmed.",
        parameters={
            "type": "object",
            "properties": {
                "full_name": {"type": "string", "description": "Caller's full name"},
                "callback_number": {"type": "string", "description": "Best number to call back, digits"},
                "references": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Reference numbers the caller gave (account/resident ID, unit, "
                                   "payment confirmation, ticket number). Empty if none.",
                },
                "reason": {"type": "string", "description": "One sentence on what the caller needs"},
            },
            "required": ["full_name", "callback_number", "reason"],
        },
    )
    def save_callback_request(self, args, raw_data):
        digits = re.sub(r"\D", "", args.get("callback_number", ""))
        if len(digits) == 10:
            digits = "1" + digits
        if len(digits) != 11:
            return SwaigFunctionResult(
                "That callback number doesn't look complete. Ask the caller for it again, "
                "including the area code."
            )

        request = {
            "received_at": datetime.now(timezone.utc).isoformat(),
            "call_id": (raw_data or {}).get("call_id"),
            "caller_id": (raw_data or {}).get("caller_id_num"),
            "full_name": args.get("full_name", "").strip(),
            "callback_number": "+" + digits,
            "references": [r.strip() for r in args.get("references") or [] if r.strip()],
            "reason": args.get("reason", "").strip(),
        }
        self._store(request)

        return (
            SwaigFunctionResult("The callback request is saved.")
            .swml_change_step("wrap_up")
        )

    def _store(self, request: dict) -> None:
        """Replace with your CRM or ticketing system."""
        with STORE_PATH.open("a") as f:
            f.write(json.dumps(request) + "\n")
        log.info("callback request saved: %s", request)

    # --- Hang up after goodbye ----------------------------------------------

    @AgentBase.tool(
        name="end_call",
        description="Hang up the call. Use only after you have said goodbye to the caller.",
        parameters={"type": "object", "properties": {}},
    )
    def end_call(self, args, raw_data):
        return SwaigFunctionResult("Goodbye.", post_process=True).hangup()


agent = HumanHandoffAgent()

if __name__ == "__main__":
    agent.run()
