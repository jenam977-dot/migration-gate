# Research — why migration safety

- Rolling deploys run old + new code against one schema simultaneously; dropping/renaming in the release that stops using a column breaks still-running old instances, and code rollback does not roll back schema. Expand → migrate → contract is the standard safe pattern. https://www.engineer-atlas.dev/backend/learn/backend-migrations
- Most schema-change incidents are coordination failures: code expecting new columns before backfill, misunderstood DDL locks, no rollback path, unguarded backfill throughput. Classify DDL risk before touching production; assume ACCESS EXCLUSIVE unless proven otherwise. https://velobot-wiki.pages.dev/article/software/zero-downtime-schema-migration-expand-contract-operations-playbook/
- Schema evolution hard parts: live traffic, data volume, locking, rolling deployments, rollback; the timing mismatch between schema and code deployment causes almost all migration failures. https://www.onenoughtone.com/learn/data-modeling-fundamentals/4
- Zero-downtime playbook framing: expand/contract, never rename in one step, migrations must work with both old and new app versions or rollback fails. https://mockeval.app/blog/devops-interview-questions
- Adjacent check considered and rejected as duplicate of earlier tools: broken access control / IDOR (OWASP A01:2025, #1, 100% of tested apps had some form) — already partly covered by AI Code Review Gate auth rules and MCP Guardian, so migration safety was chosen as the distinct gap. https://owaspscan.com/a01-broken-access-control

Distinct from the previous 15 tools: none analysed database schema migrations, DDL lock risk, expand/contract phasing or migration reversibility.
