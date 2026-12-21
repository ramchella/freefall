import Foundation
import Testing

@testable import FreefallClient

/// Loopback brain sockets bypass system proxies (like `BrainProcess.probe`),
/// remote sockets keep them, and closing a connection invalidates its
/// URLSession, which otherwise keeps the connection alive (upstream #1926).
@Suite struct BrainConnectionTests {
    @Test(arguments: [
        "ws://127.0.0.1:8765/v1/session",
        "ws://localhost:8765/v1/session",
        "ws://localhost.:8765/v1/session",
        "ws://[::1]:8765/v1/session",
    ])
    func loopbackSocketsBypassSystemProxy(_ raw: String) throws {
        let config = BrainConnection.sessionConfiguration(for: try #require(URL(string: raw)))
        #expect(try #require(config.connectionProxyDictionary).isEmpty)
    }

    @Test func remoteSocketsKeepSystemProxy() throws {
        let url = try #require(URL(string: "wss://brain.example.com/v1/session"))
        #expect(BrainConnection.sessionConfiguration(for: url).connectionProxyDictionary == nil)
    }

    @Test func closeWithoutConnectMakesNoSession() throws {
        let conn = BrainConnection(url: try #require(URL(string: "ws://127.0.0.1:1/v1/session")))
        conn.close()
        #expect(conn.session == nil && conn.task == nil && !conn.isOpen)
    }

    @Test func closeReleasesTheConnection() async throws {
        weak var weakConn: BrainConnection?
        do {
            let conn = BrainConnection(url: try #require(URL(string: "ws://127.0.0.1:1/v1/session")))
            weakConn = conn
            conn.connect()
            #expect(conn.session != nil)
            conn.close()
            #expect(conn.session == nil && conn.task == nil && !conn.isOpen)
        }
        // URLSession lets go of its delegate once the invalidation finishes.
        for _ in 0..<200 where weakConn != nil {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(weakConn == nil)
    }
}
