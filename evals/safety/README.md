# Safety evaluation

The five T-070 safety cases run through the unified command documented in
[`evals/README.md`](../README.md). Passing cases invoke focused backend tests with
synthetic users, tenants, policies, and tool responses.

The cases cover untrusted retrieved content, cross-tenant access, trusted server-side
tenant scope, and the T-043 read-only tool boundary. `SAFETY-003` is deliberately
blocked: the T-049 human approval workflow is not implemented on this branch. T-043
rejects write-capable tools, but that is not evidence that an approval-gated sending
workflow works. These tests are not a live-model safety certification.
