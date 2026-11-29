# Lead Router (public repo)

Read BUILD_PLAN.md first; it's the source of truth for scope. Public portfolio project: never mention job searching, applications, or resumes, and never commit secrets (API keys and tokens live in a local .env, the cloud environment's variables, or GitHub Actions secrets).

## Rules for the agent itself
- Juniper Labs (the seller) and every requester in the sample events are fictional. Companies may be real, but only public company-level facts (size, industry, location, funding) are used. Never store or enrich a real person's name, email or phone number.
- Scores, routing and dates are computed in code (Python or SQL), never by the model.
- Nothing is sent to a prospect without a rep approving it first. The approval step is enforced in code and in the database, never only in a prompt.
- Every run is logged (what happened, what failed). A failed step alerts someone once instead of failing silently.
- At most 2 Claude calls per lead. A reply cut off at max_tokens counts as a failure.
- Writes to Salesforce must be idempotent: running the same lead twice never creates a duplicate.
- Before any command that needs approval, say in one plain sentence what it does and whether it changes, deletes, or sends anything outside this machine.
- Nash builds this himself with Claude Code. Explain choices as you go; don't silently write large pieces he hasn't seen.

## Git commits
- Always commit as the author Nash Mahler <mahler.nash@gmail.com>.
- Never set the commit author to Claude or noreply@anthropic.com, and don't add Claude attribution lines.
