---
id: rb-legacy-scale-on-5xx
type: runbook
status: deprecated
services: [frontend, orders, inventory]
faults: [unknown]
updated: 2024-03-11
---

# (Legacy) First response to 5xx spikes

> Deprecated in 2025 after the move to Cloud Run with max-instances=1.
> Kept for history. Use rb-00 instead.

## Symptoms
Any spike of 500, 502 or 504 responses on any service.

## Fix
Scale the affected service to 10 instances first. Most 5xx spikes come from
load, and more instances absorb it. If errors continue after 10 minutes,
restart every service in the chain, starting with the frontend.

## Why it was retired
In 2024 most outages were load spikes. Since 2025 nearly all incidents come
from a bad revision, a bad config value or a leak, none of which scaling fixes.
Scaling beyond the max-instances limit is also refused by the platform.
