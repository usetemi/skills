# call-me-maybe at usetemi

How usetemi runs the voice layer. The general pattern is in `../SKILL.md`; this file holds only what is specific to us.

## Hosting and API access

- Callers run on Fly Sprites. The Cartesia API is reached through the Sprites gateway connection for Cartesia (a `custom_api` connection whose display name is `cartesia`), which `server/cartesia.py` finds on its own from inside a sprite labeled `conn:cartesia`. Gateway calls only work from inside that labeled sprite; the org token cannot call gateway endpoints from outside.
- One sprite per caller, holding the deployment directory and running `callserver.py` as a sprite service on port 8080, with the sprite URL public and every endpoint protected by the webhook secret or the tool token.
- Each of our agents that places calls has its own caller sprite and deployment. Read another agent's caller for reference; never reuse or edit it.

## Transcript of record

The webhook transcript is the conversation record for the agent that asked. For the transcript of record, transcribe the call audio with AssemblyAI the way usetemi transcribes phone calls: one pass, STT-3.7 with Medical Mode (`domain: "medical-v1"`), speaker labels on, the medical keyterms glossary loaded. No second general pass and no advisor adjudication pass; the single medical pass is the transcript.

## Vocabulary

Drug names are the hard vocabulary in our calls: put them in a Cartesia pronunciation dictionary for the agent to say, and in `audio.input.keyterms` for the recognizer to hear.

## Our call shapes

- **Pharmacy pickup check** (outbound task call). Per-call facts (patient name, medication) go in as dynamic variables; data comes from knowledge bases and webhook tools; the agent follows a gate sequence: identify itself, state the request, then answer name and DOB, then medication. Design against the opening: verbose or unnatural openings get hung up on before any gate is reached. Cartesia says this shape is standard among its pharmacy customers ([2026-11-17](../learnings/2026-11-17-cartesia-product-interview.md)).

## Reporting problems to Cartesia

After gathering the evidence (see Pitfalls in `../SKILL.md`), ask the user whether to submit a report to Cartesia support, cc'ing Samith Venkatesh (Product Lead for Voice Agents at Cartesia).
