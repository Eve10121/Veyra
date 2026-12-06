# Security Policy

## Supported Versions

Security fixes are applied to the latest `master` branch and the most recent release tag.

| Version | Supported |
| ------- | --------- |
| Latest release (`v0.1.x`) | Yes |
| Older tags | No |

## Reporting a Vulnerability

Please do not open a public GitHub issue for security vulnerabilities.

Instead, use GitHub's built-in **Private Vulnerability Reporting**:

1. Open the [Security tab](https://github.com/Eve10121/Veyra/security).
2. Click **Report a vulnerability**.
3. Describe the issue, impact, and minimal reproduction steps.

Do not include personal API keys, `.env` files, or private conversation logs in your report.

## Security Notes for Users

- Keep your `.env` file and API keys local; never commit them to version control.
- By default Veyra executes high-risk local-control tools (file writes, process control, desktop input, game automation) **without an interactive allow/deny prompt**. You can turn the prompt back on under **Habits → Computer control → 执行高危工具前先问我**. Install only extensions you trust, review their manifest/tools before enabling, and run Veyra on a machine/account you are comfortable letting the agent control.
- When exposing the server over a LAN or VPN, bind only to trusted interfaces and avoid opening the port directly to the public internet.
