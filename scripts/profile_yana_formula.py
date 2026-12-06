"""Profile a prepared Yana forecast() call, excluding application startup and I/O.

Run from the repository root using PYTHONPATH=packages. Linux/macOS only (ru_maxrss).
"""
import json
import math
import platform
import resource
import statistics
import sys
from datetime import datetime
from pathlib import Path
from time import perf_counter_ns, process_time_ns

import pydantic
from contracts.decision import ReachSeries
from forecast.river import forecast


def main():
    bundle = json.loads(Path("data/synthetic/yana-food-v2.json").read_bytes())
    series = ReachSeries.model_validate(bundle["hydro"][0])
    cutoff = datetime.fromisoformat("2026-09-22T00:00:00+00:00")
    for _ in range(5):
        forecast(series, cutoff)
    latency_ms = []
    cpu_ms = []
    for _ in range(101):
        wall = perf_counter_ns()
        cpu = process_time_ns()
        result = forecast(series, cutoff)
        cpu_ms.append((process_time_ns() - cpu) / 1_000_000)
        latency_ms.append((perf_counter_ns() - wall) / 1_000_000)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps({
        "as_of": cutoff.isoformat(), "n_readings_supplied": len(series.readings),
        "n_readings_available": sum(r.known_at <= cutoff for r in series.readings),
        "daily_depth_values_per_call": len(result.depths),
        "warmups": 5, "replicates": len(latency_ms),
        "median_wall_ms": round(statistics.median(latency_ms), 2),
        "p95_wall_ms": round(sorted(latency_ms)[math.ceil(.95*len(latency_ms))-1], 2),
        "median_process_cpu_ms": round(statistics.median(cpu_ms), 2),
        "peak_total_process_rss_MiB": round(rss / (2**20 if sys.platform=="darwin" else 1024), 1),
        "environment": {"python": platform.python_version(), "pydantic": pydantic.__version__,
                        "os": platform.system(), "architecture": platform.machine()},
        "scope": "Warm prepared function calls; RSS includes interpreter, imports and loaded data. No API, DB or planner."
    }, indent=2))


if __name__ == "__main__":
    main()
