import Foundation

/// Hands-free listening on this Mac: no talk key. The microphone stays open
/// (as in Live) and the brain cuts it into utterances, each handled like a
/// push to talk with the speech model on this Mac; nothing goes to a cloud.
/// Off by default. Only a brain that says `handsfree` in session.created
/// understands it; with an older brain the switch is hidden.
public enum HandsFree {
    /// UserDefaults key of the user's choice.
    public static let defaultsKey = "handsFree"

    /// The switch shows when the connected brain supports it, or while it is
    /// on (so it can always be turned off).
    public static func shown(brainSupports: Bool?, on: Bool) -> Bool {
        brainSupports == true || on
    }

    /// The microphone is open for hands-free: wanted, a brain that supports
    /// it, and Live (which has its own open microphone) off.
    public static func micOpen(wanted: Bool, brainSupports: Bool?, live: Bool) -> Bool {
        wanted && brainSupports == true && !live
    }

    /// Caption under the switch.
    public static func detail(on: Bool, active: Bool) -> String {
        if !on { return "Talk without the talk keys, on this Mac" }
        return active ? "Listening on this Mac" : "Waiting for the brain"
    }
}

/// Echo guard for the open microphone: while Freefall's own voice plays, and
/// for `tail` seconds after, no audio goes to the brain, so its voice never
/// becomes a request. Reports when speaking starts or stops, so the client
/// can tell the brain at once (client.state `speaking`).
public struct EchoGate: Sendable, Equatable {
    public static let tail: TimeInterval = 0.4
    public private(set) var speaking = false
    private var lastSpoke: TimeInterval?

    public init() {}

    /// Whether a chunk heard at `now` may be sent, and whether `speaking` changed.
    public mutating func admit(speaking isSpeaking: Bool, now: TimeInterval) -> (send: Bool, changed: Bool) {
        let changed = isSpeaking != speaking
        speaking = isSpeaking
        if isSpeaking {
            lastSpoke = now
            return (false, changed)
        }
        if changed { lastSpoke = now }
        if let t = lastSpoke, now - t < Self.tail { return (false, changed) }
        return (true, changed)
    }
}

/// Start Live at launch (Settings > Voice): the user's choice, off by
/// default. Once per app launch, on the first connection to a brain, Live
/// turns on as if the user had switched it on, with the same consent and
/// microphone checks. Never during onboarding or its first run, never when
/// the voice stays on this Mac (Live streams it to its model).
public enum LiveAtLaunch {
    /// UserDefaults key of the user's choice.
    public static let defaultsKey = "liveAtLaunch"

    public static func shouldStart(wanted: Bool, onboarded: Bool, firstRun: Bool,
                                   alreadyLive: Bool, voiceLocal: Bool) -> Bool {
        wanted && onboarded && !firstRun && !alreadyLive && !voiceLocal
    }
}
