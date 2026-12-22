// T3UsageTray para macOS: icono en la barra de menús con el uso de las cuentas de T3 Code.
// Lee los datos del servidor local de T3 Code (ver T3Client.swift). Solo funciona con T3 Code abierto.
// Compilar: ./build.sh (usa el swiftc de las Command Line Tools de Xcode).
// Con --print escribe el uso en la terminal y termina.

import AppKit
import UserNotifications

func color(forPercent percent: Double?) -> NSColor {
    guard let percent = percent else { return NSColor(srgbRed: 0.47, green: 0.47, blue: 0.47, alpha: 1) }
    if percent >= 90 { return NSColor(srgbRed: 229 / 255, green: 72 / 255, blue: 77 / 255, alpha: 1) }
    if percent >= 70 { return NSColor(srgbRed: 245 / 255, green: 166 / 255, blue: 35 / 255, alpha: 1) }
    return NSColor(srgbRed: 48 / 255, green: 164 / 255, blue: 108 / 255, alpha: 1)
}

/// Cuadrado de color con el porcentaje; gris con un guion si no hay datos.
func makeIcon(_ percent: Double?) -> NSImage {
    let size: CGFloat = 18
    return NSImage(size: NSSize(width: size, height: size), flipped: false) { rect in
        color(forPercent: percent).setFill()
        NSBezierPath(roundedRect: rect, xRadius: size * 0.22, yRadius: size * 0.22).fill()
        let text = percent.map { $0 >= 100 ? "!" : String(min(99, Int($0.rounded()))) } ?? "–"
        let label = NSAttributedString(string: text, attributes: [
            .font: NSFont.systemFont(ofSize: text.count >= 2 ? 11 : 13, weight: .bold),
            .foregroundColor: NSColor.white,
        ])
        let bounds = label.size()
        label.draw(at: NSPoint(x: (size - bounds.width) / 2, y: (size - bounds.height) / 2))
        return true
    }
}

// MARK: - Panel

/// Contenido del panel: una barra por cada límite. Los colores siguen el modo claro u oscuro del sistema.
final class PanelView: NSView {
    private static let width: CGFloat = 340
    private static let margin: CGFloat = 16

    var snapshot: Snapshot? {
        didSet {
            setFrameSize(NSSize(width: Self.width, height: layOut(draw: false)))
            setAccessibilityLabel(snapshot.map { $0.message ?? $0.summary } ?? "Cargando…")
            needsDisplay = true
        }
    }

    override var isFlipped: Bool { true }
    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .staticText }

    override func draw(_ dirtyRect: NSRect) { _ = layOut(draw: true) }

    /// Recorre el contenido de arriba abajo, lo dibuja si se pide y devuelve la altura total.
    private func layOut(draw: Bool) -> CGFloat {
        let x = Self.margin
        let width = Self.width - 2 * Self.margin
        var y: CGFloat = 14

        func text(_ string: String, _ size: CGFloat, _ weight: NSFont.Weight = .regular,
                  _ color: NSColor = .labelColor, at top: CGFloat, height: CGFloat = 20, alignRight: Bool = false) {
            guard draw else { return }
            let style = NSMutableParagraphStyle()
            style.alignment = alignRight ? .right : .left
            style.lineBreakMode = height > 20 ? .byWordWrapping : .byTruncatingTail
            // Deja sitio al porcentaje, que va a la derecha en la misma línea.
            let rect = NSRect(x: alignRight ? x + width - 50 : x, y: top, width: alignRight ? 50 : width - 54, height: height)
            NSAttributedString(string: string, attributes: [
                .font: NSFont.systemFont(ofSize: size, weight: weight),
                .foregroundColor: color, .paragraphStyle: style,
            ]).draw(with: height > 20 ? NSRect(x: x, y: top, width: width, height: height) : rect,
                    options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine])
        }

        func bar(_ percent: Double, at top: CGFloat) {
            guard draw else { return }
            let height: CGFloat = 6
            NSColor.quaternaryLabelColor.setFill()
            NSBezierPath(roundedRect: NSRect(x: x, y: top, width: width, height: height), xRadius: 3, yRadius: 3).fill()
            let filled = width * CGFloat(min(max(percent, 0), 100) / 100)
            guard filled >= height else { return }
            color(forPercent: percent).setFill()
            NSBezierPath(roundedRect: NSRect(x: x, y: top, width: filled, height: height), xRadius: 3, yRadius: 3).fill()
        }

        text("Uso de las cuentas de T3 Code", 14, .semibold, at: y)
        y += 30
        guard let snapshot = snapshot, snapshot.message == nil else {
            text(self.snapshot?.message ?? "Cargando…", 12, .regular, .secondaryLabelColor, at: y, height: 48)
            return y + 48 + 8
        }
        for account in snapshot.accounts {
            text(account.name, 13, .semibold, at: y)
            y += 24
            if account.needsAccess {
                text("Activa la lectura de uso en los ajustes de T3 Code.", 11, .regular, .secondaryLabelColor,
                     at: y, height: 30)
                y += 30
            }
            for window in account.windows {
                text(Texts.windowLabel(window), 12, at: y)
                text(Texts.percent(window.used), 12, at: y, alignRight: true)
                bar(window.used, at: y + 20)
                text(Texts.resets(window.resetDate), 11, .regular, .secondaryLabelColor, at: y + 29)
                y += 48
            }
            y += 8
        }
        text("Actualizado a las " + Texts.format(snapshot.takenAt, "HH:mm"), 11, .regular, .secondaryLabelColor, at: y)
        return y + 26
    }
}

// MARK: - Aplicación

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let pollSeconds: TimeInterval = 60
    private let thresholds: [Double] = [80, 95]

    private let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let popover = NSPopover()
    private let panel = PanelView()
    private let menu = NSMenu()
    private let autostartItem = NSMenuItem(title: "Iniciar con la sesión", action: #selector(AppDelegate.toggleAutostart), keyEquivalent: "")
    private let notifications = NotificationPresenter()
    private var popoverClosedAt = Date.distantPast
    private var fetching = false
    private var notified: [String: Double] = [:]  // cuenta y ventana -> mayor umbral ya avisado

    func applicationDidFinishLaunching(_ notification: Notification) {
        menu.addItem(NSMenuItem(title: "Actualizar ahora", action: #selector(refresh), keyEquivalent: ""))
        menu.addItem(autostartItem)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Salir", action: #selector(quit), keyEquivalent: ""))
        for item in menu.items { item.target = self }

        panel.snapshot = nil
        let controller = NSViewController()
        controller.view = panel
        popover.contentViewController = controller
        popover.contentSize = panel.frame.size
        popover.behavior = .transient
        popover.animates = false
        popover.delegate = self

        statusItem.button?.image = makeIcon(nil)
        statusItem.button?.toolTip = "Uso de T3 Code: cargando…"
        statusItem.button?.target = self
        statusItem.button?.action = #selector(statusItemClicked)
        statusItem.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])

        notifications.requestPermission()
        Timer.scheduledTimer(timeInterval: pollSeconds, target: self, selector: #selector(refresh),
                             userInfo: nil, repeats: true)
        refresh()
    }

    // Clic izquierdo: panel. Clic derecho (o Control + clic): menú.
    @objc private func statusItemClicked() {
        let event = NSApp.currentEvent
        if event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true {
            autostartItem.state = FileManager.default.fileExists(atPath: launchAgent.path) ? .on : .off
            statusItem.menu = menu  // con el menú asignado, el botón lo abre él mismo
            statusItem.button?.performClick(nil)
            statusItem.menu = nil
            return
        }
        if popover.isShown {
            popover.performClose(nil)
            return
        }
        // El clic en el icono puede cerrar el panel justo antes: no lo reabras.
        guard Date().timeIntervalSince(popoverClosedAt) > 0.3, let button = statusItem.button else { return }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        panel.window?.makeKey()
        refresh()
    }

    func popoverDidClose(_ notification: Notification) { popoverClosedAt = Date() }

    @objc private func refresh() {
        if fetching { return }
        fetching = true
        DispatchQueue.global().async {
            let snapshot = T3Client.fetch()
            DispatchQueue.main.async { self.apply(snapshot) }
        }
    }

    private func apply(_ snapshot: Snapshot) {
        fetching = false
        statusItem.button?.image = makeIcon(snapshot.maxPercent)
        statusItem.button?.toolTip = snapshot.message ?? snapshot.summary
        panel.snapshot = snapshot
        popover.contentSize = panel.frame.size
        checkThresholds(snapshot)
    }

    private func checkThresholds(_ snapshot: Snapshot) {
        for account in snapshot.accounts {
            for window in account.windows {
                let key = account.id + "|" + (window.id ?? "")
                let reached = thresholds.last { window.used >= $0 } ?? 0
                if reached > notified[key] ?? 0 {
                    let detail = [Texts.windowLabel(window), Texts.resets(window.resetDate)].filter { !$0.isEmpty }
                    notifications.show("\(account.name): \(Texts.percent(window.used)) usado",
                                       detail.joined(separator: ", ") + ".")
                }
                notified[key] = reached  // al reiniciarse la ventana vuelve a 0
            }
        }
    }

    // Arranque con la sesión: un LaunchAgent del usuario que abre la app.
    private let launchAgent = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/LaunchAgents/io.github.igarbayo.T3UsageTray.plist")

    @objc private func toggleAutostart() {
        do {
            if FileManager.default.fileExists(atPath: launchAgent.path) {
                try FileManager.default.removeItem(at: launchAgent)
                return
            }
            let agent: [String: Any] = [
                "Label": "io.github.igarbayo.T3UsageTray",
                "ProgramArguments": ["/usr/bin/open", Bundle.main.bundlePath],
                "RunAtLoad": true,
            ]
            try FileManager.default.createDirectory(at: launchAgent.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            try PropertyListSerialization.data(fromPropertyList: agent, format: .xml, options: 0).write(to: launchAgent)
        } catch {
            NSApp.activate(ignoringOtherApps: true)
            NSAlert(error: error).runModal()
        }
    }

    @objc private func quit() { NSApp.terminate(nil) }
}

final class NotificationPresenter: NSObject, UNUserNotificationCenterDelegate {
    func requestPermission() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    func show(_ title: String, _ body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    // Sin esto, macOS no enseña el aviso si el panel está abierto.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }
}

@main
@MainActor
enum Main {
    private static let delegate = AppDelegate()  // NSApplication no lo retiene

    static func main() {
        if CommandLine.arguments.contains("--print") {
            let snapshot = T3Client.fetch()
            print(snapshot.message ?? snapshot.summary)
            exit(snapshot.error == nil ? 0 : 1)
        }
        // Una sola instancia.
        if let id = Bundle.main.bundleIdentifier,
           NSRunningApplication.runningApplications(withBundleIdentifier: id).count > 1 {
            exit(0)
        }
        let app = NSApplication.shared
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}
