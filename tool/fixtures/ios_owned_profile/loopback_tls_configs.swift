import Foundation

@main
struct GenerateTLSConfigCases {
    static func main() throws {
        let destination = URL(fileURLWithPath: CommandLine.arguments[1])
        let file = destination.appendingPathComponent("temporary-tls-input.json")
        let material = try JSONDecoder().decode(OwnedPerformanceLoopback.Credentials.self, from: Data(contentsOf: file))
        for transport in OwnedPerformanceLoopback.Transport.allCases {
            let id = UUID()
            let alternate = transport.balancing ? UUID() : nil
            let credentials = transport.tls ? material : nil
            let session = OwnedPerformanceLoopback.Session(id: id, transport: transport, pin: credentials?.pin, secondID: alternate)!
            let control = OwnedPerformanceLoopback.Session(override: session.override[OwnedPerformanceLoopback.optionsKey]!)
            guard control?.id == id, control?.secondID == alternate, control?.pin == credentials?.pin else { fatalError("Valid options rejected") }
            var forbidden = session.override[OwnedPerformanceLoopback.optionsKey] as! [String: String]
            forbidden["host"] = "10.0.0.1"
            guard OwnedPerformanceLoopback.Session(override: forbidden as NSDictionary) == nil else { fatalError("Arbitrary host admitted") }
            forbidden.removeValue(forKey: "host")
            forbidden["profile"] = "foreign-profile"
            guard OwnedPerformanceLoopback.Session(override: forbidden as NSDictionary) == nil else { fatalError("Foreign profile admitted") }
            let prefix = destination.appendingPathComponent(transport.rawValue)
            try session.configuration(peer: false).write(to: prefix.appendingPathExtension("client.json"))
            try session.configuration(peer: true, credentials: credentials).write(to: prefix.appendingPathExtension("peer.json"))
            if transport.tls {
                let wrong = OwnedPerformanceLoopback.Session(id: id, transport: transport, pin: String(repeating: "0", count: 64), secondID: alternate)!
                try wrong.configuration(peer: false).write(to: prefix.appendingPathExtension("negative.json"))
            }
        }
    }
}
