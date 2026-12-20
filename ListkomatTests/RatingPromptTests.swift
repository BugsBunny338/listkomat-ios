import XCTest
@testable import Listkomat

/// The App Store rating request: asked once, right after the third ticket the
/// user actually sent. Whether the system then shows it is StoreKit's call.
final class RatingPromptTests: XCTestCase {

    private var defaults: UserDefaults!
    private let suite = "RatingPromptTests"

    override func setUp() {
        super.setUp()
        UserDefaults().removePersistentDomain(forName: suite)
        defaults = UserDefaults(suiteName: suite)
    }

    override func tearDown() {
        UserDefaults().removePersistentDomain(forName: suite)
        super.tearDown()
    }

    func testFirstTwoSentTicketsDoNotAsk() {
        let prompt = RatingPrompt(defaults: defaults)
        XCTAssertFalse(prompt.recordSentTicket())
        XCTAssertFalse(prompt.recordSentTicket())
    }

    func testThirdSentTicketAsks() {
        let prompt = RatingPrompt(defaults: defaults)
        _ = prompt.recordSentTicket()
        _ = prompt.recordSentTicket()
        XCTAssertTrue(prompt.recordSentTicket())
    }

    func testAsksOnlyOnce() {
        let prompt = RatingPrompt(defaults: defaults)
        for _ in 1...3 { _ = prompt.recordSentTicket() }
        for _ in 4...30 { XCTAssertFalse(prompt.recordSentTicket()) }
    }

    /// The count survives relaunches: a fresh instance reads the stored count.
    func testCountPersistsAcrossInstances() {
        _ = RatingPrompt(defaults: defaults).recordSentTicket()
        _ = RatingPrompt(defaults: defaults).recordSentTicket()
        XCTAssertTrue(RatingPrompt(defaults: defaults).recordSentTicket())
    }
}
