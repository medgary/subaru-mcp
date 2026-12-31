# Group read of SSM2 values (Sprint 11)

One exchange reads two to four one-byte SSM2 addresses instead of one. The path
exists because the adapter cannot send a body longer than seven bytes in
`ATCAF1`, and because four separate reads cost four turnarounds. It is off by
default: the right to read a group is a separate policy right over named sets of
addresses, not a widening of the single-read right.

## 1. Frame contract

The frames were observed on an Impreza WRX 2008 in QA-03A and are the only
accepted sequence. Every frame is exactly eight bytes with zero padding.

| Element | Value |
|---|---|
| First frame, N addresses | `10 <len> A8 00 <3 bytes per address>` |
| Continuation | `2<i> <remaining bytes>` |
| Body | `A8 00`, then three bytes per address, most significant first |
| Declared length | `2 + 3 * N` (8 bytes for two addresses, 14 for four) |
| Answer | one single frame: `0<len> E8 <value per address>` |
| Values | in request order, one byte each |

Two addresses: `1008A8000000D900`, then `2100D80000000000`.
Four addresses: `100EA8000000D900`, `2100D80000070000`, `2208000000000000`.

## 2. The right

`SsmGroupReadPolicy(read_policy, grants)` sits on top of the existing
`SsmReadPolicy` and answers only one question: may exactly these addresses, in
exactly this order, be read in one exchange?

* `grants` is an immutable set of address tuples, each two to four long, without
  duplicates. An empty set — the default — means the group path is off.
* Order is significant: `(7, 8)` and `(8, 7)` are different grants.
* A grant is honoured only if every address in it is permitted by the single
  read policy *and* the identity matches the one the policy is pinned to.
* A grant containing one forbidden address is refused as a whole. There is no
  partial execution and no reordering.
* A grant is a union of whole parameters. Naming one byte of a two-byte value
  would drag in a byte nobody may assemble, so such a grant is refused as a
  whole — `resolve` keeps only grants that cover every span they touch.
* Five addresses cannot be expressed: the constructor refuses them, and so does
  `validate_group`.
* Identical address sets in different orders are distinct grants; identical
  orderings are refused as duplicates.

The refusal happens in `SsmCanTransport.read_group` before the first byte is
written: `ElmCommandRejected`. Nothing is sent to the adapter, so a refusal
cannot be mistaken for an ECU failure.

The framing layer `SegmentedGroupRead` holds no right of its own: it is the
exchange, and the QA-03A command drives it deliberately without a policy. The
right lives one level up, in `SsmCanTransport.read_group`; anything else that
reaches the framing layer directly is outside the product path and is named as
such wherever it appears.

## 3. Orders of operation

`SsmCanTransport.read_group(addresses)`:

1. Transport open and initialized — otherwise `ElmProtocolError`.
2. `validate_group(addresses)` — size, duplicates, 24-bit range.
3. `session.permits_group(identity, ordered)` — the right from §2.
4. One segmented exchange (`SegmentedGroupRead`), which sends `ATCAF0`, sets the
   intermediate and the final timeout, sends the first frame, waits for the flow
   control, sends the continuations and the answer.
5. Restoration in `finally`: `ATST 32` and `ATCAF1`, always, including the error
   path. If restoration itself fails, the session is closed at once, never
   reused, and the result says so: `GroupReadResult.restored` is `False`. Values
   that were already read are kept and marked unusable, because the adapter, not
   the answer, is what failed.

`GroupReadResult` is immutable: `addresses`, `status`, `values`, `frames_sent`,
`latency_ms`, `outcomes`, `restored`. `values` is `None` unless `status` is
`SegmentedStatus.OK`; `ok` is `status is SegmentedStatus.OK`. A failure is
recorded, never retried, and never replaced by single reads — there is no
automatic degradation.

## 4. Failure matrix

| Situation | Status | What the caller sees |
|---|---|---|
| Answer parsed, one value per address | `ok` | values, latency, outcomes |
| `?` on any frame | `rejected` | no values, exchange over |
| `NO DATA` on a continuation | `no_answer` | no values, exchange over |
| No flow control within the window | `no_flow_control` | exchange over |
| Flow control `31` | `flow_control_wait` | exchange stopped at once |
| Flow control `32` | `flow_control_overflow` | exchange stopped at once |
| Answer shorter or longer than the declared count | `bad_answer` | no values |
| Adapter or transport error | `error` | session closed |

Two adapter answers are not the same thing and must not be merged: `?` is a
refusal (bad frame, wrong state), `NO DATA` is silence (nothing came back).

## 4a. Values wider than a byte

The transport contract does not change: one byte per address, in request order.
A parameter that is wider than a byte occupies as many consecutive addresses as
it has bytes, most significant first, and is assembled after the exchange by
`ssm/values.py`.

* `expand_addresses(definitions)` turns parameters into the addresses the group
  asks for: `0x10` with width two becomes `(0x10, 0x11)`. One to four addresses
  after expansion; overlapping parameters are refused, and so is a width other
  than one or two.
* `assemble(definitions, addresses, payload)` returns one `GroupValue` per
  parameter — identifier, address, width, value, quality. A parameter whose
  bytes are not contiguous and ascending in the request is refused, never
  guessed.
* The right is over the span: `SsmGroupReadPolicy` takes the permitted addresses
  from `SsmReadPolicy.resolve_group_cover`, which returns the parameters of width
  one and two that the capability block supports. A grant must be a union of whole
  spans, so half of a wide parameter is never a grant.

The single-read path keeps its own rule — `SsmReadPolicy.resolve` still returns
one-byte parameters only — so D-05 is not widened. These are new names beside the
old ones, not a change to them.

Wide values are covered on the simulator (T-GR-06 with one wide parameter, T-GR-07
with two). They are **not** verified on a car: the trusted QA-02 catalog is one
byte wide throughout, QA-03A measured one-byte addresses only, and a wide value
on a real ECU is a separate hardware check with its own decision.


## 5. Size, latency, period

Latency of the group equals latency of the slowest single read plus a fraction
of a millisecond: the exchange saves turnarounds, not the ECU response time.
The smallest period between two group reads is the worst measurement plus 5 %,
rounded up to fifty milliseconds.

| Addresses | Measured latency (QA-03A) | +5 % | Smallest period | Margin | Rate |
|---|---|---|---|---|---|
| 2 | 211–234 ms | 245.7 ms | 250 ms | 16 ms (6.8 %) | 4.0 Hz |
| 3 | 224–252 ms | 264.6 ms | 300 ms | 48 ms (19 %) | 3.3 Hz |
| 4 | 331–338 ms | 354.9 ms | 400 ms | 62 ms (18 %) | 2.5 Hz |

These are the values QA-03B checks: an overrun is reported, not corrected.

The first draft of this table said "latency plus 15 %", which the table itself
does not satisfy for two addresses: 234 ms plus 15 % is 269.1 ms, more than
250 ms. Review point P2-03 is therefore accepted as a mismatch between the rule
and the numbers, not as an arithmetic slip. Whether two addresses keep 250 ms with
a margin of 16 ms or move to 300 ms under the stricter rule is the owner's
decision, because it changes the rate of the most common case; until then 250 ms
stands and every overrun is reported.

## 6. Off by default, in three ways

The group path does nothing unless all three hold:

1. The configuration supplies a `SsmGroupReadPolicy` — an empty grant set is not
   an error, it is the disabled state.
2. The ECU identity equals the identity the read policy is pinned to.
3. The requested tuple is one of the grants, in the declared order.

No command-line flag and no environment variable enables it, and the group is
invisible in MCP: the tool surface of D-05 and the limits of Sprint 10.2 are
unchanged.

## 7. Simulator

`VirtualElm` reproduces both halves of the contract:

* in `ATCAF1` a command longer than seven body bytes is refused with `?`;
* `ATCAF0` switches to raw frames: a first frame is answered with flow control,
  a continuation in the middle with nothing, the completed request with a
  single frame `0<len> E8 <values>`; a continuation without a first frame and a
  frame of the wrong length are refused;
* `ATST<xx>` and repeated configuration commands are accepted, as an ELM327 does;
* a space inside a command is ignored, as an ELM327 does;
* `GROUP_FAULTS` is a closed set of refusals — `flow_wait`, `flow_overflow`,
  `no_data_last`, `reject_last`, `no_data_between` — set per adapter instance.

The six hardware refusals of QA-03A are reproduced by these plus the identity
summaries (truncated and padded), which are already covered by their own tests.

## 8. What is not here

Single-read semantics, `SsmReadPolicy`, the MCP tool surface and the Sprint 10.2
limits are untouched. No writes, no periodic polling schedule, no automatic
fallback, no group larger than four. QA-03B is the only place where the path is
run against a car, and it is a thin run: one group of two addresses and one
group of four, with the stop rules of QA-03A.

## 9. Where the enable switch lives

Open. The intent is to put grants into the existing policy configuration rather
than invent a new file format; the decision belongs to the owner and is not
needed for QA-03B, which builds its policy in memory from the addresses given on
its own command line.
