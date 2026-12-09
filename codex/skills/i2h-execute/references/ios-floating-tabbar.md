<!-- when: approved iOS inputs include a floating tab capsule -->
<!-- topics: source viewport, ArkUI Tabs, compatibility capsule, root ownership, UITest -->

# Floating iOS tab bar on HarmonyOS

Read the approved runtime frames and the SwiftUI or UIKit tab definition. Record the visible capsule bounds, selected background, labels, symbols and page order. The accessibility TabBar can have a full-screen-width frame while the visible capsule has side margins. Use the image for optical bounds and the tree for hit targets and selection.

Let the existing root owner use the same tab index, controllers, content instances and navigation stacks. Tabs, deep links and programmatic selection write to that index. Mount one shared bar and keep each page's UI independent.

## SDK and runtime selection

Use standard ArkUI `Tabs.barFloatingStyle` when the compile SDK declares it and the target meets API 26. Its native branch uses bottom, horizontal, overlapping Tabs. For a source with supported immersive appearance, start with a local `systemMaterial: new uiMaterial.ImmersiveMaterial({ style: uiMaterial.ImmersiveStyle.THIN, applyShadow: true, interactive: true })` when those declarations exist. Tune the material against the approved source. `maskColor` and `maskHeight` configure a mask. The outline and selection backing remain independently visible features. Check current compiler compatibility warnings. If the lowest version is below API 26 or unknown, guard the call and new material construction in the direct positive `deviceInfo.apiAvailable('26.0.0')` branch. The old-runtime branch must provide its own supported layout. When the compile SDK lacks the declarations, use the compatibility implementation throughout.

Keep the native branch when the signed render demonstrates all approved features. A shared overlay can supply a missing selection backing when the project's existing state and ArkUI layering can support it. Choose the mounted compatible capsule for unresolved native geometry or material when it matches the same evidence better. Use the source for capsule insets and icon sizes. The 0.15.0 sample uses demonstration values.

For the compatible capsule, place content Tabs and one floating control in the same bottom-aligned Stack. Set the content Tabs bar height to zero. Give the mounted bar a measured width and height, rounded edges and a bottom gap respecting the actual system inset. A full-width blurred native strip does not meet a source capsule requirement. Use background blur and a translucent theme color compatible with the selected SDK. Preserve contrast in light and dark mode.

Provide a shared selected backing driven by the authoritative tab index. Keep its surface out of hit testing so the three or more actual tab items remain clickable. Write the actual selected accessibility state from that index. A static frame can show the selected background. Verify movement and reduced-motion handling through interactions.

For a new approved `tab_surface` plan, the tool specifies a light tint `#A6FFFFFF` (166/255) and dark tint `#8C202026` (140/255) as the starting values for HarmonyOS glass tabs. These are the alpha values of the independent tint layer. The same screen's optical comparison still judges the combined blur and backdrop. Use `ui_dispatch.py apply-tab-tint --project-root . --dispatch-id …` to write both module color resources from the approved packet. An explicitly approved `floating_tab_tint` palette in the Plan intent overrides the defaults.

Mount a full-size passive layer in the clipped capsule, after the blur and before the selected backing and tab controls. Set `.backgroundColor($r('app.color.i2h_tab_backdrop_tint'))`, `.id('i2h-tab-backdrop-tint')` and `.hitTestBehavior(HitTestMode.None)`. G0 checks the resources and mounted hierarchy. First-package and CHECK-3 use the current signed package's native tree to verify the layer's actual ARGB, then judge the paired images, tab interactions and occlusion.

When a custom capsule controls a mounted `Tabs` with its native bar hidden, drive that instance through one retained `TabsController`. Synchronize the controller with the authoritative route index on both capsule taps and programmatic selection. Initialize the index on mount. Arbitrate native change callbacks only when native interactions are part of the source behavior, so a delayed callback cannot undo a later route. The `index` initializer and the capsule's selected styling can both look correct on launch while a tap leaves the mounted content unchanged.

Keep the top and bottom system insets at their respective owners. Verify the initial viewport against the approved source state. End padding lets users bring the last control above the capsule after scrolling. It does not move controls that sit under the bar before scrolling. Where the source deliberately shows content through a translucent bar, preserve the placement and review legibility against its frame. Keep the bar live only in the appropriate root presentation. Check the keyboard, modal and full-screen routes against their source behavior.

## Evidence

Capture the root and each tab on the same signed HAP, device and approved source scope. Use the visible capsule frame and selection from an actual stable container ID. Bind native arrival only after the expected content and control state are present in the foreground. Follow the project's established visual labeling and status contracts.

At the first signed checkpoint, exercise a visible capsule tab and an existing page action that selects another tab, when the source has one. Require both the selected accessibility state and the destination's visible content. This catches a disconnected content controller before the rest of the page scenarios are scheduled.

The mounted structure check is an early check for generated code. It checks the layout topology and ignores an unused helper or an unrelated positioning call. Evaluate optical geometry, material, selection movement and route behavior from native evidence. Use the [visual acceptance guide](ios-visual-acceptance.md) for relative geometry and [behavior verification](../../i2h-verify/references/check5-behavior-verify.md) for actual control visibility.

Formal viewport reports record the source tab occlusion method. When a unique narrower iOS capsule wrapper contains the observed tab buttons and the target occluding surfaces all belong to mounted custom capsules, compare the source and target capsule frames. Use the established source tab-button frames when the wrapper or target mounting evidence is incomplete. The tab and anchor must belong to the captured main window, with the tab drawn after the anchor. Historical reports replay their stored method. A larger target overlap remains an error, and matching overlaps still undergo appearance review and the separate control clipping check.
