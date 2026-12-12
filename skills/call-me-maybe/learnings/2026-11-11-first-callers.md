# 2026-11-10/11: first two callers on this pattern

The pattern in `../SKILL.md` was first proven by two production callers.

- **Storyworthy coach.** A nightly call that interviews the user about their day and shapes a one-minute story. The advisor variant: Fable behind `start_advisor` / `fetch_updates` webhook tools, webhook transcripts stored per call. Its code was the reference for `server/`.
- **Cold-drip tutor.** A one-off, instructions-only agent built and called within the hour to teach the user about the coffee brewer in front of them.

What these builds taught, now stated as rules in `../SKILL.md` or enforced in `server/`:

- The webhook and calls paths have no `/v1`; tools and agents do.
- `inactivity_end_call_secs` above 240 is rejected; a `required` dynamic-variable parameter rejects the tool.
- Attach steps can fail silently, so every build ends with a readback.
- A single gateway stall lost one end-to-end advisor note before retries were added.
- The sprite network path drops long-lived WebSockets after one to two minutes (verified against an echo server), so the simulated-caller client runs off the sprite.
- There is no tool-test API; `/v1/agents/tools/{id}/test` 404s in every shape tried.

At the time the storyworthy agent ran with `end_call` disabled. The fenced `end_call` in `../SKILL.md` replaced that later.
