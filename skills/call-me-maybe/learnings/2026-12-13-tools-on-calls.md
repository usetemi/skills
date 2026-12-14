# 2026-12-13: tools on calls

Two live test calls to the user from Duet's test caller, whose only tool was a note tool.

- On the second call the user asked whether the agent could use web search and custom tools. It said it couldn't, which was true, and the user was disappointed: they expected a caller that can look things up. Notes and web search are now standard tools on every agent (`../server/standard_tools.py`).
- Cartesia has no built-in web search. The agent readback lists its system tools: `end_call`, `send_dtmf`, `skip_turn`, `voicemail_detection`, `say_verbatim`, `transfer_to_number`. Knowledge base documents and folders are the only other built-in source.
- Exa `/answer` through the Sprites gateway took about 1.4 s (`exa-fast`) and 1.5 s (`exa`) for a weather question, fast enough for an immediate tool with `pre_tool_speech: auto`.
- An agent that placed the call can process it the moment it ends by staying in its turn (`place_call.py --wait`). A Claude Code routine fired from `on_call_end` was the other option, but a routine made from a chat app had no API-token page, so it couldn't be fired from outside.
- Third call, the first with both tools: `web_search` and `take_note` both fired. The search missed, though: the caller asked about a peptide by its number, and the agent rewrote the query to a different peptide's name and answered about that one. The tool now asks for the caller's own words, names and numbers kept exactly, and a repeat when a name wasn't clear.
- On the same call the caller said "we can end the call", and the agent still asked "anything else?" twice. The caller asked that a request to end the call be taken as the answer. The `end_call` fence now says so.
- After the third call the caller asked that the agent stop asking "anything to note before I end?" at all. The wrap-up check is gone: the fence now waits for a goodbye, a request to end, or the caller saying they're done.
- `build_agent.py` used to create tools once and never touch them again, so tool wording changes never reached Cartesia. It now PATCHes each recorded tool on every run. PATCH `/v1/agents/tools/{id}` takes every field except `type` (400 "Invalid input" if sent).
