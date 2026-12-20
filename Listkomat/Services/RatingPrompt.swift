import Foundation

/// When to ask for an App Store rating: once, right after the third ticket the
/// user actually sent. Three purchases means the app has worked for them, and
/// ratings are what lift the app in store search. Android asks at the same
/// moment (RatingPrompt.kt). StoreKit decides whether the request really shows
/// (at most three times a year, never once the user has rated), so asking only
/// once keeps us well clear of nagging.
struct RatingPrompt {
    static let askAfterSentTickets = 3
    private static let countKey = "sentTicketCount"

    var defaults: UserDefaults = .standard

    /// Counts one sent ticket; true when this is the send to ask after.
    func recordSentTicket() -> Bool {
        let count = defaults.integer(forKey: Self.countKey) + 1
        defaults.set(count, forKey: Self.countKey)
        return count == Self.askAfterSentTickets
    }
}
