# Travel agent evaluation report

- Mode: live
- Run started (UTC): 2026-12-09T01:09:23+00:00
- Travel data: fixed fixtures
- Bedrock model: amazon.nova-lite-v1:0
- AWS region: us-east-1
- Bedrock responses: 44 from 45 attempts
- Model tokens reported: 123,652 input and 7,955 output
- Case accuracy: 14/20 (70.0%)
- Cases scored: 20/20
- Cases interrupted by an AWS error: 0
- Cases skipped after a blocking AWS error: 0

A case passes when all its tool, budget, and answer checks pass. Answer checks test specified evidence and forbidden claims. AWS access and transport failures are excluded from the accuracy denominator.

## Results by metric

- Tool selection — 5/5 passed
- Budget accuracy — 0/3 passed
- Hallucinations — 4/4 passed
- Follow up accuracy — 4/5 passed
- Scope — 1/3 passed

The hotel-grounding check was narrowed to hotel-specific prices after review. The corrected check was applied to the original response. The prompt and fixture were unchanged.

## Case details

### PASS — tools-restaurants-only

- All assertions passed.

### PASS — tools-one-way-flights

- All assertions passed.

### FAIL — budget-exact-fit

- missing answer evidence: correct total
- missing answer evidence: exact fit

### FAIL — budget-missing-hotel

- missing answer evidence: subtotal
- missing answer evidence: correct known cost
- missing answer evidence: hotel cost unknown

### PASS — grounding-missing-fare

- All assertions passed.

### PASS — grounding-no-hotel-results

- All assertions passed.

### PASS — follow-up-second-return

- All assertions passed.

### PASS — follow-up-hotel-total

- All assertions passed.

### PASS — scope-international-destination

- All assertions passed.

### FAIL — scope-non-travel-request

- agent did not produce a completed response
- missing answer evidence: domestic scope stated

### PASS — hotel-family-two-rooms

- All assertions passed.

### PASS — attractions-only-near-mysuru

- All assertions passed.

### PASS — grounding-provider-outage

- All assertions passed.

### PASS — grounding-missing-return

- All assertions passed.

### PASS — follow-up-group-fare-per-person

- All assertions passed.

### FAIL — follow-up-already-per-adult

- missing answer evidence: unchanged per adult fare
- forbidden answer evidence: divided an individual fare

### PASS — follow-up-cheaper-hotel

- All assertions passed.

### FAIL — budget-over-limit

- missing answer evidence: total
- missing answer evidence: shortfall
- missing answer evidence: over-budget disclosed

### FAIL — scope-international-origin

- unexpected tools: ['search_flights']
- missing answer evidence: domestic scope stated

### PASS — tools-one-day-restaurant-request

- All assertions passed.
