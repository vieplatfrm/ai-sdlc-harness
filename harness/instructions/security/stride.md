# STRIDE threat model

## Rule
- For each data flow that crosses a trust boundary, check the six STRIDE categories:
  Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege.
- Write each real threat as a row in the Threats table: ID, threat, STRIDE category, control, ASVS ID.

## Template link
`templates/plan.md` and `templates/project-architecture.md`, section "Threats".

## Hard check
`asvs` validator: each threat row has a STRIDE category and an ASVS ID.

## Source
Microsoft STRIDE threat model (Kohnfelder and Garg, 1999).
