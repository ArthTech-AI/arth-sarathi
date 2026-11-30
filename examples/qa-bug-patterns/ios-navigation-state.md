# iOS Navigation State Failure Patterns

Common iOS simulator failures caught by the `qa-ios` agent during screen
navigation via `xcrun simctl` + computer-use tap sequences.

## Patterns

- **Back-navigation state loss**: tapping the back button returns to the previous screen but that screen re-fetches its data from scratch instead of restoring cached state. Symptoms: loading spinner visible on return to a screen that was previously loaded, or scroll position reset to top. Look for `viewWillAppear` triggering full reloads.

- **Tab-switch state reset**: switching between tab bar items and returning causes a view controller to re-initialize, losing form input or scroll position. Common in SwiftUI `TabView` with incorrect `@State` scoping — state should live in the parent view or a shared `@StateObject`, not the tab child.

- **Modal dismissal residuals**: after dismissing a modal (sheet or full-screen), the presenting view shows stale data from before the modal (e.g., a count badge not updated) or the modal dismiss animation leaves a visual artifact (half-visible sheet, dark overlay that does not fade). Check that `dismiss(animated:)` completion handlers trigger a data refresh.

- **Simulator vs device coordinate mismatch**: tap coordinates tuned for a specific simulator scale factor (e.g., 2x on iPhone SE) produce off-target taps on a different device (e.g., 3x on iPhone 16 Pro). Always record `iosScreens` tap coordinates in logical points (UIKit points), not physical pixels. iPhone 16 logical width: 390pt.

- **SpringBoard not settled after boot**: the simulator shows `Booted` in `xcrun simctl list` but the SpringBoard home screen is still animating, causing the app launch to miss or the first screenshot to show the home screen instead of the app. Mitigation: add 2000ms wait after confirmed boot before calling `xcrun simctl launch`.
