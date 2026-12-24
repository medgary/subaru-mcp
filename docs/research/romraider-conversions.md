# Conversion research

v370 standard SSM parameters contain 106 distinct expression strings. Initial supported subset (unsigned single byte only):

| ID | Expression | Unit | Proposed conversion |
|---|---|---|---|
| P63/P64/P69/P70 | x | misfire count | identity |
| P1 | x*100/255 | % | percent_u8 |
| P2 | x-40 | C | temperature_offset_40 |
| P3/P4 | (x-128)*100/128 | % | signed_percent_u8 |

P2 also has a Fahrenheit variant; select Celsius explicitly. P8 uses x/4 and two bytes; deferred. Storage type, endian, replacement tables and bit fields may alter meaning; never discard these silently. No eval, exec or general expression interpreter. Match exact known expression and unit, then dispatch to own arithmetic. Unknown formulas are inert parser data and rejected by mapper. Existing registry allows only identity for SSM; expansion belongs to 05.2.3 and requires RED tests. No production changes here.
