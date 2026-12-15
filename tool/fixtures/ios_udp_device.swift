// Standalone physical-device fixture. Never requests a VPN profile or an app group.
private let entryTime = ProcessInfo.processInfo.systemUptime
private let receipt = DeviceReceipt()
private final class DeviceReceipt: @unchecked Sendable {
    private let lock = NSLock()
    private var lines = [String]()
    func add(_ message: String) {
        lock.lock()
        lines.append(message)
        lock.unlock()
    }
    func save(_ trial: String) throws {
        lock.lock()
        let bytes = Data((lines.joined(separator: "\n") + "\n").utf8)
        lock.unlock()
        let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        try bytes.write(to: url.appendingPathComponent(trial + ".log"), options: .atomic)
    }
}
private func footprint() throws -> UInt64 {
    var vm = task_vm_info_data_t()
    let capacity = MemoryLayout.size(ofValue: vm) / MemoryLayout<integer_t>.size
    var count = mach_msg_type_number_t(capacity)
    let status = withUnsafeMutablePointer(to: &vm) { ptr in
        ptr.withMemoryRebound(to: integer_t.self, capacity: capacity) {
            task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
        }
    }
    guard status == KERN_SUCCESS, vm.phys_footprint > 0 else { throw ProbeError("task_info") }
    return vm.phys_footprint
}

private func record(_ line: String) {
    receipt.add(line)
    if line.hasPrefix("FV_UDP_VIDEO_WINDOW=") {
        DispatchQueue.main.async { NotificationCenter.default.post(name: .probeProgress, object: nil) }
    }
}
private func mark(_ phase: String) {
    let ms = (ProcessInfo.processInfo.systemUptime - entryTime) * 1000
    record("DEVICE_EVENT=\(phase),\(ms),\(ProcessInfo.processInfo.thermalState.rawValue)")
}
private extension Notification.Name {
    static let probeProgress = Notification.Name("OwnedUDPProgress")
}
@objc(FVUDPApp) final class FVUDPApp: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: nil, sessionRole: session.role)
        config.delegateClass = FVUDPScene.self
        return config
    }
}
@objc(FVUDPScene) final class FVUDPScene: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private var started = false, measuring = false, windows = 0
    private let title = UILabel()
    private let progress = UIProgressView(progressViewStyle: .default)
    private let status = UILabel()
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options connectionOptions: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let controller = UIViewController()
        controller.view.backgroundColor = .systemBackground
        title.font = .preferredFont(forTextStyle: .title1)
        title.text = "Проверка UDP"
        status.font = .preferredFont(forTextStyle: .body)
        status.numberOfLines = 0
        status.text = "Ожидание запуска с компьютера"
        let box = UIStackView(arrangedSubviews: [title, progress, status])
        box.translatesAutoresizingMaskIntoConstraints = false
        box.axis = .vertical
        box.spacing = 22
        controller.view.addSubview(box)
        NSLayoutConstraint.activate([
            box.leftAnchor.constraint(equalTo: controller.view.safeAreaLayoutGuide.leftAnchor, constant: 28),
            box.rightAnchor.constraint(equalTo: controller.view.safeAreaLayoutGuide.rightAnchor, constant: -28),
            box.centerYAnchor.constraint(equalTo: controller.view.safeAreaLayoutGuide.centerYAnchor)
        ])
        window = UIWindow(windowScene: scene)
        window?.rootViewController = controller
        window?.makeKeyAndVisible()
        NotificationCenter.default.addObserver(self, selector: #selector(advance), name: .probeProgress, object: nil)
    }
    @objc private func advance() {
        windows += 1
        progress.progress = min(0.99, Float(windows)/12)
    }
    func sceneDidBecomeActive(_ scene: UIScene) {
        guard !started, let arg = CommandLine.arguments.first(where: { $0.hasPrefix("--fv-udp=") }) else { return }
        let trial = String(arg.dropFirst("--fv-udp=".count))
        guard trial.range(of: "^trial[0-9]{1,3}$", options: .regularExpression) != nil else { return }
        started = true
        measuring = true
        status.text = "Идёт передача на устройстве. Оставьте приложение открытым на одну минуту."
        UIApplication.shared.isIdleTimerDisabled = true
        mark("active")
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                mark("begin")
                try runIOSVideo()
                record("IOS_UDP_FINISHED")
            } catch {
                record("IOS_UDP_FAILED \(error)")
            }
            DispatchQueue.main.async {
                mark("done")
                self.measuring = false
                UIApplication.shared.isIdleTimerDisabled = false
                do {
                    try receipt.save(trial)
                    self.status.text = "Замер завершён. Результат сохранён."
                    self.progress.progress = 1
                } catch {
                    self.status.text = "Не удалось записать результат."
                }
            }
        }
    }
    func sceneWillResignActive(_ scene: UIScene) { if measuring { mark("inactive") } }
    func sceneDidEnterBackground(_ scene: UIScene) { if measuring { mark("background") } }
}
mark("entry")
UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(FVUDPApp.self))
