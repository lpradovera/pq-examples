#!/usr/bin/env python3
"""
Example 1: a "soft" maximum call duration for a SignalWire AI Agent.

After SOFT_LIMIT_SECONDS the agent is told, privately, to start wrapping up:
it finishes the current answer, offers to help with one last quick thing,
says goodbye and hangs up. The caller is never cut off mid-sentence.

How it works
  1. When SignalWire fetches this agent's SWML for a new call, the request
     carries the call ID. We start a timer for that call.
  2. When the timer fires, we call the REST Calling API command
     `calling.ai_message` with role "system". That adds an instruction to the
     live AI conversation that the caller does not hear. The agent acts on it
     at its next turn.
  3. Backstop: the AI parameter `hard_stop_time` ends the AI session
     GRACE_SECONDS after the soft limit, in case the caller keeps talking.
     `hard_stop_prompt` gives the agent its final line.

Environment
  SIGNALWIRE_SPACE        your Space host, e.g. example.signalwire.com
  SIGNALWIRE_PROJECT_ID   project ID (REST username)
  SIGNALWIRE_API_TOKEN    API token with the Calling scope (REST password)
  SOFT_LIMIT_SECONDS      when to start wrapping up (default 300 = 5 min)
  GRACE_SECONDS           extra time before the hard stop (default 90)

Run:  python soft_timeout_agent.py   (serves SWML on http://0.0.0.0:3000/)
"""

import logging
import os
import threading

import requests
from signalwire_agents import AgentBase
from signalwire_agents.core.function_result import SwaigFunctionResult

log = logging.getLogger("soft_timeout")
logging.basicConfig(level=logging.INFO)

SOFT_LIMIT_SECONDS = int(os.getenv("SOFT_LIMIT_SECONDS", "300"))
GRACE_SECONDS = int(os.getenv("GRACE_SECONDS", "90"))

# What the agent is told, privately, when the soft limit is reached.
WRAP_UP_INSTRUCTION = (
    "TIME CHECK: this call has reached its time limit. Start wrapping up now. "
    "Finish answering the caller's current question briefly. Do not start any new topic. "
    "Then ask if there is one last quick thing you can help with. "
    "If there is nothing else, or once that is answered, thank the caller for calling Payquad, "
    "say goodbye, and call the end_call function. "
    "Do not tell the caller about a time limit; just close the call politely."
)

# What the agent is told if the hard stop is reached anyway.
HARD_STOP_PROMPT = (
    "The call must end now. In one short sentence, thank the caller for calling Payquad, "
    "tell them they can call back any time, and say goodbye."
)


class SoftTimeoutAgent(AgentBase):
    def __init__(self):
        super().__init__(name="payquad-soft-timeout", route="/")

        self.prompt_add_section(
            "Role",
            "You are the Payquad virtual assistant. You help residents with questions about "
            "paying rent and other charges through Payquad. Keep answers short and conversational: "
            "this is a phone call.",
        )
        self.prompt_add_section(
            "Ending the call",
            bullets=[
                "When the caller has nothing else, say a short goodbye and call end_call.",
                "If you receive a TIME CHECK instruction, follow it right away.",
            ],
        )
        self.add_language("English", "en-US", "rime.spore")

        # Backstop: the AI session ends GRACE_SECONDS after the soft limit.
        self.set_params({
            "hard_stop_time": f"{SOFT_LIMIT_SECONDS + GRACE_SECONDS}s",
            "hard_stop_prompt": HARD_STOP_PROMPT,
        })
        # After the AI session ends (hard stop or otherwise), hang up.
        self.add_post_ai_verb("hangup", {})

        self._timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    # --- 1. Start a timer when the call's SWML is requested -----------------

    def on_swml_request(self, request_data=None, callback_path=None, request=None):
        call_id = ((request_data or {}).get("call") or {}).get("call_id")
        if call_id:
            self._start_timer(call_id)
        return super().on_swml_request(request_data, callback_path, request)

    def _start_timer(self, call_id: str) -> None:
        with self._lock:
            if call_id in self._timers:  # SWML fetched twice for the same call
                return
            timer = threading.Timer(SOFT_LIMIT_SECONDS, self._send_wrap_up, args=(call_id,))
            timer.daemon = True
            self._timers[call_id] = timer
        timer.start()
        log.info("call %s: wrap-up scheduled in %ss", call_id, SOFT_LIMIT_SECONDS)

    # --- 2. When it fires, inject a private instruction into the live AI ----

    def _send_wrap_up(self, call_id: str) -> None:
        with self._lock:
            self._timers.pop(call_id, None)
        try:
            resp = requests.post(
                f"https://{os.environ['SIGNALWIRE_SPACE']}/api/calling/calls",
                auth=(os.environ["SIGNALWIRE_PROJECT_ID"], os.environ["SIGNALWIRE_API_TOKEN"]),
                json={
                    "command": "calling.ai_message",
                    "id": call_id,
                    "params": {"role": "system", "message_text": WRAP_UP_INSTRUCTION},
                },
                timeout=10,
            )
        except requests.RequestException as exc:
            log.error("call %s: wrap-up request failed: %s", call_id, exc)
            return
        if resp.status_code == 422 and "call_already_ended" in resp.text:
            log.info("call %s: already ended before the soft limit", call_id)
        elif resp.ok:
            log.info("call %s: wrap-up instruction sent", call_id)
        else:
            log.error("call %s: wrap-up rejected: %s %s", call_id, resp.status_code, resp.text)

    # --- The agent ends the call itself once it has said goodbye -----------

    @AgentBase.tool(
        name="end_call",
        description="Hang up the call. Use only after you have said goodbye to the caller.",
        parameters={"type": "object", "properties": {}},
    )
    def end_call(self, args, raw_data):
        # post_process=True: the agent finishes speaking before the hangup runs.
        return SwaigFunctionResult("Goodbye.", post_process=True).hangup()


agent = SoftTimeoutAgent()

if __name__ == "__main__":
    agent.run()
