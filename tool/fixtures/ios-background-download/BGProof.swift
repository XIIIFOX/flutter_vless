import UIKit
import Foundation
import CryptoKit

@main
final class BGProof: UIResponder, UIApplicationDelegate, URLSessionDownloadDelegate {
    var window: UIWindow?
    private var session: URLSession!
    private let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    private var signals = [String]()
    func record(_ name: String, _ json: [String: Any]) {
        try? JSONSerialization.data(withJSONObject: json, options: [.sortedKeys])
            .write(to: folder.appendingPathComponent(name + ".json"), options: .atomic)
    }
    func mark(_ event: String) {
        signals.append(event)
        record("lifecycle", ["events": signals])
    }
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        window = UIWindow(frame: UIScreen.main.bounds)
        window?.rootViewController = UIViewController()
        window?.makeKeyAndVisible()
        let cfg = URLSessionConfiguration.background(withIdentifier: "io.fluttervless.qualification.bgtransport.one")
        cfg.isDiscretionary = false
        cfg.sessionSendsLaunchEvents = true
        session = URLSession(configuration: cfg, delegate: self, delegateQueue: .main)
        let url = URL(string: Bundle.main.object(forInfoDictionaryKey: "FVProofOrigin") as! String)!
        let task = session.downloadTask(with: url)
        task.countOfBytesClientExpectsToReceive = 128 * 262144
        task.resume()
        mark("launch")
        return true
    }
    func applicationDidBecomeActive(_ application: UIApplication) { mark("active") }
    func applicationDidEnterBackground(_ application: UIApplication) { mark("background") }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {
        do {
            let f = try FileHandle(forReadingFrom: location)
            defer { try? f.close() }
            var digest = SHA256()
            var n = 0
            while let data = try f.read(upToCount: 64 * 1024), !data.isEmpty {
                digest.update(data: data)
                n += data.count
            }
            let actual = digest.finalize().map { String(format: "%02x", $0) }.joined()
            record("receipt", ["bytes": n, "sha256": actual, "http":(downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0])
        } catch { record("error", ["description": error.localizedDescription]) }
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error { record("error", ["description": error.localizedDescription]) }
    }
}
