# Security policy

## Supported versions

Security fixes go to the latest release and to the latest commit on `main`.

## Reporting a vulnerability

Please report vulnerabilities privately. Do not post details in a public issue or pull request.

Use GitHub's private vulnerability reporting on this repository's **Security** tab. If that
option is unavailable, open a GitHub issue that asks for a private way to share a security
report, and leave out the details.

Include what you found, how to reproduce it with synthetic data, and what an attacker could do.
Do not send personal financial data.

## Scope

The app is meant to run locally for one user. It listens on `127.0.0.1` and has no sign-in, so
do not expose it to a shared network or the internet.

To reach the app from your own devices, use Tailscale Serve as described in
[Private access](docs/private-access.md). The app still listens only on `127.0.0.1`, and
Tailscale decides who can connect. Anyone Tailscale lets through has full access to the app
and its data. Never use Tailscale Funnel or another public tunnel.

Relevant reports include:

- Code execution or file access through a crafted config, saved set, or saved fit.
- Personal data written into the repository or sent off the machine unexpectedly.
- Weaknesses in the CI workflow or in the dependencies the project uses.

Inaccurate simulation results are modeling issues. Report them in a regular GitHub issue.
