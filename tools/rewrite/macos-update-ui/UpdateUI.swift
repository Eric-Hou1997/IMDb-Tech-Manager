import XCTest

final class UpdateUI: XCTestCase {
    func testPublishedUpdater() throws {
        continueAfterFailure = false
        let fm = FileManager.default
        let work = URL(fileURLWithPath: "/Users/Shared/itm-published-update-check", isDirectory: true)
        let app = XCUIApplication(url: work.appendingPathComponent("IMDb Tech Manager.app"))
        app.launchEnvironment["REWRITE_PROBE_REPORT"] = work.appendingPathComponent("events.jsonl").path
        app.launch()
        func button(_ id: String, _ title: String) -> XCUIElement {
            app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@ OR title == %@", id, title, title)).firstMatch
        }
        func show(_ element: XCUIElement) -> Bool {
            if element.exists && element.isHittable {return true}
            let point = app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.55, dy: 0.70))
            for direction in [-1.0, 1.0] {
                for _ in 0..<12 {
                    point.scroll(byDeltaX: 0, deltaY: direction * 450)
                    if element.exists && element.isHittable {return true}
                }
            }
            return false
        }
        let settings = button("openSettings", "设置")
        XCTAssertTrue(settings.waitForExistence(timeout: 45), app.debugDescription)
        settings.click()
        let expected = fm.fileExists(atPath: work.appendingPathComponent("probe-only").path) ? "已是最新版本" : "下载并安装"
        let action = button("checkTechUpdate", expected)
        XCTAssertTrue(action.waitForExistence(timeout: 30), app.debugDescription)
        XCTAssertTrue(show(action), app.debugDescription)
        let ready = NSPredicate { _,_ in action.exists && [action.label, action.title, action.value as? String ?? ""].contains(expected) }
        let checked = expectation(for: ready, evaluatedWith: action)
        wait(for: [checked], timeout: 75)
        if expected == "已是最新版本" {return}
        action.click()
        let confirm = button("confirmTechInstall", "继续下载并安装")
        XCTAssertTrue(confirm.waitForExistence(timeout: 10))
        XCTAssertTrue(show(confirm), app.debugDescription)
        confirm.click()
        let done = NSPredicate { _,_ in
            let plist = work.appendingPathComponent("IMDb Tech Manager.app/Contents/Info.plist")
            return (NSDictionary(contentsOf: plist)?["CFBundleShortVersionString"] as? String) ==
                (try? String(contentsOf: work.appendingPathComponent("expected-version"), encoding: .utf8))
        }
        wait(for: [expectation(for: done, evaluatedWith: nil)], timeout: 220)
        // Let the replacement finish its frontend health check before XCTest tears down.
        let healthy = work.appendingPathComponent("verified")
        wait(for: [expectation(for: NSPredicate { _,_ in fm.fileExists(atPath: healthy.path) }, evaluatedWith: nil)], timeout: 70)
    }
}
