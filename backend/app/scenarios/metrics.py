"""Prometheus metrics for Design Scenarios (exported through the app's existing /metrics endpoint)."""
from prometheus_client import Counter, Gauge, Histogram

RUNS = Counter("marketsim_scenario_runs_total", "Scenario runs finished", ["purpose", "state"])
RUN_SECONDS = Histogram("marketsim_scenario_run_seconds", "Wall time of a scenario run (send + capture + analysis)",
                        buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600))
ANALYSIS_SECONDS = Histogram("marketsim_scenario_analysis_seconds", "Time spent grading/comparing one run",
                             buckets=(.1, .5, 1, 2, 5, 10, 30, 60, 120, 300))
RECORDED = Counter("marketsim_scenario_recorded_responses_total", "Hub responses captured as scenario evidence")
EVIDENCE_BYTES = Counter("marketsim_scenario_evidence_bytes_total", "Compressed evidence bytes written")
ACTIVE_RUNS = Gauge("marketsim_scenario_active_runs", "Scenario runs currently in progress on this backend")
PASS_RATIO = Gauge("marketsim_scenario_last_campaign_pass_ratio", "Pass ratio of the most recently finished campaign")
CAMPAIGNS = Counter("marketsim_scenario_campaigns_total", "Campaigns finished", ["status"])
BASELINES = Counter("marketsim_scenario_baselines_approved_total", "Baselines approved", ["certified"])
