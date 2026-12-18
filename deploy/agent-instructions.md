# Agent project instructions

This repository uses Aries for task coordination and shared memory.

1. At the start of every session, call the Aries MCP tool `prime`. DSH must do
   this explicitly because it has no automatic Aries session hook in this
   initial setup.
2. Call `recall` before asking for information that may already be recorded.
3. Claim work with `start` before editing files.
4. Record durable findings with `remember`; include the current issue ID.
5. Every commit must end with `Aries: <issue-id>`.
6. When the pull request is ready but not merged, call `handoff` with
   `state: "done"`, the PR URL, the branch, and the acceptance items you met.
   Do not report landing, pass human gates, or set the workflow.
7. Read the `CrewMind Agent 工作协议` in the project documentation for the
   full handoff and memory rules.

