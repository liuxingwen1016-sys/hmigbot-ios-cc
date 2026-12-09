#!/usr/bin/env python3
"""Run an external XCUITest accessibility probe without touching the iOS source.

The iOS source project is treated as read-only.  This helper makes a temporary
copy, appends one probe test to the existing UI-test source file, and runs only
that test.  The probe writes the XCUITest debug description to
``TEST_RUNNER_I2H_UI_JSON_OUT`` so ``ios_runtime_capture.py`` can pair it with
the Simulator screenshot.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


PROBE_MARKER = "// i2h-external-accessibility-probe"


PROBE_SOURCE = r'''

// i2h-external-accessibility-probe
import CryptoKit
import CoreFoundation

final class I2HAccessibilityCaptureTests: XCTestCase {
    private struct CaptureState: Decodable {
        let page_id: String
        let state_id: String
        let bundle_id: String
        let navigation_json: String
        let output_dir: String
        let capture_mode: String?
        let launch_mode: String?
    }

    @MainActor func testI2HAccessibilityCapture() throws {
        let environment = ProcessInfo.processInfo.environment
        if let batch = environment["TEST_RUNNER_I2H_CAPTURE_BATCH"] ?? environment["I2H_CAPTURE_BATCH"] {
            try captureBatch(at: URL(fileURLWithPath: batch))
            return
        }
        let output = environment["TEST_RUNNER_I2H_UI_JSON_OUT"] ?? environment["I2H_UI_JSON_OUT"]
        guard let output else { return }

        let app = XCUIApplication()
        app.launchArguments = ["--uitesting"]
        app.launch()
        let page = environment["TEST_RUNNER_I2H_PAGE_ID"] ?? environment["I2H_PAGE_ID"] ?? ""
        let navigationJSON = environment["TEST_RUNNER_I2H_NAVIGATION_JSON"] ?? environment["I2H_NAVIGATION_JSON"] ?? ""
        try requireReady(app: app, page: page, navigationJSON: navigationJSON)
        let bundleID = environment["TEST_RUNNER_I2H_BUNDLE_ID"] ?? environment["I2H_BUNDLE_ID"] ?? ""
        let stateID = environment["TEST_RUNNER_I2H_STATE_ID"] ?? environment["I2H_STATE_ID"] ?? "default"
        try writeAccessibility(app: app, page: page, stateID: stateID, bundleID: bundleID,
                               to: URL(fileURLWithPath: output))
        if let receipt = environment["TEST_RUNNER_I2H_FOREGROUND_RECEIPT_OUT"] ?? environment["I2H_FOREGROUND_RECEIPT_OUT"] {
            try writeForeground(page: page, stateID: stateID, bundleID: bundleID,
                                to: URL(fileURLWithPath: receipt))
        }
        if let acknowledgement = environment["TEST_RUNNER_I2H_FOREGROUND_CAPTURE_ACK_OUT"] ?? environment["I2H_FOREGROUND_CAPTURE_ACK_OUT"] {
            let timeout = Double(environment["TEST_RUNNER_I2H_FOREGROUND_ACK_TIMEOUT"] ?? environment["I2H_FOREGROUND_ACK_TIMEOUT"] ?? "60") ?? 60
            try waitForAcknowledgement(at: URL(fileURLWithPath: acknowledgement), timeout: timeout)
        }
    }

    @MainActor private func captureBatch(at plan: URL) throws {
        let states = try JSONDecoder().decode([CaptureState].self, from: Data(contentsOf: plan))
        for state in states {
            let output = URL(fileURLWithPath: state.output_dir, isDirectory: true)
            let app = XCUIApplication(bundleIdentifier: state.bundle_id)
            let launchMode = state.launch_mode ?? "ui_testing"
            guard ["ui_testing", "standard"].contains(launchMode) else {
                throw readinessError("unknown capture launch mode: \(launchMode)")
            }
            app.launchArguments = launchMode == "standard" ? [] : ["--uitesting"]
            app.launch()
            defer { app.terminate() }
            do {
                let appCapture = state.capture_mode == "xctest_app"
                try requireReady(app: app, page: state.page_id, navigationJSON: state.navigation_json,
                                 immediateAnchors: appCapture)
                let tree = output.appendingPathComponent("ios-accessibility.json")
                let receipt = output.appendingPathComponent("foreground-receipt.json")
                let screenshot = appCapture ? app.screenshot().pngRepresentation : nil
                try writeAccessibility(app: app, page: state.page_id, stateID: state.state_id,
                                       bundleID: state.bundle_id, to: tree)
                var capture: [String: Any] = [:]
                if let screenshot {
                    guard let navigation = try JSONSerialization.jsonObject(with: Data(state.navigation_json.utf8)) as? [String: Any],
                          let anchors = navigation["anchors"] as? [[String: Any]], !anchors.isEmpty,
                          waitForAnchor(anchors, app: app, immediate: true),
                          app.state == .runningForeground else {
                        throw readinessError("target state changed during XCTest app capture")
                    }
                    try screenshot.write(to: output.appendingPathComponent("ios-runtime.png"), options: .atomic)
                    capture = ["capture_mode": "xctest_app",
                               "screenshot_sha256": hexDigest(screenshot),
                               "ui_json_sha256": hexDigest(try Data(contentsOf: tree))]
                }
                if state.launch_mode != nil { capture["launch_mode"] = launchMode }
                try writeForeground(page: state.page_id, stateID: state.state_id, bundleID: state.bundle_id,
                                    to: receipt, capture: capture)
                try waitForAcknowledgement(at: output.appendingPathComponent("foreground-capture-ack.json"), timeout: 60)
            } catch {
                try error.localizedDescription.write(to: output.appendingPathComponent("capture-error.txt"),
                                                     atomically: true, encoding: .utf8)
            }
        }
    }

    private func waitForAcknowledgement(at path: URL, timeout: Double) throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !FileManager.default.fileExists(atPath: path.path) {
            if Date() >= deadline {
                throw NSError(domain: "i2h.accessibility", code: 2,
                              userInfo: [NSLocalizedDescriptionKey: "foreground screenshot acknowledgement timed out"])
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
    }

    @MainActor private func writeAccessibility(app: XCUIApplication, page: String, stateID: String,
                                                bundleID: String, to output: URL) throws {
        let payload: [String: Any] = [
            "page_id": page,
            "state_id": stateID,
            "foreground_bundle_id": bundleID,
            "foreground_state": "runningForeground",
            "debug_description": app.debugDescription,
        ]
        try JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted]).write(to: output, options: .atomic)
    }

    private func hexDigest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    private func writeForeground(page: String, stateID: String, bundleID: String,
                                 to receipt: URL, capture: [String: Any] = [:]) throws {
        let payload: [String: Any] = [
            "schema": "hmigbot-ios-foreground-receipt/1",
            "bundle_id": bundleID,
            "page_id": page,
            "state_id": stateID,
            "state": "runningForeground",
            "ready": true,
        ].merging(capture) { old, _ in old }
        try JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted]).write(to: receipt, options: .atomic)
    }

    private func readinessError(_ message: String) -> NSError {
        NSError(domain: "i2h.accessibility", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
    }

    @MainActor private func requireReady(app: XCUIApplication, page: String, navigationJSON: String,
                                         immediateAnchors: Bool = false) throws {
        guard app.waitForExistence(timeout: 10) else {
            throw readinessError("target app did not launch")
        }
        if navigationJSON.isEmpty {
            guard navigateFallback(app: app, page: page) else {
                throw readinessError("target page anchor did not become ready")
            }
        } else {
            guard let payload = try? JSONSerialization.jsonObject(with: Data(navigationJSON.utf8)) as? [String: Any],
                  let steps = payload["steps"] as? [[String: Any]] else {
                throw readinessError("invalid navigation payload")
            }
            let anchors = payload["anchors"] as? [[String: Any]]
            for anchor in anchors ?? [] {
                _ = try applicationForTarget(target: anchor, app: app, allowSpringboard: false)
            }
            for (index, step) in steps.enumerated() {
                guard try perform(step: step, app: app) else {
                    throw readinessError("navigation step \(index + 1) did not complete")
                }
            }
            let ready: Bool
            if let seconds = payload["anchor_wait_seconds"] as? Double, seconds > 0, seconds <= 8 {
                ready = awaitAnchors(anchors, app: app, seconds: seconds)
            } else {
                ready = waitForAnchor(anchors, app: app, immediate: immediateAnchors)
            }
            guard ready else {
                throw readinessError("target page anchor did not become ready")
            }
            if (payload["keyboard_visible"] as? Bool) == true {
                try requireVisibleKeyboard(app: app)
            }
        }
        guard app.state == .runningForeground else {
            throw readinessError("target app is not in the foreground")
        }
    }

    @MainActor private func navigateFallback(app: XCUIApplication, page: String) -> Bool {
        switch page {
        case "page_0001_RootView", "page_0002_HomeView":
            return app.buttons["prepareRecipe"].waitForExistence(timeout: 10)
        case "page_0003_BeanLibraryView":
            guard app.tabBars.buttons["豆档案"].waitForExistence(timeout: 5) else { return false }
            app.tabBars.buttons["豆档案"].tap()
            return app.buttons["addBean"].waitForExistence(timeout: 5)
        case "page_0007_RecipeView":
            guard app.buttons["prepareRecipe"].waitForExistence(timeout: 5) else { return false }
            app.buttons["prepareRecipe"].tap()
            return app.staticTexts["targetWater"].waitForExistence(timeout: 5)
        case "page_0008_BrewView":
            guard app.buttons["prepareRecipe"].waitForExistence(timeout: 5) else { return false }
            app.buttons["prepareRecipe"].tap()
            guard app.buttons["startBrew"].waitForExistence(timeout: 5) else { return false }
            app.buttons["startBrew"].tap()
            return app.buttons["finishEarly"].waitForExistence(timeout: 5)
        default:
            return app.exists
        }
    }

    @MainActor private func requireVisibleKeyboard(app: XCUIApplication) throws {
        let keyboard = app.keyboards.firstMatch
        let deadline = Date().addingTimeInterval(8)
        var previous: CGRect? = nil
        var lastObserved: CGRect? = nil
        var viewport: CGRect? = nil
        while Date() < deadline {
            if keyboard.exists {
                let frame = keyboard.frame
                let appFrame = app.frame
                lastObserved = frame
                viewport = appFrame
                let visible = frame.intersection(appFrame)
                if frame.height > 0 && !visible.isNull && visible.height >= frame.height * 0.9 {
                    if previous == frame { return }
                    previous = frame
                } else {
                    previous = nil
                }
            }
            Thread.sleep(forTimeInterval: 0.15)
        }
        if let frame = lastObserved, let appFrame = viewport {
            throw readinessError("software keyboard did not stabilize inside the app viewport (keyboard=\(frame), viewport=\(appFrame))")
        }
        throw readinessError("software keyboard was not observed")
    }

    @MainActor private func applicationForTarget(target: [String: Any], app: XCUIApplication,
                                                   allowSpringboard: Bool) throws -> XCUIApplication {
        guard target["scope"] == nil || target["scope"] is String else {
            throw readinessError("navigation target scope must be a string")
        }
        let scope = target["scope"] as? String ?? "app"
        if scope == "app", target["application"] == nil { return app }
        guard allowSpringboard, scope == "springboard",
              target["application"] as? String == "com.apple.springboard" else {
            throw readinessError("navigation target requires app scope or an explicit SpringBoard tap")
        }
        // Query the existing system UI only; never launch or activate SpringBoard.
        return XCUIApplication(bundleIdentifier: "com.apple.springboard")
    }

    @MainActor private func perform(step: [String: Any], app: XCUIApplication) throws -> Bool {
        let action = step["action"] as? String ?? ""
        let target = step["target"] as? [String: Any]
        if let target, target["frame_pt"] != nil || target["window_size_pt"] != nil {
            guard action == "tap" else {
                throw readinessError("frame selectors support button taps only")
            }
        }
        let queryApp: XCUIApplication
        if let target {
            queryApp = try applicationForTarget(target: target, app: app, allowSpringboard: action == "tap")
        } else {
            queryApp = app
        }
        let systemTarget = target?["scope"] as? String == "springboard"
        var optional = false
        if let value = step["optional"] {
            guard action == "tap", systemTarget, let number = value as? NSNumber,
                  CFGetTypeID(number) == CFBooleanGetTypeID() else {
                throw readinessError("optional must be a boolean on an explicit SpringBoard tap")
            }
            optional = number.boolValue
        }
        if systemTarget, step["reveal_swipes"] != nil {
            throw readinessError("SpringBoard taps do not support reveal_swipes")
        }
        if action == "wait" { return true }
        if action == "swipe_up" { app.swipeUp(); return true }
        if action == "swipe_down" { app.swipeDown(); return true }
        guard let target, let element = find(target: target, app: queryApp) else { return false }
        if let swipes = step["reveal_swipes"] as? Int {
            for _ in 0..<max(0, min(swipes, 5)) { if element.isHittable { break }; app.swipeUp() }
        }
        guard element.waitForExistence(timeout: 8) else { return optional }
        if action == "type_text" {
            guard element.isHittable, let text = step["text"] as? String else { return false }
            element.tap(); element.typeText(text); return true
        }
        guard action == "tap" else { return false }
        if systemTarget, !element.isHittable { return false }
        element.tap(); return true
    }

    @MainActor private func waitForAnchor(_ anchors: [[String: Any]]?, app: XCUIApplication,
                                          immediate: Bool = false) -> Bool {
        guard let anchors else { return true }
        for anchor in anchors {
            guard let element = find(target: anchor, app: app),
                  (immediate ? element.exists : element.waitForExistence(timeout: 8)) else { return false }
            if (anchor["hittable"] as? Bool) == true, !element.isHittable { return false }
            if let expected = anchor["value"] as? String {
                guard let observed = element.value, String(describing: observed) == expected else { return false }
            }
        }
        return true
    }

    @MainActor private func awaitAnchors(_ anchors: [[String: Any]]?, app: XCUIApplication,
                                         seconds: Double) -> Bool {
        let deadline = ProcessInfo.processInfo.systemUptime + seconds
        while true {
            if waitForAnchor(anchors, app: app, immediate: true) { return true }
            let remaining = deadline - ProcessInfo.processInfo.systemUptime
            if remaining <= 0 || app.state != .runningForeground { return false }
            Thread.sleep(forTimeInterval: min(0.10, remaining))
        }
    }

    @MainActor private func find(target: [String: Any], app: XCUIApplication) -> XCUIElement? {
        let kind = target["element"] as? String ?? "any"
        let query: XCUIElementQuery
        switch kind {
        case "button": query = app.buttons
        case "tab_button": query = app.tabBars.buttons
        case "static_text": query = app.staticTexts
        case "text_field": query = app.textFields
        case "search_field": query = app.searchFields
        case "navigation_bar": query = app.navigationBars
        case "switch": query = app.switches
        default: query = app.descendants(matching: .any)
        }
        if target["frame_pt"] != nil || target["window_size_pt"] != nil {
            guard kind == "button", let hit = target["hittable"] as? NSNumber,
                  CFGetTypeID(hit) == CFBooleanGetTypeID(), hit.boolValue,
                  (target["scope"] as? String ?? "app") == "app", target["application"] == nil,
                  target["identifier"] == nil, target["label"] == nil, target["label_contains"] == nil,
                  let boxNumbers = target["frame_pt"] as? [NSNumber], boxNumbers.count == 4,
                  let sizeNumbers = target["window_size_pt"] as? [NSNumber], sizeNumbers.count == 2,
                  (boxNumbers + sizeNumbers).allSatisfy({ CFGetTypeID($0) != CFBooleanGetTypeID() }) else { return nil }
            let box = boxNumbers.map { $0.doubleValue }
            let size = sizeNumbers.map { $0.doubleValue }
            guard
                  (box + size).allSatisfy({ $0.isFinite }),
                  box[0] >= 0, box[1] >= 0, box[2] > 0, box[3] > 0, size[0] > 0, size[1] > 0,
                  box[0] + box[2] <= size[0], box[1] + box[3] <= size[1] else { return nil }
            let tolerance = 0.75
            let window = app.frame
            guard window.origin.x.isFinite, window.origin.y.isFinite,
                  window.width.isFinite, window.height.isFinite,
                  abs(window.origin.x) <= tolerance, abs(window.origin.y) <= tolerance,
                  abs(window.width - size[0]) <= tolerance,
                  abs(window.height - size[1]) <= tolerance else { return nil }
            let candidates = query.allElementsBoundByIndex.filter { element in
                let frame = element.frame
                return element.exists && frame.origin.x.isFinite && frame.origin.y.isFinite
                    && frame.width.isFinite && frame.height.isFinite
                    && abs(frame.origin.x - box[0]) <= tolerance
                    && abs(frame.origin.y - box[1]) <= tolerance
                    && abs(frame.width - box[2]) <= tolerance
                    && abs(frame.height - box[3]) <= tolerance
            }
            guard candidates.count == 1, candidates[0].isHittable else { return nil }
            return candidates[0]
        }
        let matches: XCUIElementQuery
        if let identifier = target["identifier"] as? String { matches = query.matching(identifier: identifier) }
        else if let label = target["label"] as? String { matches = query.matching(NSPredicate(format: "label == %@", label)) }
        else if let label = target["label_contains"] as? String { matches = query.matching(NSPredicate(format: "label CONTAINS %@", label)) }
        else { return nil }
        if (target["hittable"] as? Bool) == true {
            let candidates = matches.allElementsBoundByIndex
            // Preserve the missing-element proxy and its normal existence wait.
            if candidates.isEmpty { return matches.firstMatch }
            return candidates.first(where: { $0.exists && $0.isHittable })
        }
        return matches.firstMatch
    }
}
'''


def xcode_project_arguments(project: Path) -> list[str]:
    """Select the explicitly supplied Xcode container; never infer a sibling."""
    flags = {".xcodeproj": "-project", ".xcworkspace": "-workspace"}
    if project.suffix not in flags:
        raise ValueError(f"expected an explicit .xcodeproj or .xcworkspace path: {project}")
    return [flags[project.suffix], str(project)]


def copy_tree(source_root: Path, destination_root: Path) -> None:
    """Copy the source project while avoiding generated build directories."""
    ignored = shutil.ignore_patterns(".git", "build", "DerivedData", ".build")
    shutil.copytree(source_root, destination_root, ignore=ignored)


def append_probe(source_root: Path, relative_test_file: str) -> Path:
    relative = Path(relative_test_file)
    source_root = source_root.resolve()
    test_file = (source_root / relative).resolve()
    if relative.is_absolute() or not test_file.is_relative_to(source_root):
        raise ValueError("XCUITest source file must be relative to the staged source root")
    if not test_file.is_file():
        raise RuntimeError(f"XCUITest source file not found: {test_file}")
    content = test_file.read_text(encoding="utf-8")
    if PROBE_MARKER not in content:
        test_file.write_text(content.rstrip() + PROBE_SOURCE + "\n", encoding="utf-8")
    return test_file


def run_probe(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    if not project.exists():
        raise RuntimeError(f"Xcode project not found: {project}")
    xcode_project_arguments(project)
    output = os.environ.get("TEST_RUNNER_I2H_UI_JSON_OUT") or os.environ.get("I2H_UI_JSON_OUT")
    if not output:
        raise RuntimeError("TEST_RUNNER_I2H_UI_JSON_OUT or I2H_UI_JSON_OUT is required")

    with tempfile.TemporaryDirectory(prefix="i2h-xctest-") as directory:
        copy_root = Path(directory) / project.parent.name
        copy_tree(project.parent, copy_root)
        append_probe(copy_root, args.test_source)
        copied_project = copy_root / project.name
        derived_data = Path(args.derived_data).expanduser().resolve()
        command = [
            "xcodebuild",
            "test",
            *xcode_project_arguments(copied_project),
            "-scheme",
            args.scheme,
            "-destination",
            args.destination,
            "-derivedDataPath",
            str(derived_data),
            f"-only-testing:{args.test_target}/I2HAccessibilityCaptureTests/testI2HAccessibilityCapture",
        ]
        log_path = Path(args.log).expanduser().resolve() if args.log else None
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(command, text=True, capture_output=True, timeout=args.timeout, env=os.environ.copy())
        if log_path:
            log_path.write_text(completed.stdout + "\nSTDERR\n" + completed.stderr, encoding="utf-8")
        if completed.returncode != 0:
            tail = (completed.stderr or completed.stdout)[-6000:]
            raise RuntimeError(f"xcodebuild accessibility probe failed with exit {completed.returncode}:\n{tail}")
    if not Path(output).is_file():
        raise RuntimeError(f"probe completed without writing {output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="explicit read-only .xcodeproj or .xcworkspace path; no sibling inference")
    parser.add_argument("--scheme", required=True)
    parser.add_argument("--destination", required=True, help="xcodebuild simulator destination")
    parser.add_argument("--derived-data", required=True)
    parser.add_argument("--test-target", required=True, help="XCUITest target in the selected scheme")
    parser.add_argument("--test-source", required=True, help="existing Swift test file relative to the project root")
    parser.add_argument("--log")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(argv)
    try:
        return run_probe(args)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=os.sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
