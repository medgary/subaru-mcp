# Diagnostic scenarios — 04.6.3.2

SCN-014/015: diagnostic.py exposes scenario_names() in stable order: healthy,
p0304_hot_load, intermittent_misfire, multiple_cylinder_misfire,
unsupported_parameter. DiagnosticScenario(name, protocol="6") accepts only
these names and protocol 3 or 6; invalid choices raise ValueError.
SCN-016/017: each instance owns its clock, engine, ECU and adapter. No real time.
SCN-018: encode_obd returns PID 04 load (round(load*255/100)), PID 05 coolant
(round(coolant+40)), PID 0C RPM (rpm*4, two big-endian bytes). Python round
uses ties-to-even. Inputs are validated EngineState values; invalid states
must be rejected. Quantization is intentional.
SCN-019/020: roughness maps to CE, CF, D8, D9 in cylinder order. Identity is
synthetic, capabilities length 48, byte 47 bits 7..4 indicate support.
DiagnosticScenario exposes ecu, adapter, snapshot(), advance(seconds), reset().
Initial state is applied at construction. Successful advance/reset updates
both diagnostic sources synchronously, preserving object identity and adapter
configuration. Invalid advance leaves time and data unchanged. No concurrent
thread access is supported. GREEN may add a validated local OBD update method
on VirtualElm; no wire command for mutation. Existing APIs remain unchanged.
SCN-021: unsupported_parameter omits D9 from memory and clears bit 4;
other three bits remain set. Missing address remains missing after advance/reset.
SCN-022: reset returns to initial state and time, not adapter configuration.
SCN-023/024/025: read-only wire API, no dependencies, preserve 575 baseline tests.

## Timelines

All scenarios synthetic, discrete, at 0..100 seconds in 10-second steps;
last state persists. P0304 and healthy share RPM and coolant profile:
RPM 800,800,850,1500,2200,2800,3200,3500,2800,1500,800;
coolant 65,70,76,82,87,90,92,93,93,92,91;
load 15,15,16,30,45,65,75,85,65,30,15 percent (chosen synthetic values).
Healthy roughness all zero; P0304 cylinder 4 values 0,0,0,0,0,2,8,17,21,21,21;
other cylinders zero. Intermittent uses same profile with cylinder 4 bursts
and return to zero (synthetic window values, not verified cumulative counters).
Multiple-cylinder has at least two nonzero cylinders at 60 seconds.
Unsupported scenario uses healthy state with missing cylinder 4 capability.
No actual DTC generation, physical ECU access, delays, or network faults.

## Final QA contract

Replay covers all eleven timeline events for every named scenario. Invalid
clock increments leave the snapshot, OBD response and SSM memory unchanged.
Local OBD payload replacement validates the entire mapping before publishing
and copies the mapping. Reset preserves adapter identity and configuration.
TCP integration uses the existing OBD client before transferring exclusive
ownership to the SSM session; it does not reuse the driver for OBD afterwards.
Both CAN and K-Line are tested with synthetic identities and capability bits.
No physical ECU behavior, DTC generation or network fault injection is implied.
