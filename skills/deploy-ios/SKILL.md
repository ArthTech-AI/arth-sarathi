---
name: deploy-ios
description: "Build and deploy iOS apps to Simulator, TestFlight, or App Store. Auto-detects Xcode project config, resolves signing, and validates builds. Usage: /deploy-ios <simulator|testflight|appstore> [--device name] [--scheme scheme] [--clean]"
user-invocable: true
arguments: "<simulator|testflight|appstore> [--device name] [--scheme scheme] [--clean]"
priority: 60
trigger: "deploy ios|xcode build|simulator|testflight|app store|iphone deploy|ipad deploy|ios release|run on simulator|build ios|archive ios"
---

# Deploy iOS Skill

Build and deploy iOS/iPadOS apps to Simulator, TestFlight, or App Store Connect.

## Phase 1: Detect Project

Find and validate the Xcode project configuration.

1. **Locate project file** — search for `*.xcworkspace` first (CocoaPods/SPM), fall back to `*.xcodeproj`
2. **List schemes** — run `xcodebuild -list` to discover available schemes
3. **Detect package manager** — check for `Package.swift` (SPM), `Podfile` (CocoaPods), `Cartfile` (Carthage)
4. **If CocoaPods detected** — verify `Pods/` exists, warn if stale (`pod install` needed)
5. **Read build settings** — `xcodebuild -showBuildSettings -scheme <scheme>` for bundle ID, SDK, deployment target

If no Xcode project found, STOP and tell the user this isn't an iOS project.

If the user didn't specify a scheme and multiple exist, ask which one to use.

## Phase 2: Resolve Target

Determine where to deploy based on user input or ask.

| Target | Flag | What it does |
|--------|------|-------------|
| **Simulator** | `simulator` (default) | Build + launch in iOS Simulator |
| **TestFlight** | `testflight` | Archive + upload to App Store Connect for beta testing |
| **App Store** | `appstore` | Archive + upload for App Store review |

If no target specified, default to `simulator`.

## Phase 3: Build

### Simulator Build

```bash
# List available simulators
xcrun simctl list devices available --json

# Boot simulator if needed (use --device flag or default to latest iPhone)
xcrun simctl boot "<device-udid>"

# Build for simulator
xcodebuild build \
  -workspace <Project>.xcworkspace \
  -scheme <scheme> \
  -destination "platform=iOS Simulator,name=<device>" \
  -configuration Debug \
  -derivedDataPath build/ \
  | xcpretty
```

If `--clean` flag passed, add `clean` before `build`:
```bash
xcodebuild clean build ...
```

**Device selection priority:**
1. `--device` flag value (e.g., `--device "iPhone 16 Pro"`)
2. Most recent iPhone simulator available
3. Any available iOS simulator

### TestFlight / App Store Build

```bash
# Clean + archive
xcodebuild clean archive \
  -workspace <Project>.xcworkspace \
  -scheme <scheme> \
  -configuration Release \
  -archivePath build/<scheme>.xcarchive \
  -destination "generic/platform=iOS" \
  CODE_SIGN_STYLE=Automatic \
  | xcpretty
```

**Signing requirements:**
- Automatic signing: `CODE_SIGN_STYLE=Automatic` (default, uses Xcode-managed profiles)
- Manual signing: User must provide `PROVISIONING_PROFILE_SPECIFIER` and `CODE_SIGN_IDENTITY`
- If signing fails, show the exact error and suggest: check Apple Developer account in Xcode > Settings > Accounts

## Phase 4: Deploy

### Simulator — Install & Launch

```bash
# Install the app
xcrun simctl install booted build/Build/Products/Debug-iphonesimulator/<AppName>.app

# Launch the app
xcrun simctl launch booted <bundle-identifier>
```

Open Simulator.app if not visible:
```bash
open -a Simulator
```

### TestFlight / App Store — Export & Upload

**Step 1: Create ExportOptions.plist**

```bash
cat > build/ExportOptions.plist << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>method</key>
    <string>app-store</string>
    <key>destination</key>
    <string>upload</string>
    <key>signingStyle</key>
    <string>automatic</string>
</dict>
</plist>
PLIST
```

**Step 2: Export + Upload (single command)**

The `destination: upload` in ExportOptions.plist causes `xcodebuild -exportArchive` to
upload directly to App Store Connect — no separate upload step needed.

```bash
xcodebuild -exportArchive \
  -archivePath build/<scheme>.xcarchive \
  -exportPath build/export \
  -exportOptionsPlist build/ExportOptions.plist \
  -allowProvisioningUpdates
```

**Authentication**: `xcodebuild -exportArchive` with `destination: upload` requires an
App Store Connect API key. Set up via:

```bash
# Place .p8 key file and set env vars
export APP_STORE_CONNECT_API_KEY_ID=<key-id>
export APP_STORE_CONNECT_API_ISSUER_ID=<issuer-id>
export APP_STORE_CONNECT_API_KEY_PATH=<path-to-AuthKey.p8>

# Or pass inline
xcodebuild -exportArchive \
  -archivePath build/<scheme>.xcarchive \
  -exportPath build/export \
  -exportOptionsPlist build/ExportOptions.plist \
  -authenticationKeyPath <path-to-AuthKey.p8> \
  -authenticationKeyID <key-id> \
  -authenticationKeyIssuerID <issuer-id>
```

**If authentication isn't configured:**
- Export without `destination: upload` (produces local IPA)
- Tell user to upload via **Transporter.app** or **App Store Connect web**

## Phase 5: Validate

### Simulator
1. Confirm app installed: `xcrun simctl listapps booted | grep <bundle-id>`
2. Check app launched (no crash): `xcrun simctl get_app_container booted <bundle-id>`
3. Report: device name, OS version, bundle ID, build time

### TestFlight / App Store
1. Confirm upload succeeded (exit code 0)
2. Report: archive path, IPA size, bundle version, build number
3. Remind user: TestFlight builds take 15-30 min to process before they appear

## Error Handling

### Common Failures

| Error | Cause | Fix |
|-------|-------|-----|
| `No signing certificate` | No Apple Developer account | Open Xcode > Settings > Accounts, sign in |
| `No profiles found` | Missing provisioning profile | Enable Automatic Signing in Xcode, or create profile in Apple Developer portal |
| `Simulator not found` | Device name mismatch | Run `xcrun simctl list devices` and pick valid name |
| `xcodebuild: error: ... not found` | Wrong scheme name | Run `xcodebuild -list` and use correct scheme |
| `pod install` needed | Stale/missing Pods | Run `pod install` in project directory |
| `SPM resolution failed` | Package dependency issue | Run `xcodebuild -resolvePackageDependencies` |
| `The request timed out` | Network issue during upload | Retry upload, check connection |

### Build Failure Recovery

1. Read the FULL error output — don't guess
2. If signing error: check team ID, bundle ID, and provisioning profile
3. If dependency error: resolve packages first, then rebuild
4. If `--clean` wasn't used: retry with `--clean`
5. After 2 failed attempts: STOP, show full error log, ask user for guidance

## Fastlane Integration

If `fastlane/` directory exists in the project, prefer Fastlane over raw xcodebuild:

```bash
# Simulator
fastlane run build_app scheme:<scheme> destination:"platform=iOS Simulator,name=<device>" skip_archive:true

# TestFlight
fastlane pilot upload

# App Store (if lane exists)
fastlane release
```

Check for existing lanes first: `fastlane lanes`

## Composability

- **After simulator deploy**: Use computer-use MCP to interact with the running app
- **After TestFlight upload**: Check status at App Store Connect
- **Build failures**: Use `/fix` skill for code-level issues
- **Dependency issues**: Resolve manually (pod install, SPM resolve) then retry

## Cost

~3-7 units per invocation.

**Spawn ladder:** 0-1 Haiku (only if signing/profile resolution needs help).
**Inline:** xcodebuild, xcrun, fastlane (if a lane exists).

Tier weights: Haiku=1, Sonnet=7, Opus=50.
