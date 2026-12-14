# Security Policy

## Reporting a vulnerability

If you discover a security vulnerability in cal-resilience — for example a way to
exfiltrate credentials, execute code through a data adapter, or reach data that
should be protected — please report it **privately** rather than opening a public
issue.

Use GitHub's private vulnerability reporting on this repository:
**Security → Report a vulnerability**. If that is unavailable to you, email the
project at calresilience@gmail.com.

Please include a description of the issue, steps to reproduce, the affected version
or commit, and any relevant logs **with secrets redacted**. We aim to acknowledge a
report within a few days and will coordinate a fix and a disclosure timeline with
you.

## Scope

cal-resilience is a screening framework that reads public climate and hazard
datasets. It does **not** store user credentials: any external-service credentials
(for example the CIMIS SFTP account used by the weather/ETo library builders) are
read from environment variables at runtime and are never committed to the
repository. In scope: credential handling, dependency vulnerabilities, and code
execution through data adapters or file parsing. Out of scope: the scientific
accuracy of the climate projections themselves (raise those as methodology issues).

## Supported versions

Security fixes are applied to the default branch (`main`). No source release has been tagged yet; the published releases are data libraries and aggregates.
