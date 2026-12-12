# Datasets (all `data_source = SIMULATED`)

| File | What | How generated |
|---|---|---|
| `synthetic_benchmark.py` | 9 labelled telemetry episodes for chronological ML evaluation (CPU/RAM/disk/network + temperature, fan, disk I/O errors) | `generate_labelled_benchmark(seed)` |
| `historical_incidents.json` | 240 past incidents: symptoms, tags, root cause category, actions taken, outcome, resolution time | `python -m datasets.generate_incident_history` (seeded, reproducible) |
| `runbooks.json` | One runbook per root-cause category: checks, actions, escalation | same script |
| `evaluation_report.json` | Latest evaluation output | `python -m scripts.run_evaluation` |

The incident history contains deliberate ambiguity (CPU-bound nodes that run hot with normal rack peers, missing sensors, cascade victims vs origins) so retrieval is not trivial. To use real data, replace `historical_incidents.json` with records of the same shape (`symptoms`, `category`, `actions_taken`, ...). Public log/anomaly datasets (e.g. Loghub HDFS/BGL) can be mapped into the same schema.
