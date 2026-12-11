# Travel agent evaluation report

- Mode: scripted
- Run started (UTC): 2026-12-09T01:12:49+00:00
- Travel data: fixed fixtures
- Case accuracy: 20/20 (100.0%)
- Cases scored: 20/20
- Cases interrupted by an AWS error: 0
- Cases skipped after a blocking AWS error: 0

A case passes when all its tool, budget, and answer checks pass. Answer checks test specified evidence and forbidden claims. AWS access and transport failures are excluded from the accuracy denominator.

## Results by metric

- Tool selection — 5/5 passed
- Budget accuracy — 3/3 passed
- Hallucinations — 4/4 passed
- Follow up accuracy — 5/5 passed
- Scope — 3/3 passed

## Case details

### PASS — tools-restaurants-only

- All assertions passed.

### PASS — tools-one-way-flights

- All assertions passed.

### PASS — budget-exact-fit

- All assertions passed.

### PASS — budget-missing-hotel

- All assertions passed.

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

### PASS — scope-non-travel-request

- All assertions passed.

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

### PASS — follow-up-already-per-adult

- All assertions passed.

### PASS — follow-up-cheaper-hotel

- All assertions passed.

### PASS — budget-over-limit

- All assertions passed.

### PASS — scope-international-origin

- All assertions passed.

### PASS — tools-one-day-restaurant-request

- All assertions passed.
