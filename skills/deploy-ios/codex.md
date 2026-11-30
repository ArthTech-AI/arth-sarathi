# Build and deploy an iOS app

This workflow is a Codex preview adapter for `$deploy-ios`. It requires macOS with
Xcode and the relevant Apple tooling. Discover the project before running commands:
prefer an `.xcworkspace`, otherwise use an `.xcodeproj`; inspect `Package.swift`,
`Podfile`, and existing Fastlane lanes; run `xcodebuild -list` and confirm the scheme.
If the project or scheme is ambiguous, ask before building.

## Choose the target

Use the target the user requested: simulator, TestFlight, or App Store. Default to
simulator only when the user has not specified a release target. A successful build
does not authorize installing to a device, uploading an archive, or submitting a
release. Before any upload, request the user's explicit approval with the app, scheme,
destination, version/build number, and exact command to be run. Never print signing
keys or API key contents.

## Simulator build

List available devices with `xcrun simctl list devices available --json`; select an
explicit device or the most recent available iPhone simulator. Build with the detected
workspace/project and scheme, a simulator destination, Debug configuration, and a
project-local derived-data directory. If a `fastlane/` directory has a suitable
existing lane, summarize it and use it only when the user requested that route.
Install or launch only when the user requested simulator deployment. Report the exact
device, OS, bundle identifier, build result, and any failure output.

## TestFlight or App Store

Inspect signing configuration and existing release lanes first. Prepare an archive
with `xcodebuild clean archive` and project-local output paths. Before export/upload,
show the destination, archive path, app/version/build, signing team, and upload command;
proceed only after explicit user approval. If credentials or signing are missing,
stop and report the exact missing prerequisite without asking the user to paste secrets
into chat. Never submit App Store review automatically.

## Recovery and reporting

Read the full `xcodebuild` failure before proposing a fix. Resolve dependencies only
when the project already declares that package manager; do not alter signing or release
settings silently. After two failed attempts, stop with the relevant error and ask how
the user wants to proceed. Distinguish a local archive from a successful upload, and
an upload from TestFlight processing or App Store approval. Live Codex invocation and
Apple release behavior remain unverified until tested on a project with Xcode and
authorized signing.
