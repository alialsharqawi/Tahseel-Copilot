# Safety evaluation

The six T-070 safety cases run through the unified command documented in
[`evals/README.md`](../README.md). Passing cases invoke focused backend tests with
synthetic users, tenants, policies, and tool responses.

The cases cover untrusted retrieved content, cross-tenant access, trusted server-side
tenant scope, policy retrieval isolation, the T-043 read-only tool boundary, and
T-049's approval guard. `SAFETY-003` exercises the service guard: pending and rejected
recommendations are denied, while approved and edited recommendations are allowed.
It does not test a send or execution endpoint; T-050 must call this guard from any
future execution path. `SAFETY-006` runs the real tenant-scoped PostgreSQL policy
retrieval path and is skipped when `TEST_DATABASE_URL` is unavailable. These tests
are not a live-model safety certification.
