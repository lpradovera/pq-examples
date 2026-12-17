# Payquad AI Agent examples

Two SignalWire AI Agents, one per file:

- **`soft_timeout_agent.py`**: after X minutes, the agent wraps up the call politely.
- **`human_handoff_agent.py`**: when the caller asks for a person, the agent takes their name, callback number and reference numbers.

## Run

```bash
pip install -r requirements.txt
python soft_timeout_agent.py        # or human_handoff_agent.py
```

The agent listens on port 3000. Expose it over HTTPS (e.g. ngrok) and set it as a phone number's **SWML webhook**. The login it prints on startup goes in the URL: `https://user:pass@your-host/`.

## 1. Soft time limit

```
call starts ──► timer starts
   ...
X minutes  ──► agent gets a private "start wrapping up" note
               → finishes its answer, offers one last thing, says goodbye, hangs up
X + 90 s   ──► hard stop if the call is still going
```

The private note is sent with the REST command `calling.ai_message`. The caller doesn't hear it.

Settings (environment variables):

| Name | What | Default |
|---|---|---|
| `SIGNALWIRE_SPACE` | e.g. `example.signalwire.com` | required |
| `SIGNALWIRE_PROJECT_ID` | Project ID | required |
| `SIGNALWIRE_API_TOKEN` | API token with **Calling** scope | required |
| `SOFT_LIMIT_SECONDS` | When to start wrapping up | `300` |
| `GRACE_SECONDS` | Time before the hard stop | `90` |

To test it, set `SOFT_LIMIT_SECONDS=60` and stay on the line.

<details>
<summary><b>Full SWML</b> (what the agent serves, with defaults: 300 s + 90 s)</summary>

```yaml
version: 1.0.0
sections:
  main:
    - answer: {}
    - ai:
        prompt:
          pom:
            - title: Role
              body: >-
                You are the Payquad virtual assistant. You help residents with questions
                about paying rent and other charges through Payquad. Keep answers short
                and conversational: this is a phone call.
            - title: Ending the call
              bullets:
                - When the caller has nothing else, say a short goodbye and call end_call.
                - If you receive a TIME CHECK instruction, follow it right away.
        params:
          hard_stop_time: 390s          # SOFT_LIMIT_SECONDS + GRACE_SECONDS
          hard_stop_prompt: >-
            The call must end now. In one short sentence, thank the caller for calling
            Payquad, tell them they can call back any time, and say goodbye.
        languages:
          - name: English
            code: en-US
            voice: rime.spore
        SWAIG:
          defaults:
            web_hook_url: https://user:pass@your-host/swaig/
          functions:
            - function: end_call
              description: Hang up the call. Use only after you have said goodbye to the caller.
              parameters:
                type: object
                properties: {}
    - hangup: {}
```

The soft limit isn't in the SWML. At 300 s the server sends this to the live call:

```
POST https://<space>.signalwire.com/api/calling/calls
Authorization: Basic <project_id:api_token>
```
```json
{
  "command": "calling.ai_message",
  "id": "<call_id>",
  "params": {
    "role": "system",
    "message_text": "TIME CHECK: this call has reached its time limit. Start wrapping up now. Finish answering the caller's current question briefly. Do not start any new topic. Then ask if there is one last quick thing you can help with. If there is nothing else, or once that is answered, thank the caller for calling Payquad, say goodbye, and call the end_call function. Do not tell the caller about a time limit; just close the call politely."
  }
}
```

`end_call` returns `{"response": "Goodbye.", "post_process": true, "action": [{"hangup": true}]}`, so the agent finishes speaking before it hangs up.

</details>

## 2. "Can I talk to a person?"

```
default context ── caller asks for a human ──► request_human()
                                                     │
callback context ◄───────────────────────────────────┘
   asks for: name, callback number (offers caller ID), reference numbers, reason
   reads them back ──► save_callback_request() ──► goodbye
```

Each request is saved to `callback_requests.jsonl`. To send it to your CRM or ticketing system, edit `_store()`.

<details>
<summary><b>Full SWML</b></summary>

```yaml
version: 1.0.0
sections:
  main:
    - answer: {}
    - ai:
        prompt:
          pom:
            - title: Personality
              body: >-
                You are the Payquad virtual assistant, speaking with a resident on the
                phone. Be warm and brief. Ask one question at a time.
          contexts:
            default:
              steps:
                - name: assist
                  text: >-
                    Help the caller with questions about paying rent and other charges
                    through Payquad. If the caller asks for a person, a human, an agent,
                    a representative, or to speak with someone, call request_human right
                    away. Do not try to talk them out of it and do not ask why first.
                    When the caller has nothing else, say goodbye and call end_call.
                  functions: [request_human, end_call]
            callback:
              steps:
                - name: collect_details
                  text: |-
                    The caller wants a person. Explain that a Payquad team member will call them back, and that you will take a few details so they don't have to repeat themselves. Collect, one at a time:
                    1. Their full name. Ask them to spell the last name.
                    2. The best callback number. If a caller ID number was provided, offer it: 'Is the number you're calling from the best one to reach you?'
                    3. Any reference numbers: Payquad account or resident ID, property and unit, payment confirmation number, or a previous ticket number. They may have several, or none.
                    4. In one sentence, what they need help with. Use what they already told you; don't make them repeat it.
                    Read the name, number and references back to confirm, then call save_callback_request.
                  step_criteria: save_callback_request has succeeded.
                  functions: [save_callback_request]
                - name: wrap_up
                  text: >-
                    Tell the caller their request is logged and a team member will call
                    them back. Ask if there is anything else; if not, say goodbye and
                    call end_call.
                  functions: [end_call]
        languages:
          - name: English
            code: en-US
            voice: rime.spore
        SWAIG:
          defaults:
            web_hook_url: https://user:pass@your-host/swaig/
          functions:
            - function: request_human
              description: The caller asked to speak with a person. Starts taking a callback request.
              parameters:
                type: object
                properties: {}
            - function: save_callback_request
              description: >-
                Save the caller's callback request once name, number and references
                are confirmed.
              parameters:
                type: object
                properties:
                  full_name:
                    type: string
                    description: Caller's full name
                  callback_number:
                    type: string
                    description: Best number to call back, digits
                  references:
                    type: array
                    items:
                      type: string
                    description: >-
                      Reference numbers the caller gave (account/resident ID, unit,
                      payment confirmation, ticket number). Empty if none.
                  reason:
                    type: string
                    description: One sentence on what the caller needs
                required: [full_name, callback_number, reason]
            - function: end_call
              description: Hang up the call. Use only after you have said goodbye to the caller.
              parameters:
                type: object
                properties: {}
```

What the functions send back to switch contexts and steps:

```jsonc
// request_human (caller ID read from the call)
{
  "response": "Switching to callback intake. The caller is calling from +14165550123; offer it as the callback number.",
  "action": [
    { "set_global_data": { "caller_number": "+14165550123" } },
    { "change_context": "callback" }
  ]
}

// save_callback_request, number OK
{ "response": "The callback request is saved.", "action": [{ "change_step": "wrap_up" }] }

// save_callback_request, number incomplete (stays in collect_details)
{ "response": "That callback number doesn't look complete. Ask the caller for it again, including the area code." }
```

</details>

Want a live transfer instead? Return `SwaigFunctionResult(...).connect("+1XXXXXXXXXX")` from `request_human`.
