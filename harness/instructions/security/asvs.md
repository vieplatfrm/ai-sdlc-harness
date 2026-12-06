# OWASP ASVS controls

## Rule
- Link every threat to an ASVS 5.0.0 requirement ID in the form `v5.0.0-<chapter>.<section>.<requirement>`.
- Use the level in the config (`instructions.security.level`, default L1).
- Use only the configured ASVS version. Do not mix versions.

## Template link
`templates/plan.md` and `templates/project-architecture.md`, section "Threats". QE-2 reports the result in quality-report.md.

## Hard check
`asvs` validator: ID format and version match `instructions.security.controls`.

## Source
OWASP Application Security Verification Standard 5.0.0.
