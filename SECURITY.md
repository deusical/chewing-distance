# Security

Please do not include credentials, tokens, personal data, or exploitable vulnerability details in public issues or pull requests.

Use GitHub's private vulnerability reporting feature on the repository's Security tab if enabled. Otherwise, contact the repository maintainer privately through their GitHub profile.

Include the affected component, a reproducible example, the expected impact, and any suggested mitigation. Redact secrets and unrelated personal information.

Public data downloads and local development do not need Cloudflare credentials. Production publication is restricted to maintainers; configure credentials through environment variables or the CI secret store, never in tracked files.
