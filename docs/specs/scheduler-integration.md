# Scheduler integration acceptance (05.5.6)

Baseline: 18fabce; 1781 Windows tests. Acceptance tests exercise existing production APIs; no artificial RED failures.

- Build a single-protocol schedule from actual simulator capability discovery; unknown and unsupported parameters must not be polled.
- Use next_wakeup_ns, select_next_fair, a real read-only client over loopback TCP, ManualClock, telemetry mapping and advance_deadline in sequence.
- Validate healthy, hot P0304 and unsupported SSM scenarios on CAN and K-Line. The scenario is frozen at virtual second 70; scheduler time is a separate synthetic clock.
- Change cylinder 4 from 10 to 20 Hz and cylinders 1-3 from 5 to 2 Hz between requests. Preserve the original catalog and schedule snapshots.
- OBD uses independent sessions for RPM, load and coolant. Simulate 150 ms request duration without sleeping; verify all parameters receive service and deadlines advance beyond completion.
- On injected disconnect, produce a failure record with no fabricated raw data and stop the test loop without retry.
- Extended QA will cover disable/enable, priority changes, deterministic replay and further overload cases.

No collector implementation, physical throughput guarantee, simultaneous mixed-protocol polling or ECU writes. Synthetic durations are not measured TCP latency. Aging thresholds do not guarantee maximum wait or bandwidth share.
