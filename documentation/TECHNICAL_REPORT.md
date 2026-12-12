# OpsGenie-Lite Technical Report

## 1. Purpose and boundaries

OpsGenie-Lite is an incident triage prototype built with FastAPI, MongoDB or an in-memory store, and a Next.js frontend. Operators use it to inspect telemetry, understand related alerts, investigate likely causes, and review recommendations.

The app supports real telemetry collection, but **real-machine remediation is disabled**. It does not execute commands, contact facilities, send notifications, or create external tickets. Action buttons only apply modeled effects to virtual simulator state, and each requires explicit operator approval.

Incident memory and runbooks are synthetic demonstration data. They should not be treated as operational records or authoritative procedures.

## 2. Application flow

```text
Windows / Ubuntu agents ─┐
                         ├─> FastAPI ingestion ─> thresholds and rolling baselines
Five-node simulator ─────┘                            │
                                                     v
Dashboard <─ WebSocket updates <─ alerts and incident records
                                                     │
                                                     v
                       read-only tools -> one investigator -> evidence-based hypothesis
                                                     │
                                                     v
                            operator confirmation -> simulated state change only
```

The operator navigation is organized around Dashboard, Monitoring / Simulator, Alerts, Incidents, and AI Investigation. The investigation detail includes correlated alerts, a reasoning timeline, tool-call results, possible cause and confidence, similar historical cases, and an action history.

## 3. Telemetry and alerting

- The Windows and Ubuntu agents collect aggregate CPU, memory, disk, network, uptime, and available process information. Optional hardware sensors remain unavailable when an agent cannot report them.
- Agent credentials are bearer tokens stored as hashes. Dashboard routes use the `X-API-Key`; enrollment uses a separate enrollment key. Agent-side redaction occurs before transmission.
- Alerting uses transparent metric thresholds, sustained rolling-baseline deviations, and network-rate comparisons against recent history. Alerts are deduplicated and can auto-resolve after clean samples.
- Alert grouping correlates temperature alerts from rack peers and alerts linked through service dependencies.
- `REAL` and `SIMULATED` remain distinct sources on machines, metrics, alerts, and incidents.

## 4. Investigation and evidence

The investigation is a sequential workflow, not a multi-agent graph:

1. Capture the target server's health, recent metrics, and active alerts.
2. Let one investigator choose from an allowlist of read-only tools, such as rack status, dependency impact, cross-server correlations, similar incidents, and runbooks.
3. If configured, ask the Groq model for a structured hypothesis that cites tool results. The application rejects unsupported categories, malformed output, invalid confidence, and evidence references that were not returned.
4. If the model is unavailable or fails, use transparent deterministic rules and label the result as a fallback. A rejected or unsupported model conclusion does not become an asserted root cause.
5. Present the hypothesis, confidence, evidence, uncertainty, runbook, similar cases, and a suggested simulated action.

Tool selection is bounded, tool inputs are allow-listed, and the target server is pinned. Tools do not perform remediation.

## 5. Simulation-only safety

`backend/security/safety.py` is the policy boundary. It blocks every action targeting a non-simulated machine regardless of legacy settings, validates actions against an allowlist, checks high-risk blast radius, and requires explicit approval before simulated actions.

The simulator changes state only when an approved action matches an injected fault. Other approved actions can be recorded without pretending the fault was fixed. Each approval attempt records the action, operator-supplied approver, outcome, and timestamp. Rollback is not modeled; operators can reset the lab and inject a new practice fault. Real-machine action routes return a blocked decision; `REAL_REMEDIATION_ENABLED` cannot enable control.

## 6. Optional and legacy capabilities

The primary live monitoring and triage path uses rolling baselines and rules, not Isolation Forest training. Forecasting, research, and synthetic ML evaluation code remains available as optional legacy/experimental functionality; it is not shown in the primary navigation and does not determine the investigation's root cause.

The prototype still has operational limits: the bundled incident corpus and runbooks are synthetic, Groq integration is tested with a fake model in unit tests rather than a live service, and in-memory WebSocket/rate-limit state is not suitable for horizontal scaling.

## 7. Validation

The backend tests cover alerting, tool selection and evidence validation, incident workflow, approval history, and fail-closed real-machine safety. The frontend is validated with its Next.js production build. See [the demo guide](DEMO_GUIDE.md) for running the local application and scenarios.
