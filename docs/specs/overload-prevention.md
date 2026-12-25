# 05.5.5 Overload and starvation prevention

Baseline: 72869a4. Pure, deterministic selection; no ECU or transport I/O.

- AgingPolicy is frozen. Each threshold is an exact nonnegative integer in nanoseconds (zero means immediate aging); defaults CRITICAL 250 ms, HIGH 500 ms, NORMAL 1 s, LOW 2 s. Thresholds are independent, with no required ordering. Invalid values raise ValueError.
- select_next_fair(tasks, *, now_ns, policy=AgingPolicy()) validates the entire schedule using the same contract as select_next, and validates policy even for empty schedules. Invalid input raises ValueError.
- Only due tasks are eligible. A task ages when now_ns - next_due_ns >= its priority threshold.
- If any aged tasks exist, choose earliest next_due_ns, then original priority (critical first), then tuple order. Otherwise use strict priority selection. Return the original task or None.
- No mutation, reservation, automatic frequency reduction, extra queue, retry or catch-up. Caller advances deadlines after completed requests using existing fixed-rate skip-missed-periods logic.
- Fairness assumes a finite stable schedule, continuing completed requests and advancing monotonic time. Reconfiguration can reset deadlines; thresholds are not latency guarantees. Actual channel capacity and achieved rates are measured later by the collector.
- Existing select_next remains unchanged. No dependencies.

## SDD amendment: service share

- Strict priority applies only among due tasks when no aged task exists. Equal target rates can yield equal service counts under overload; no minimum share or greater share for CRITICAL is guaranteed.
- Acceptance separates equal-rate overload (both served, no catch-up), critical preference with unequal target rates, and starvation prevention against a strict-priority baseline with two critical tasks.
- The scheduler is work-conserving when a due task exists; it does not reserve capacity for future tasks.
