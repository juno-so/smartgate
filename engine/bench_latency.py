import statistics
  import time
  from baseline import load_venue
  from router import RouterConfig, route_dynamic

  venue = load_venue()
  live = {
      g["gate_id"]: {
          "status": "operational",
          "estimated_wait_seconds": 60.0,
          "assigned_last_5min": 20,
          "last_seen": 1000,
      }
      for g in venue["gates"]
  }
  cfg = RouterConfig()
  ticket = {"section": "section_101", "row": 12, "accessible": False}

  for _ in range(200):
      route_dynamic(ticket, venue, live, now_ts=1000, config=cfg)

  samples = []
  for _ in range(5000):
      t0 = time.perf_counter()
      route_dynamic(ticket, venue, live, now_ts=1000, config=cfg)
      samples.append((time.perf_counter() - t0) * 1000.0)

  samples.sort()
  print(
      f"route_dynamic n=5000  mean={statistics.mean(samples):.3f} ms  "
      f"p50={samples[len(samples)//2]:.3f} ms  p95={samples[int(len(samples)*0.95)]:.3f} ms"
  )