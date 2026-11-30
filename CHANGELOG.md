# Changelog

All notable changes to this project are listed here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Contributions ported from a public pull request credit the author and link the
pull request.

## [Unreleased]

## [1.0.0]

First public release of Arth Sarathi under the Apache License 2.0.

### Added

- The plugin marketplace (`.claude-plugin/marketplace.json`) with twelve open
  plugins: `atlas`, `canvas`, `compass`, `cruise`, `forge`, `prime`, `prism`,
  `router`, `scalpel`, `sentinel`, `shield` and `spark`. Add it with
  `/plugin marketplace add ArthTech-AI/arth-sarathi`, then install a plugin, for
  example `/plugin install prime@arth-sarathi`.
- The source of the agents, skills and hooks the plugins are compiled from.
- Documentation (`docs/`): install and first fix, what runs on your machine,
  Arth Decisions and privacy, troubleshooting, upgrade and uninstall.
- `LICENSE`, `NOTICE` (third-party components and their licences), `REUSE.toml`,
  `CONTRIBUTING.md` (DCO sign-off), `CODE_OF_CONDUCT.md`, `SECURITY.md` and
  `GOVERNANCE.md`.

[Unreleased]: https://github.com/ArthTech-AI/arth-sarathi/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/ArthTech-AI/arth-sarathi/releases/tag/v1.0.0
