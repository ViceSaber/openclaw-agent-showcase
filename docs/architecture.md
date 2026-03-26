# Architecture Overview

This repository is a public-safe showcase of a **multi-agent voice + messaging system** built around practical AI application engineering concerns:

- multi-agent orchestration
- voice interaction pipelines
- model routing
- task lifecycle tracking
- delivery coordination
- fallback and cost control

It is **not** a full production dump. Private prompts, credentials, user data, and proprietary workflow details are intentionally excluded.

---

## 1. Design goals

The system is designed around five practical goals:

1. **Make workflows explicit**
   - agent roles should have clear responsibilities
   - handoffs should be structured rather than ad hoc

2. **Support voice-first and message-first interaction**
   - users may enter through text or voice
   - voice requests should feed into the same workflow backbone as text

3. **Route work to the right model**
   - not every request needs the same model
   - quality, latency, and cost should be balanced intentionally

4. **Keep long-running work observable**
   - task state should be visible
   - retries, stale runs, and duplicate delivery risks should be manageable

5. **Stay safe for public sharing**
   - architecture and engineering patterns should be visible
   - production internals should stay private

---

## 2. High-level system shape

```text
User Message / Voice
  → Ingress Layer
    → Speech-to-Text (if voice)
      → Context Assembly
        → Router
          → Agent Workflow / Handoff
            → Model Invocation
              → Response Assembly
                → Text-to-Speech (optional)
                  → Delivery Layer
                    → Status Ledger / Monitoring
```

This showcase focuses primarily on the **middle system layers**: routing, orchestration, reliability, and operational control.

---

## 3. Core components

### 3.1 Ingress layer
Responsible for receiving inbound user input from messaging or voice channels.

Typical responsibilities:
- normalize inbound events
- detect message type
- attach lightweight metadata for downstream routing
- reject malformed input when needed

### 3.2 Speech-to-text layer
Used when the user sends voice input.

Typical responsibilities:
- convert audio into text
- capture confidence / failure state where available
- normalize transcripts into the same downstream path as text input

### 3.3 Context assembly
Builds the minimum useful context for the next step.

Typical responsibilities:
- fetch recent conversation state
- attach task-relevant metadata
- avoid oversupplying context
- support degraded mode when context sources are unavailable

A key engineering constraint here is **cost discipline**: context should be useful, not bloated.

### 3.4 Router
The router decides how a request should be handled.

Typical routing dimensions:
- casual reply vs structured task
- single-agent vs multi-agent workflow
- text-only vs voice-output response
- default model vs premium model vs fallback model
- direct completion vs long-running tracked job

### 3.5 Agent workflow / handoff layer
This layer handles task decomposition and collaboration.

Typical responsibilities:
- assign workflow role or agent role
- enforce handoff boundaries
- decide who owns final delivery
- prevent duplicate or conflicting visible replies
- track intermediary and terminal states

### 3.6 Model invocation layer
This layer talks to the selected model or provider.

Typical responsibilities:
- call the chosen model endpoint
- apply timeout / retry / fallback policy
- route tasks by quality / speed / budget requirements
- capture usage and failure metadata
- degrade gracefully when premium paths fail

### 3.7 Response assembly
Builds the final user-facing result.

Typical responsibilities:
- collect outputs from previous steps
- apply formatting rules
- respect final-speaker ownership
- avoid leaking internal workflow details
- prepare optional TTS output if needed

### 3.8 Text-to-speech layer
Used when the system should answer in voice form.

Typical responsibilities:
- generate speech from text
- choose voice profile / delivery format
- convert into platform-supported audio formats
- support fallback to text when TTS fails

### 3.9 Delivery layer
Responsible for getting the result back to the user.

Typical responsibilities:
- reply to the originating channel
- attach media when required
- avoid duplicate sends
- apply cooldown / dedupe rules
- record success or failure outcomes

### 3.10 Status ledger / monitoring
A lightweight state-tracking layer is critical for long-running workflows.

Typical responsibilities:
- append task lifecycle events
- maintain current task snapshots
- detect stale or stuck tasks
- support delivery dedupe
- support heartbeat / watchdog style maintenance

---

## 4. Example workflow patterns

### 4.1 Simple text reply
```text
User text
  → ingress
  → context assembly
  → router selects direct single-agent path
  → model invocation
  → response assembly
  → delivery
```

### 4.2 Voice request with voice response
```text
User voice
  → ingress
  → speech-to-text
  → context assembly
  → router selects voice-capable path
  → model invocation
  → response assembly
  → text-to-speech
  → delivery
```

### 4.3 Structured multi-agent task
```text
User task
  → ingress
  → context assembly
  → router selects multi-agent workflow
  → research step
  → review step
  → final delivery assembly
  → delivery
  → terminal task state recorded
```

---

## 5. Reliability principles

### Explicit state beats implicit guessing
Long-running workflows should have visible state transitions.

### Fallback should be designed, not improvised
If a model or provider fails, the system should have a defined degraded path.

### Delivery ownership should be clear
In multi-agent workflows, one component should own the final visible reply.

### Public-safe packaging matters
A strong showcase should reveal engineering judgment without leaking private operational internals.

---

## 6. Public-safe boundaries

This repository may show:
- architecture
- example configs
- redacted workflow examples
- demo routing logic
- demo status tracking flows

This repository does not expose:
- production credentials
- private user data
- raw private conversations
- full internal prompts
- proprietary decision logic
- live deployment configuration

See [`sanitization-boundary.md`](./sanitization-boundary.md) for more detail.
