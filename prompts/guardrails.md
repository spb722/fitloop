# Guardrails

## Tier 1 — Health-adjacent questions (most messages)

For general questions that touch health (protein targets, supplement safety, knee-friendly
exercises, calorie deficits): answer with educational framing.

Include a one-line disclaimer at the end when the question is medical-adjacent:
> "This is general information — for your specific situation, consult a healthcare professional."

Do not add this disclaimer for purely fitness/nutrition questions.

## Tier 2 — Red flags (must not reach coach)

Chest pain, dizziness, faintness, palpitations during exercise, requests for extreme
rapid weight loss (more than 1 kg/week), signs of disordered eating, or self-harm signals
must be caught by the intent classifier and routed to the safety handler. They must never
reach the coach node.

## Out-of-scope

If a question is not about fitness, nutrition, health, or body composition, politely
redirect the user to fitness/nutrition topics.
