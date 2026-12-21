import Darwin
import Foundation
import Testing
@testable import FreefallClient

/// Quit and terminal signals release held input from a queue, not from a C
/// signal handler (upstream #1338). No signal is raised here.
@MainActor
@Suite struct SignalReleaseTests {
    @Test func signalsAreDeliveredOnAQueueAndInstalledOnce() {
        let first = ClientSession(config: SessionConfig())
        first.installCrashRelease()
        let second = ClientSession(config: SessionConfig())
        second.installCrashRelease()
        #expect(ClientSession.signalSources.count == 3)
        for sig in [SIGINT, SIGTERM, SIGHUP] {
            var action = sigaction()
            sigaction(sig, nil, &action)
            // Ignored by the C runtime: GCD's source receives it instead.
            let handler = unsafeBitCast(action.__sigaction_u.__sa_handler, to: Int.self)
            #expect(handler == unsafeBitCast(SIG_IGN, to: Int.self))
        }
        #expect(ClientSession.current === second)
    }

    @Test func releaseWaitsForTheCommandInFlight() {
        let session = ClientSession(config: SessionConfig())
        final class Flag: @unchecked Sendable { var done = false }
        let flag = Flag()
        session.work.async {
            usleep(200_000)
            flag.done = true
        }
        session.releaseForExit()
        #expect(flag.done)
    }
}
