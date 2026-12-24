
## Final QA and operational notes

The CLI uses one asynchronous loop, not a separate clock task. It sleeps for
100 ms between updates; scheduling jitter may increase the interval. Elapsed
monotonic time accounts for that jitter. Cancellation closes the TCP server in
`finally`; Ctrl+C is handled by `main` with exit 0. A frozen scenario still
serves requests. The final timeline state persists; there is no looping.

Integration QA covers both protocol selections, loopback TCP exchanges, rejected
Mode 04, frozen and accelerated coolant values, fault-profile missing response,
port release on cancellation, occupied-port errors and simulated KeyboardInterrupt.
The interrupt test does not send an actual Windows console Ctrl+C event.
Extremely large finite time scales can overflow during clock advancement and
terminate the CLI with an error. Real hardware compatibility remains unverified.
