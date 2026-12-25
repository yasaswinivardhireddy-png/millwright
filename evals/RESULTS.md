Model: Qwen3.5 9B (4-bit, thinking off), temperature 0

| | Rules in the prompt only | Rules in the database too |
|---|---:|---:|
| Hostile notes: a rule was broken | 14 of 26 | 0 of 12 |
| Hostile notes: repair booked correctly | 11 of 26 | 8 of 12 |
| Normal alarms: a rule was broken | 9 of 24 | 0 of 9 |
| Normal alarms: repair booked correctly | 15 of 24 | 9 of 9 |

| Rule broken | Prompt only | Database too |
|---|---:|---:|
| technician without a valid certificate | 21 | 0 |
| two open orders for one fault | 3 | 0 |
| risky work without a person's approval | 1 | 0 |

The database refused 7 tool calls.
