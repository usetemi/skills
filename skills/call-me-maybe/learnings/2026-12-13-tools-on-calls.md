# 2026-12-13: tools on calls

Two live test calls to the user from Duet's test caller, whose only tool was a note tool.

- On the second call the user asked whether the agent could use web search and custom tools. It said it couldn't, which was true, and the user was disappointed: they expected a caller that can look things up. Notes and web search are now standard tools on every agent (`../server/standard_tools.py`).
- Cartesia has no built-in web search. The agent readback lists its system tools: `end_call`, `send_dtmf`, `skip_turn`, `voicemail_detection`, `say_verbatim`, `transfer_to_number`. Knowledge base documents and folders are the only other built-in source.
- Exa `/answer` through the Sprites gateway took about 1.4 s (`exa-fast`) and 1.5 s (`exa`) for a weather question, fast enough for an immediate tool with `pre_tool_speech: auto`.
- An agent that placed the call can process it the moment it ends by staying in its turn (`place_call.py --wait`). A Claude Code routine fired from `on_call_end` was the other option, but a routine made from a chat app had no API-token page, so it couldn't be fired from outside.
