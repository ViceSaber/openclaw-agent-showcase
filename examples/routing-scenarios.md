# Routing Scenarios

This document shows simplified public-safe examples of how different requests may be routed.

---

## Scenario 1 — Casual conversation

**Input type:** short text  
**Characteristics:** low complexity, interactive, low latency preferred

**Likely route:**
- single-agent
- default model tier
- direct reply
- no long-running task state

---

## Scenario 2 — Structured drafting task

**Input type:** text  
**Characteristics:** medium complexity, multi-paragraph output, formatting matters

**Likely route:**
- single-agent or coordinator-led path
- default tier first
- premium tier if reasoning depth is needed
- final formatted text delivery

---

## Scenario 3 — Multi-agent research workflow

**Input type:** text  
**Characteristics:** multiple steps, internal decomposition, quality control needed

**Likely route:**
- coordinator selects multi-agent workflow
- researcher produces intermediate findings
- reviewer checks clarity and consistency
- final owner delivers user-facing output
- task states recorded

---

## Scenario 4 — Voice request with voice reply

**Input type:** voice  
**Characteristics:** short, spoken-style response preferred, end-to-end latency matters

**Likely route:**
- STT first
- concise response generation
- TTS generation
- voice delivery if successful
- text fallback if TTS path fails

---

## Scenario 5 — Provider limit or failure

**Input type:** any  
**Characteristics:** preferred model unavailable, timeout or rate limit hit

**Likely route:**
- fallback model selected
- output shortened if needed
- non-critical workflow steps simplified
- delivery still completes in degraded mode

---

## Scenario 6 — Long-running tracked task

**Input type:** structured request  
**Characteristics:** may take longer than normal conversational response budget

**Likely route:**
- task enters tracked workflow
- states recorded: RECEIVED → RUNNING → RESULT
- optional child-step states recorded
- delivery dedupe / cooldown applied if needed
