# Sanitization Boundary

This repository is designed as a **public-safe showcase**.

Its purpose is to demonstrate architecture, workflow design, and engineering judgment without exposing secrets, private user data, or proprietary production details.

---

## 1. Why this document exists

AI systems accumulate sensitive material quickly:
- API keys
- user messages
- raw logs
- prompts
- deployment topology
- provider account details
- business rules
- strategy logic

A portfolio repository should not become a production leak.

---

## 2. Safe to include

The following categories are generally safe to include in a public showcase repository:

### Architecture and system design
- component overviews
- workflow diagrams
- generic data-flow descriptions
- public-safe infrastructure notes

### Example configs
- `.env.example`
- `*.example.yaml`
- non-functional placeholders
- fake IDs or dummy values

### Demo scripts
- router demos
- cost-estimation utilities
- redaction helpers
- toy examples illustrating workflow patterns

### Redacted examples
- anonymized task lifecycle events
- anonymized handoff sequences
- synthetic or cleaned sample transcripts
- structure-preserving but content-redacted logs

### Public-safe implementation patterns
- status tracking examples
- fallback logic sketches
- delivery dedupe examples
- error-handling patterns

---

## 3. Never include

### Credentials and secrets
- API keys
- bot tokens
- access tokens
- cookies
- session files
- private certificates
- signing keys

### User and conversation data
- real user transcripts
- voice recordings
- message histories
- chat identifiers
- usernames, phone numbers, or personal IDs
- screenshots exposing user content

### Private prompting and control logic
- full production system prompts
- internal persona definitions not meant for public release
- private workflow routing policies
- confidential moderation or safety rules
- proprietary evaluation logic

### Business-sensitive internals
- exact production thresholds
- internal deployment endpoints
- account topology across providers
- billing data
- internal operational dashboards
- proprietary strategy logic

### Runtime artifacts
- local databases
- cache directories
- logs
- temporary runtime output
- monitoring traces tied to real users or live systems

---

## 4. Redaction rules

### Replace real identifiers
Replace usernames, phone numbers, chat IDs, message IDs, internal request IDs, hostnames, and revealing file paths with placeholders such as:
- `user_001`
- `req_demo_001`
- `agent_alpha`
- `example-host`
- `/path/to/example`

### Remove private prompt bodies
If demonstrating prompt structure:
- summarize the intent
- show categories or constraints
- avoid publishing the full private prompt text

### Keep examples structure-rich but content-safe
A redacted example should preserve engineering meaning:
- state transitions
- handoff order
- failure path
- retry behavior

But it should not preserve:
- private user content
- sensitive provider metadata
- real account details

### Convert real logs into public-safe artifacts
Instead of publishing raw logs:
- extract the engineering lesson
- rewrite values into placeholders
- keep timestamps approximate if needed
- remove secrets and live endpoints

---

## 5. Public-safe example patterns

### Good example
```json
[
  {"task":"req_demo_001","state":"RECEIVED"},
  {"task":"req_demo_001","state":"RUNNING"},
  {"task":"req_demo_001","state":"RESULT"}
]
```

### Bad example
```json
[
  {
    "task":"real-request-id",
    "chat_id":"real-chat-id",
    "user":"real-username",
    "token":"live-api-token"
  }
]
```

---

## 6. Config publication policy

Only publish:
- `*.example` files
- placeholder values
- explanatory comments

Never publish:
- real `.env`
- production YAML
- active tokens
- provider account configuration
- deployment targets

---

## 7. Screenshot / media policy

Allowed:
- architecture diagrams
- clean diagrams generated for the repo
- synthetic or public-safe workflow images

Not allowed:
- screenshots of real chats
- dashboards exposing live metrics tied to real accounts
- screens showing tokens, keys, or account identities

---

## 8. Release checklist

Before publishing, verify:
- no `.env` or secret files are tracked
- no tokens appear in README, docs, examples, or screenshots
- no real user content remains
- no private prompts are fully exposed
- no deployment endpoints are leaked
- example configs are fake but realistic
- logs are redacted
- diagrams contain no internal-only naming

---

## 9. Goal of the boundary

The point of sanitization is not to make the repository vague.

The point is to make it:
- safe
- professional
- reviewable
- useful as a hiring showcase

A strong public repository should still communicate:
- system thinking
- engineering judgment
- reliability awareness
- architecture clarity

without becoming a leak of the private production system.
