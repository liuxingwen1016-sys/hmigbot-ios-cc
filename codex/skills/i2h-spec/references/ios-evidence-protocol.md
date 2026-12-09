# iOS runtime evidence protocol

`ios_runtime_capture.py` may publish a current evidence manifest beside each
state capture. A real XCTest command also publishes a same-run foreground
receipt after the app and requested page are ready, then waits for the capture
acknowledgement written after the PNG is taken. The manifest binds the PNG,
accessibility JSON, foreground receipt and, when present, acknowledgement to the read-only iOS
source, exact Simulator UDID, app bundle, scenario, configuration and
checkpoint. A missing Simulator or Harmony endpoint is recorded as
`not_run` or `blocked` and never converted into a visual pass.

For a same-run XCTest capture, the runner queries the actual Simulator app
container before and after the screenshot. It validates the bundle ID and build
metadata and checks that the installed path and bundle digest stay stable. The
manifest uses the installed digest as `identity.build_sha256` and records the
requested digest separately under `build_binding`. A failed identity check
blocks the capture before acknowledgement. For `xctest_app` batches, the host
observations bracket validation of the screenshot and tree produced by XCTest.
Captures made with a pre-existing accessibility JSON file have no XCTest
foreground handshake.

Use the extra identity fields when a runtime capture is selected for Spec:

```bash
python3 .agents/skills/i2h-spec/scripts/ios_runtime_capture.py \
  --source-root "$IOS_PATH" \
  --device-id "$IOS_SIMULATOR_UDID" \
  --require-device-id \
  --scenario-id demoapp-smoke \
  --configuration-id Debug \
  --checkpoint-id home-normal \
  ...
```

Validate a manifest before reusing it:

```bash
python3 .agents/skills/i2h-spec/scripts/ios_evidence_protocol.py \
  validate --manifest spec/baseline/ui-snapshots/page/states/normal/manifest.json
```

Pairing validates the iOS and HarmonyOS captures for the same page, state and
checkpoint. Run `pair --source <manifest> --target <manifest> --output <report>`
to obtain the verified `evidence` object. The score remains `null` until you
pass `--review <review.json>` with that exact `evidence` and an explicit
`differences` array. Supply an empty array only after reviewing both images.
Each optional `exceptions` entry binds the difference ID, observation digest,
matching category and reason, and the same four manifest and screenshot hashes.
Functional differences such as missing controls and incorrect routes remain
failures. Pairing always sets `formal_visual_verified=false`.
