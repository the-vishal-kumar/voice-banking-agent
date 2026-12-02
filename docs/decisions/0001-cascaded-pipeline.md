# 1. Cascaded pipeline, not one speech-to-speech model

Status: accepted, 1 Dec 2026

## Context
A voice agent can be built two ways: a cascade (speech to text, then an LLM with tools, then text to speech), or one realtime model that takes audio in and gives audio out. Banking support needs strict control over what the agent can do, Indian languages, and a way to see where time goes.

## Options
- **Speech-to-speech model.** Lowest latency and natural prosody. Harder to enforce rules between hearing and acting; one vendor for every language; one opaque latency number.
- **Cascade.** Each stage is replaceable and measurable. The authentication gate and tool permissions sit in our code between the stages. Costs 100–300 ms more per turn and more moving parts.

## Decision
Cascade. The bank's rules (no sensitive tool before authentication, spoken confirmation before blocking a card, which arrives with the card-block tool in the banking phase) must be enforced by code, not by a prompt, and the cascade gives us a place to put that code. Per-stage latency is also what Round 2-style debugging needs.

## Revisit when
A speech-to-speech model supports tool calls with a reliable gate in front of them and Hindi quality matches the cascade. The agent's tool layer doesn't change if we switch.
