# Owner-decision relay: the contract with ops_relay

Status: proposed by foundry-lab, 2026-12-08. Design: `docs/plans/2026-12-08-owner-decision-relay-design.md`
in foundry-lab. ops_relay owns Telegram and builds its half; foundry holds no Telegram token and never edits
ops_relay.

## The flow

```
project agent --owner_watch.py ask--> cpmail (label owner-decision) --> ops_relay
ops_relay --Telegram--> owner
ops_relay --cpmail (label owner-delivered)--> project      when Telegram accepted the message
ops_relay --cpmail (label owner-answer)-->    project      when the owner taps an option
owner_watch.py status / scan (in the project, or the hourly timer) read those replies
```

## 1. The ask (project to ops_relay)

- `cpmail send --to ops_relay --label owner-decision --dedupe-key owner-decision:<project>:<id>`
- Subject: `Owner decision: <project>: <question>` (cut to 200 characters).
- Body: a short human summary, then exactly one fenced block:

````
```owner_decision.v1
{"id": "3f2a9c01b7de", "project": "proj_a", "question": "Ship the new pricing page?",
 "options": ["Ship now", "Hold a week"], "default_index": 2, "class": "irreversible",
 "preauthorised": null, "meanwhile": "Carry on with the checkout fixes", "ref": null,
 "asked_at": "2026-12-08T10:00:00Z", "reply_to": "proj_a"}
```
````

| Field | Meaning |
|---|---|
| `id` | Stable per project and question (12 hex characters by default). Echo it back. |
| `options` | 2 to 4 strings, each at most 40 characters: one Telegram button each. |
| `default_index` | 1-based index of the recommended option. Show it as the default. |
| `class` | `reversible` or `irreversible`. Show it to the owner. |
| `preauthorised` | `null`, or the owner's own earlier words authorising the default for this ask. Show it. |
| `meanwhile` | What the project carries on with while it waits. |
| `reply_to` | The cpmail project that receives the replies. |

## 2. What ops_relay does

1. On mail labelled `owner-decision`: send the owner one Telegram message with the question, the options as
   buttons, the default, the class (and the pre-authorisation quote, if any).
2. When Telegram accepts that message, send `reply_to` a `owner-delivered` reply:

   ````
   cpmail send --to <reply_to> --label owner-delivered --source-type tool_output \
     --subject "Owner decision delivered: <id>"
   ```owner_delivered.v1
   {"id": "<id>", "delivered_at": "<UTC ISO 8601>"}
   ```
   ````

3. When the owner taps an option, send `reply_to` a `owner-answer` reply:

   ````
   ```owner_answer.v1
   {"id": "<id>", "option_index": 2, "answered_at": "<UTC ISO 8601>"}
   ```
   ````

   `option_index` is 1-based and must be within the ask's options; anything else is ignored.
4. Append `~/.local/state/owner-watch/digest.txt` (respecting `XDG_STATE_HOME`), when it is non-empty, to the
   existing hourly status digest. The file holds at most 12 plain-text lines and is empty when nothing is new or
   due.

Only replies whose cpmail sender is `ops_relay` are honoured. The asking project never needs to read or ack
the replies for them to count: `owner_watch.py` reads them without changing their read state, from the inbox and
from `.acked/`.

## 3. The default rule (owner-stated, 2026-12-08)

| Class | Owner answered | Delivery confirmed, no answer | No delivery confirmation |
|---|---|---|---|
| reversible | take the chosen option | the default is allowed from the moment the ask is sent; no reminder | default allowed; after 48 h the scan reports "relay not picked up" |
| irreversible | take the chosen option | wait for ever; the scan reminds every 72 h | wait; after 48 h "relay not picked up" |
| irreversible, pre-authorised | take the chosen option | as reversible: default allowed at once | default allowed; after 48 h "relay not picked up" |

Silence never moves an irreversible ask. A reversible or pre-authorised ask acts on its default at once; if the
owner later answers differently, the answer wins and the project changes course, so a late `owner-answer` still
matters. The `owner-delivered` reply is what clears the 48 h "relay not picked up" finding for every class and
starts the 72 h reminder cycle for an irreversible ask.
