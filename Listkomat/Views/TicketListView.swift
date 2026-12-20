import SwiftUI
import MessageUI
import StoreKit

/// The list of tickets for the current city, headed by the city's landmark icon
/// (teal, no tile). Tapping a ticket opens a pre-filled SMS to that city's number.
struct TicketListView: View {
    let city: City
    let updatedAt: String
    let isOffline: Bool
    let liveActivity: LiveActivityController
    /// The band colour: fills (the "Živá mapa" capsule) and the Live Activity.
    let accent: Color
    /// Prices, links, the city icon and button labels on the page.
    let textAccent: Color
    /// Told when the SMS composer opens and closes, so ContentView holds this
    /// city on screen meanwhile (a city change would dismiss the composer).
    var onPurchaseSheet: (Bool) -> Void = { _ in }

    /// Both of the screen's alerts go through one `.alert` modifier: SwiftUI
    /// drops the second of two attached to the same view.
    private enum PurchaseAlert: Identifiable {
        case deviceCannotSendSMS
        case sendFailed

        var id: Self { self }

        var title: LocalizedStringKey {
            switch self {
            case .deviceCannotSendSMS: return "SMS nelze odeslat"
            case .sendFailed: return "SMS se nepodařilo odeslat"
            }
        }

        var message: LocalizedStringKey {
            switch self {
            case .deviceCannotSendSMS:
                return "Toto zařízení neumí posílat SMS (např. Mac nebo iPad bez SIM)."
            case .sendFailed:
                // `.failed` means the message never went out (no signal, tunnel,
                // airplane mode) — NOT the roaming case, which reports `.sent`
                // and then quietly never delivers a ticket. Don't misattribute it
                // to the SIM; the "Více informací" button carries that story.
                return "Zpráva neodešla — nic se nestrhlo. Zkuste to prosím znovu, až budete mít signál."
            }
        }
    }

    /// When this city's list appeared; ContentView gives each city its own
    /// identity, so a city change resets it and starts the tap guard.
    @State private var shownAt = Date()
    @State private var pending: Ticket?
    @State private var activeAlert: PurchaseAlert?
    /// Dismissal clears `activeAlert`, but the title argument re-evaluates during
    /// the outgoing animation — keep the last kind so it can't blank mid-fade.
    @State private var lastAlert: PurchaseAlert = .deviceCannotSendSMS
    /// Raised by the compose result, acted on once the compose sheet has gone.
    @State private var sendFailedAwaitingDismiss = false
    /// The third sent ticket asks for an App Store rating (RatingPrompt), once
    /// the compose sheet has gone: StoreKit can't present over a dismissing sheet.
    @State private var ratingAwaitingDismiss = false
    @Environment(\.requestReview) private var requestReview
    @State private var showingSimInfo = false
    /// nil until StoreKit answers; ForeignSimNotice treats that as "unknown", not "foreign".
    @State private var storefrontCountry: String?

    /// The one-time note is dismissed for good once tapped away (issue #15).
    @AppStorage("foreignSimNoticeDismissed") private var foreignSimNoticeDismissed = false

    private var showsForeignSimNotice: Bool {
        ForeignSimNotice.shouldShow(
            uiLanguage: Bundle.main.preferredLocalizations.first,
            storefrontCountry: storefrontCountry,
            dismissed: foreignSimNoticeDismissed
        )
    }

    @Environment(\.locale) private var locale

    private var formattedDate: String { Self.priceListDate(updatedAt, locale: locale) }

    /// The catalog's `updatedAt` ("2026-08-30") as a numeric date in `locale`:
    /// "30. 8. 2026" in Czech, "8/30/2026" in US English. Anything that isn't a
    /// plain `yyyy-MM-dd` is shown verbatim. Parsed and formatted in UTC, so the
    /// day never shifts with the device's time zone.
    static func priceListDate(_ updatedAt: String, locale: Locale) -> String {
        let utc = TimeZone(identifier: "UTC")!
        let parser = DateFormatter()
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.timeZone = utc
        parser.dateFormat = "yyyy-MM-dd"
        guard let date = parser.date(from: updatedAt) else { return updatedAt }
        var style = Date.FormatStyle(date: .numeric, time: .omitted, locale: locale)
        style.timeZone = utc
        return date.formatted(style)
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            List {
                Section {
                    ForEach(city.tickets) { ticket in
                        Button { tap(ticket) } label: { row(ticket) }
                            .buttonStyle(.plain)
                    }
                } header: {
                    listHeader
                } footer: {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Po klepnutí se otevře předvyplněná SMS na číslo \(city.smsNumber). Lístek koupíte jejím odesláním.")
                        // Permanent entry point to the full explanation — the
                        // one-time note above can be dismissed, this can't.
                        // Concatenated rather than an HStack so the sentence and
                        // the link stay one wrapping run at accessibility sizes.
                        Button { showingSimInfo = true } label: {
                            Text("Funguje s českou SIM kartou.")
                                + Text(verbatim: " ")
                                // Only the link is tinted — the sentence keeps the
                                // footer's secondary treatment.
                                + Text("Více").underline().foregroundColor(textAccent)
                        }
                        .buttonStyle(.plain)
                        if isOffline {
                            Label("Offline – zobrazen uložený ceník (k \(formattedDate))", systemImage: "wifi.slash")
                                .foregroundStyle(.orange)
                        } else {
                            Text("Ceník platný k \(formattedDate)")
                        }
                        if city.showsNoLiveMapNote {
                            Text("Pro toto město zatím živou mapu nemáme.")
                        }
                    }
                }
            }
            // The List owns every gap below the city header (see `listHeader`):
            // no minimum header height, so an empty header adds nothing.
            .environment(\.defaultMinListHeaderHeight, 0)
        }
        .background(Color(.systemGroupedBackground))
        // Eager connect (#12): Brno's stream accumulates vehicles only as each
        // one reports, so start it while the user is still on the ticket list
        // and the map opens already populated. The task is cancelled when the
        // screen leaves, releasing the socket after the grace period. On the
        // screen, not the button: a List header can be torn down when it
        // scrolls away, which would cancel it.
        .task(id: city.key) {
            if city.showsLiveMap { await LiveSources.keepWarm(cityKey: city.key) }
        }
        // Storefront is the second half of the "probably foreign" heuristic. It
        // needs no IAP setup or permission, and it only ever adds a note.
        .task {
            let resolved = await Storefront.current?.countryCode
            // Animate the insertion. The notice appears above the ticket rows, and
            // a silent shove while someone is reaching for a row could land the tap
            // on a different ticket — which is a real premium-SMS charge.
            withAnimation(.easeInOut(duration: 0.25)) { storefrontCountry = resolved }
        }
        .sheet(item: $pending, onDismiss: composerDismissed) { ticket in
            MessageComposeView(recipient: city.smsNumber, body: ticket.code) { result in
                pending = nil
                if case .sent = result {
                    liveActivity.start(city: city, ticket: ticket, accent: accent)
                    if RatingPrompt().recordSentTicket() { ratingAwaitingDismiss = true }
                }
                // A failed send is the one doomed purchase we *can* see — a
                // silent failure here is what earns 1★ reviews (issue #15).
                // Only flag it: raising the alert here would ask UIKit to present
                // it while the compose sheet is still dismissing, which silently
                // drops the alert. onDismiss fires when the way is clear.
                if case .failed = result {
                    sendFailedAwaitingDismiss = true
                }
                #if targetEnvironment(simulator)
                // The simulator can't actually send SMS, so start the Live
                // Activity regardless — lets us demo the time-left countdown.
                liveActivity.start(city: city, ticket: ticket, accent: accent)
                #endif
            }
        }
        // Released in the sheet's onDismiss, once the composer is really gone.
        .onChange(of: pending?.id) { if $0 != nil { onPurchaseSheet(true) } }
        .alert(lastAlert.title, isPresented: alertIsPresented, presenting: activeAlert) { kind in
            if kind == .sendFailed {
                Button("Více informací") { showSimInfoAfterAlert() }
            }
            Button("OK", role: .cancel) {}
        } message: { kind in
            Text(kind.message)
        }
        .sheet(isPresented: $showingSimInfo) {
            SimRequirementView(accent: textAccent)
        }
    }

    private var alertIsPresented: Binding<Bool> {
        Binding(get: { activeAlert != nil }, set: { if !$0 { activeAlert = nil } })
    }

    private func present(_ alert: PurchaseAlert) {
        lastAlert = alert
        activeAlert = alert
    }

    /// Once the compose sheet is actually gone: the send-failure alert, or the
    /// rating request (one result is `.failed`, the other `.sent`, never both).
    private func composerDismissed() {
        onPurchaseSheet(false)
        if ratingAwaitingDismiss {
            ratingAwaitingDismiss = false
            // Hop a turn of the main loop, as for the SIM sheet, so UIKit is idle.
            Task { @MainActor in requestReview() }
        }
        guard sendFailedAwaitingDismiss else { return }
        sendFailedAwaitingDismiss = false
        present(.sendFailed)
    }

    /// Opening the sheet straight from an alert button races the alert's own
    /// dismissal; hop a turn of the main loop so UIKit is idle first.
    private func showSimInfoAfterAlert() {
        Task { @MainActor in showingSimInfo = true }
    }

    /// The Live-map button and the foreign-SIM notice, as the ticket section's
    /// header, so the List lays out all three gaps (button ↔ notice ↔ first
    /// row) at `Self.gap` — outside it, the List's own top inset made the gap
    /// under the notice about three times the one above it (listkomat-ios#34).
    @ViewBuilder
    private var listHeader: some View {
        if city.showsLiveMap || showsForeignSimNotice {
            VStack(spacing: Self.gap) {
                if city.showsLiveMap { liveMapButton }
                if showsForeignSimNotice { foreignSimNotice }
            }
            .frame(maxWidth: .infinity)
            .padding(.bottom, Self.gap)
            .listRowInsets(EdgeInsets())   // no header padding of the List's own
            .textCase(nil)
        }
    }

    /// Button ↔ notice ↔ first ticket row.
    private static let gap: CGFloat = 12

    private var liveMapButton: some View {
        NavigationLink {
            LiveMapView(city: city)
        } label: {
            Label("Živá mapa", systemImage: "map")
                .font(.brandBold(15, relativeTo: .subheadline))
                .foregroundStyle(textAccent)
        }
        .buttonStyle(.bordered)
        .tint(accent)   // the capsule is a fill: band tint; the label reads in textAccent
    }

    /// One-time, dismissible note for users the heuristic flags as probably
    /// foreign. Never blocks: the buttons below stay fully usable.
    private var foreignSimNotice: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "exclamationmark.bubble")
                .foregroundStyle(AppTheme.noticeGlyph)
            VStack(alignment: .leading, spacing: 4) {
                Text("Nákup vyžaduje SIM kartu českého operátora")
                    .font(.brandBold(14, relativeTo: .footnote))
                    // Explicit label colours: a section header's foreground
                    // is secondary, and `.primary` / `.secondary` would resolve
                    // relative to it (greyed title, faint body).
                    .foregroundStyle(Color(.label))
                Text("Lístky se kupují prémiovou SMS. Ze zahraniční SIM v roamingu nedorazí.")
                    .font(.footnote)
                    .foregroundStyle(Color(.secondaryLabel))
                Button("Více informací") { showingSimInfo = true }
                    .font(.footnote.weight(.semibold))
                    .tint(textAccent)
            }
            Spacer(minLength: 0)
            Button {
                foreignSimNoticeDismissed = true
            } label: {
                Image(systemName: "xmark")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Color(.secondaryLabel))
                    // The glyph alone is ~13pt; pad it out to a tappable target.
                    .padding(10)
                    .contentShape(Rectangle())
            }
            .padding(-10)   // keep the visual inset, grow only the hit region
            .accessibilityLabel("Zavřít upozornění")
        }
        .padding(.vertical, 10)
        // A section header is laid out inside the list's side margins, so the
        // content lines up with the ticket cards and only the tint runs out to
        // the screen edges: the strip stays edge to edge, as it always was.
        // Anything beyond the screen is clipped by the list.
        .background {
            Color.orange.opacity(AppTheme.noticeTintAlpha)
                .padding(.horizontal, -Self.stripBleed)
        }
    }

    /// Comfortably more than an inset-grouped list's side margin on any
    /// iPhone (16–20 pt; the app is portrait-only).
    private static let stripBleed: CGFloat = 100

    private var header: some View {
        VStack(spacing: 6) {
            Image("city_\(city.key)")
                .renderingMode(.template)
                .resizable()
                .scaledToFit()
                .frame(height: 92)
                .foregroundStyle(textAccent)
            Text(city.localizedName)
                .font(.brandBold(22, relativeTo: .title2))
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 24)
        .padding(.bottom, 14)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(city.localizedName)
    }

    private func tap(_ ticket: Ticket) {
        // Aimed at the list that was here a moment ago (the city just changed).
        guard Date().timeIntervalSince(shownAt) >= CitySelection.tapGuard else { return }
        #if targetEnvironment(simulator)
        // Recent simulators can't compose SMS at all, so the compose result
        // below never arrives there: treat the tap as a sent purchase so the
        // countdown, expiry and Live Activity can be exercised.
        if !MessageComposeView.canSendText {
            liveActivity.start(city: city, ticket: ticket, accent: accent)
            return
        }
        #endif
        if MessageComposeView.canSendText {
            pending = ticket
        } else {
            present(.deviceCannotSendSMS)
        }
    }

    @ViewBuilder
    private func row(_ ticket: Ticket) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline) {
                Text("Lístek na \(ticket.localizedDuration)")
                    .font(.brandBold(18, relativeTo: .headline))
                Spacer()
                Text("\(ticket.priceKc) Kč")
                    .font(.brandBold(18, relativeTo: .headline))
                    .foregroundStyle(textAccent)
            }
            if let note = ticket.localizedNote {
                Text(note)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
    }
}
