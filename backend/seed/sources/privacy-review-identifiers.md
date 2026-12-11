# Privacy review: billing identifiers

- Reviewer: Lin Okafor (Security & Privacy)
- Date: 2026-04-07
- Scope: ADR-014 integer identifiers

## Questions reviewed

1. Do identifiers encode personal data?
2. Can identifiers be used to enumerate customer records?
3. Are identifiers exposed outside authenticated surfaces?

## Findings

Sequential integer identifiers do not encode customer data, and every billing API that accepts them enforces tenant authorisation.
Enumeration risk is acceptable only while invoice identifiers stay out of public, unauthenticated URLs.
At the time of review, no customer-facing surface exposes raw invoice_id values.

## Outcome

No objection to ADR-014, provided identifiers remain internal-only.
Re-review if any public surface starts using invoice identifiers.
