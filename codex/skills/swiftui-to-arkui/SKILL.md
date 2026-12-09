---
name: swiftui-to-arkui
description: Audit, plan, and migrate iOS UIKit/SwiftUI projects into HarmonyOS ArkUI/ETS in controlled feature batches. Use when you need to port an iOS View-based UI to ArkUI, especially for ViewController/SwiftUI View/Storyboard/XIB codebases where one-shot migrations miss subviews or components, produce wrong screens, or leave syntax and build errors.
metadata:
  type: domain
  domain: migration
  tags:
  - migration
  - ios
  - uikit
  - swiftui
  - arkui
---
# SwiftUI / UIKit to ArkUI

Use this skill for page-family UI migration and dependency audits. Preserve the
requested application scope, including child views, cells, navigation targets,
sheets, alerts, Storyboards, XIBs and referenced resources. Business logic and
platform services use their corresponding migration skills; rendering a page
does not prove those features complete.

## Choose the existing migration phase

This helper shares the installed i2h pipeline's inventory and receipts. It does
not maintain a second `.codex/ui-migration/` completion system.

- For a new source audit, load [i2h-spec](../i2h-spec/SKILL.md) and follow its
  source scanning and semantic dependency review. Static extraction is an input
  to that review, not proof of complete target or inheritance coverage.
- For approved specifications that need a plan, load
  [i2h-plan](../i2h-plan/SKILL.md). Preserve every approved page and state.
- For page conversion or repair, load [i2h-execute](../i2h-execute/SKILL.md),
  then its [converter protocol](../i2h-execute/references/agent-prompts/1-converter.md)
  and [shared page contract](../i2h-execute/references/agent-prompts/_common.md).
  Use the frozen dispatch packet's source, UI specification, resources, write
  scope and outputs. Resume valid existing artifacts rather than restarting.

A project without approved inputs can receive a source audit and proposed
inventory; do not invent approval, baseline screenshots or delivery receipts.

## Audit dependencies before and after each page family

Read the source declaration and its called custom components, not just a file
whose name resembles the page. Check relevant target membership and resource
references in the Xcode project as well as source files. Record each discovered
item in the phase's existing inventory, with its source location, target owner,
and handled or unresolved status:

- SwiftUI custom child views; navigation destinations; sheets, alerts and
  confirmation dialogs; bindings, observed state and environment dependencies.
- UIKit child controllers (`addChild`), custom subviews (`addSubview`), table
  and collection cells, pushed or presented controllers, Storyboard segues,
  XIB classes and reuse identifiers.
- Referenced images, catalogs, colors and localized strings; conditional or
  indirect destinations that static name matching cannot resolve.

After conversion, trace those items to target components and real handlers.
Add uncovered dependencies to the same inventory and report; implement them in
this batch when within its write scope, otherwise leave them explicitly open.
Do not omit unsupported custom rendering, player surfaces or platform services,
or count TODOs as working behavior.

## Convert using the approved target contract

Use the page's approved state model and navigation host. A page nested in an
existing Navigation host must not introduce a second application entry point.
Do not blindly copy old V1 decorator mappings into a V2 project: use the state
management contract and patterns selected by the plan and converter protocol.
Use the existing design tokens and resource mappings, and check uncertain APIs
with the installed knowledge verifier.

For scrollable pages under floating tabs, distinguish a clipped viewport from
content under an overlay. Keep bottom clearance in the scrolling content where
required by the host contract, preserve the source's initial state, and verify
both the initial frame and reachability after scrolling. See
[floating tabs](../i2h-execute/references/ios-floating-tabbar.md) and
[layout fidelity](../i2h-execute/references/layout-fidelity.md) when applicable.

## Use executable delivery and build checks

Run the installed i2h-execute `scripts/ui_dispatch.py` commands through the
execute protocol: `check-inputs`, `prepare`, and `complete` bind each attempt to
its actual source and output. Use `scripts/ui_delivery_gate.py` for G0/G1 and
`scripts/host_build_checkpoint.py` for the real target build. Read their CLI
help and the execute instructions for the current arguments; keep outputs
inside the project execution evidence directory.

Dependency review, structural delivery, compilation, runtime behavior and visual
comparison are separate evidence. A successful build or clickable button cannot
stand in for the others. Follow the existing
[visual acceptance](../i2h-execute/references/ios-visual-acceptance.md) and
[i2h-verify](../i2h-verify/SKILL.md) for required device checks. Preserve original
scope and repair history; report remaining failures without marking completion.
