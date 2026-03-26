# Redacted Agent Handoff Example

This file shows a **public-safe example** of a structured multi-agent workflow.

All user content, identifiers, prompts, and provider metadata are redacted or replaced with placeholders.

---

## Scenario

A user asks for a structured comparison report.

The system chooses a multi-step workflow instead of a direct single-pass answer.

---

## Workflow outline

### Step 1 — Intake
- Channel receives inbound user request
- Request is normalized into internal task form
- Task is assigned a public-safe placeholder ID: `req_demo_001`

### Step 2 — Routing
- Router classifies the task as:
  - structured
  - medium-to-high complexity
  - suitable for multi-agent execution
- Workflow selected:
  - coordinator → researcher → reviewer → final delivery

### Step 3 — Research handoff
Coordinator sends a structured task packet to researcher:

```json
{
  "task_id": "req_demo_001",
  "role": "researcher",
  "objective": "Collect relevant technical points for a comparison summary.",
  "constraints": [
    "focus on concrete differences",
    "avoid unsupported claims",
    "return structured bullets"
  ]
}
```

### Step 4 — Research result
Researcher returns an intermediate result:

```json
{
  "task_id": "req_demo_001",
  "status": "completed",
  "output": {
    "findings": [
      "Option A has lower setup complexity.",
      "Option B provides stronger long-term extensibility.",
      "Operational overhead differs significantly."
    ],
    "confidence": "medium"
  }
}
```

### Step 5 — Review handoff
Coordinator forwards the result to reviewer:

```json
{
  "task_id": "req_demo_001",
  "role": "reviewer",
  "objective": "Check clarity, consistency, and user-facing structure.",
  "input_ref": "research_output:req_demo_001"
}
```

### Step 6 — Review result
Reviewer returns a refined version:

```json
{
  "task_id": "req_demo_001",
  "status": "completed",
  "output": {
    "approved": true,
    "edits": [
      "Reordered points by importance.",
      "Removed vague phrasing.",
      "Added final recommendation section."
    ]
  }
}
```

### Step 7 — Final delivery
Coordinator assembles the final answer and sends the user-facing output.

Important delivery rule:
- intermediate agents do **not** reply to the user directly
- final visible reply is owned by the designated final-delivery step

---

## Why this example matters

This example is intentionally simple, but it highlights several practical agent-system concerns:

- explicit workflow selection
- structured handoff boundaries
- intermediate result passing
- final-speaker ownership
- separation between internal coordination and visible delivery

---

## What has been removed

This example does **not** include:
- real user content
- private prompts
- provider-specific metadata
- production routing logic
- live account identifiers
