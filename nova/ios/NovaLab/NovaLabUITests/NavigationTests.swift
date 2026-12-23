import XCTest

@MainActor
final class NavigationTests: XCTestCase {
    func testSettingsFromProfile() {
        let app = XCUIApplication()
        app.launch()
        let profile = app.buttons["Profilo e impostazioni"]
        XCTAssertTrue(profile.waitForExistence(timeout: 10))
        profile.tap()
        app.buttons["Impostazioni"].tap()
        XCTAssertTrue(app.switches["Feedback aptico"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.sliders["Velocità di lettura"].exists)
    }

    func testTapTranscriptHidesKeyboardAndPreservesDraft() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.buttons["Chat"].waitForExistence(timeout: 10))
        app.buttons["Chat"].tap()
        let field = app.descendants(matching: .any)["draft"].firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("Una bozza")
        let keyboard = app.keyboards.firstMatch
        XCTAssertTrue(keyboard.waitForExistence(timeout: 3))
        app.scrollViews["transcript"].coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 3))
        XCTAssertEqual(field.value as? String, "Una bozza")
        XCTAssertFalse(app.buttons["Invia messaggio"].isEnabled)
    }

    func testUnpairedChatOpensProfile() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.buttons["Chat"].waitForExistence(timeout: 10))
        app.buttons["Chat"].tap()
        app.buttons["Apri il profilo"].tap()
        XCTAssertTrue(app.buttons["Connetti"].waitForExistence(timeout: 5))
        app.buttons["Fine"].tap()
        XCTAssertTrue(app.buttons["Chat"].waitForExistence(timeout: 5))
    }
}
