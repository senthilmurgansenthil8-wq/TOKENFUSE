# Contributing to TOKENFUSE

Thank you for your interest in TOKENFUSE. This repository is currently an
initial project scaffold; application functionality and development tooling
have not yet been established. Please keep contributions aligned with the
project's planned scope and avoid presenting planned behavior as implemented.

## Contribution guidelines

- Keep changes focused and explain their purpose.
- Preserve the separation between backend, frontend, documentation,
  benchmarks, and infrastructure.
- Document design decisions and security implications where relevant.
- Do not commit credentials, personal data, generated secrets, or local
  environment files. Use `.env.example` for safe placeholders.
- Add tests and update documentation when future changes introduce behavior.
- Do not add dependencies or deployment configuration without an agreed need.

## Branch naming

Use a short, descriptive, lowercase branch name with a category prefix:

- `feature/<short-name>` for new capabilities.
- `fix/<short-name>` for corrections.
- `docs/<short-name>` for documentation.
- `chore/<short-name>` for maintenance.

## Commit messages

Use the Conventional Commits format:

```text
<type>(optional-scope): <short imperative summary>
```

Common types include `feat`, `fix`, `docs`, `chore`, `refactor`, and `test`.
Keep the summary concise and describe the change rather than the issue.

## Pull request process

1. Branch from the current `main` branch and keep the change narrowly scoped.
2. Describe the motivation, changes, and any relevant limitations in the PR.
3. Link related issues or design discussions when available.
4. Include validation details. Do not claim tests or functionality that were
   not run or implemented.
5. Update relevant documentation and request review before merging.

Project-specific checks and review requirements will be documented when
development tooling and maintainership processes are established.
