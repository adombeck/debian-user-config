---
description: "Use when accessing Jira issues or the Jira API."
applyTo: "**"
---
# Jira authentication

Use `JIRA_API_TOKEN`, or read
`${COPILOT_HOME:-$HOME/.copilot}/secrets/jira-token` (same host/sandbox path).
Without the wrapper, use the file directly. Never expose the token.
Atlassian Cloud API tokens use Basic auth with the account email, not Bearer.
