// Datos de uso de T3 Code: cliente del servidor local y textos. Sin interfaz (solo Foundation).

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// MARK: - Datos

struct UsageWindow: Decodable {
    let id: String?
    let kind: String?
    let label: String?
    let usedPercent: Double?
    let resetsAt: String?

    var used: Double { usedPercent ?? 0 }

    var resetDate: Date? {
        guard let resetsAt = resetsAt else { return nil }
        let parser = ISO8601DateFormatter()
        if let date = parser.date(from: resetsAt) { return date }
        parser.formatOptions.insert(.withFractionalSeconds)
        return parser.date(from: resetsAt)
    }
}

struct Account {
    let id: String
    let name: String
    let needsAccess: Bool
    let windows: [UsageWindow]
}

struct Snapshot {
    var accounts: [Account] = []
    var error: String?
    var t3Closed = false
    let takenAt = Date()

    /// Porcentaje más alto de todas las cuentas, o nil si no hay datos.
    var maxPercent: Double? {
        accounts.isEmpty ? nil : accounts.flatMap { $0.windows }.map { $0.used }.max() ?? 0
    }

    /// Texto que sustituye a las cuentas cuando no hay nada que mostrar.
    var message: String? {
        if t3Closed { return "T3 Code está cerrado. Ábrelo para ver el uso." }
        if let error = error { return "Error: " + error }
        if accounts.isEmpty { return "Ninguna cuenta tiene activada la lectura de uso." }
        return nil
    }

    /// Una línea por cuenta: «Claude: 0 % ses. · 17 % sem.»
    var summary: String {
        accounts.map { account in
            account.name + ": " + (account.needsAccess ? "sin permiso" : account.windows
                .map { "\(Texts.percent($0.used)) \(Texts.shortLabel($0))" }.joined(separator: " · "))
        }.joined(separator: "\n")
    }
}

// MARK: - Cliente de T3 Code

struct T3Error: LocalizedError {
    let errorDescription: String?
    init(_ text: String) { errorDescription = text }
}

enum T3Client {
    private struct Unauthorized: Error {}

    private static let home = FileManager.default.homeDirectoryForCurrentUser
    private static let t3Home = ProcessInfo.processInfo.environment["T3CODE_HOME"]
        .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0) } ?? home.appendingPathComponent(".t3")
    private static let tokenFile = home
        .appendingPathComponent("Library/Application Support/T3UsageTray/token.txt")

    /// Bloquea el hilo: no llamar desde el principal con la interfaz abierta.
    static func fetch() -> Snapshot {
        guard let origin = readOrigin() else { return Snapshot(t3Closed: true) }
        do {
            let config: Config
            do {
                config = try getConfig(origin, token: loadToken())
            } catch is Unauthorized {
                config = try getConfig(origin, token: loadToken(forceNew: true))
            }
            return Snapshot(accounts: accounts(from: config))
        } catch let error as URLError where error.code == .cannotConnectToHost {
            return Snapshot(t3Closed: true)
        } catch is Unauthorized {
            return Snapshot(error: "T3 Code ha rechazado el token de lectura")
        } catch {
            return Snapshot(error: error.localizedDescription)
        }
    }

    private struct Runtime: Decodable {
        let pid: Int32?
        let origin: String?
    }

    private static func readOrigin() -> URL? {
        let file = t3Home.appendingPathComponent("userdata/server-runtime.json")
        guard let data = try? Data(contentsOf: file),
              let runtime = try? JSONDecoder().decode(Runtime.self, from: data) else { return nil }
        // Si el proceso ya no existe, T3 Code está cerrado.
        if let pid = runtime.pid, kill(pid, 0) != 0, errno == ESRCH { return nil }
        return runtime.origin.flatMap { URL(string: $0) }
    }

    private static func loadToken(forceNew: Bool = false) throws -> String {
        if !forceNew, let saved = try? String(contentsOf: tokenFile, encoding: .utf8) {
            let token = saved.trimmingCharacters(in: .whitespacesAndNewlines)
            if !token.isEmpty { return token }
        }
        let cli = t3Home.appendingPathComponent("bin/t3")
        guard FileManager.default.fileExists(atPath: cli.path) else {
            throw T3Error("No encuentro t3 en \(cli.path)")
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = cli
        process.arguments = ["auth", "session", "issue", "--scope", "orchestration:read",
                             "--ttl", "365d", "--label", "Bandeja de uso", "--token-only"]
        process.currentDirectoryURL = home
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        DispatchQueue.global().asyncAfter(deadline: .now() + 60) {
            if process.isRunning { process.terminate() }
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let token = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        guard process.terminationStatus == 0, !token.isEmpty,
              token.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
            throw T3Error("No he podido crear el token de lectura de T3 Code")
        }
        let files = FileManager.default
        try files.createDirectory(at: tokenFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? files.removeItem(at: tokenFile)
        guard files.createFile(atPath: tokenFile.path, contents: Data(token.utf8),
                               attributes: [.posixPermissions: 0o600]) else {
            throw T3Error("No he podido guardar el token en \(tokenFile.path)")
        }
        return token
    }

    private struct Ticket: Decodable { let ticket: String }

    private struct Header: Decodable {
        let _tag: String
        let requestId: String?
    }

    private struct Response: Decodable {
        struct Exit: Decodable {
            let _tag: String
            let value: Config?
        }
        let exit: Exit
    }

    private struct Config: Decodable {
        struct Provider: Decodable {
            struct Limits: Decodable {
                let needsUsageAccess: Bool?
                let windows: [UsageWindow]?
            }
            let instanceId: String
            let displayName: String?
            let enabled: Bool?
            let usageLimits: Limits?
        }
        let providers: [Provider]
    }

    private static func getConfig(_ origin: URL, token: String) throws -> Config {
        let settings = URLSessionConfiguration.ephemeral
        settings.connectionProxyDictionary = [:]  // es un servidor local: sin proxy del sistema
        let session = URLSession(configuration: settings)
        defer { session.invalidateAndCancel() }

        // 1) ticket de un solo uso para abrir el WebSocket
        var request = URLRequest(url: origin.appendingPathComponent("api/auth/websocket-ticket/rpc"))
        request.httpMethod = "POST"
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let (body, status): (Data, Int) = try wait(10) { done in
            session.dataTask(with: request) { data, response, error in
                if let error = error { return done(.failure(error)) }
                done(.success((data ?? Data(), (response as? HTTPURLResponse)?.statusCode ?? 0)))
            }.resume()
        }
        if status == 401 || status == 403 { throw Unauthorized() }
        guard status == 200 else { throw T3Error("T3 Code respondió \(status)") }
        let ticket = try JSONDecoder().decode(Ticket.self, from: body).ticket

        // 2) WebSocket RPC: server.getConfig
        guard var url = URLComponents(url: origin.appendingPathComponent("ws"), resolvingAgainstBaseURL: false) else {
            throw T3Error("Dirección de T3 Code no válida")
        }
        url.scheme = origin.scheme == "https" ? "wss" : "ws"
        let escaped = ticket.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ticket
        url.percentEncodedQuery = "wsTicket=\(escaped)&orchestrationProtocol=2"
        let socket = session.webSocketTask(with: url.url!)
        socket.maximumMessageSize = 64 << 20  // la respuesta ronda 1 MB, que es justo el límite por defecto
        socket.resume()
        defer { socket.cancel(with: .normalClosure, reason: nil) }

        let call = #"{"_tag":"Request","id":"1","tag":"server.getConfig","payload":{},"headers":[]}"#
        let _: Void = try wait(20) { done in
            socket.send(.string(call)) { error in done(error.map { .failure($0) } ?? .success(())) }
        }
        while true {
            let message: URLSessionWebSocketTask.Message = try wait(20) { done in
                socket.receive { done($0) }
            }
            let data: Data
            switch message {
            case .string(let text): data = Data(text.utf8)
            case .data(let bytes): data = bytes
            @unknown default: continue
            }
            guard let header = try? JSONDecoder().decode(Header.self, from: data),
                  header._tag == "Exit", header.requestId == "1" else { continue }
            guard let config = try JSONDecoder().decode(Response.self, from: data).exit.value else {
                throw T3Error("T3 Code devolvió un error")
            }
            return config
        }
    }

    private static func accounts(from config: Config) -> [Account] {
        config.providers.compactMap { provider in
            guard provider.enabled != false, let limits = provider.usageLimits else { return nil }
            let account = Account(id: provider.instanceId, name: provider.displayName ?? provider.instanceId,
                                  needsAccess: limits.needsUsageAccess == true, windows: limits.windows ?? [])
            return account.windows.isEmpty && !account.needsAccess ? nil : account
        }
    }

    /// Espera a una operación asíncrona, con un máximo de segundos.
    private static func wait<T>(_ seconds: Double,
                                _ start: (@escaping (Result<T, Error>) -> Void) -> Void) throws -> T {
        let ready = DispatchSemaphore(value: 0)
        var result: Result<T, Error>?
        start { result = $0; ready.signal() }
        guard ready.wait(timeout: .now() + seconds) == .success, let value = result else {
            throw T3Error("T3 Code no responde")
        }
        return try value.get()
    }
}

// MARK: - Textos

enum Texts {
    static func percent(_ value: Double) -> String { "\(Int(value.rounded())) %" }

    static func windowLabel(_ window: UsageWindow) -> String {
        switch window.kind {
        case "session": return "Sesión (5 h)"
        case "weekly": return translate(window.label ?? "Weekly", "Weekly", "Semana")
        case "monthly": return translate(window.label ?? "Monthly", "Monthly", "Mes")
        default: return window.label ?? window.id ?? ""
        }
    }

    private static func translate(_ label: String, _ english: String, _ spanish: String) -> String {
        label.replacingOccurrences(of: "· " + english, with: "· " + spanish.lowercased())
            .replacingOccurrences(of: english, with: spanish)
    }

    static func shortLabel(_ window: UsageWindow) -> String {
        switch window.kind {
        case "session": return "ses."
        case "weekly": return "sem."
        case "monthly": return "mes"
        default: return window.label ?? window.id ?? ""
        }
    }

    static func resets(_ date: Date?) -> String {
        guard let date = date else { return "" }
        let seconds = date.timeIntervalSinceNow
        if seconds <= 0 { return "se reinicia ya" }
        if seconds < 3600 { return "se reinicia en \(Int((seconds / 60).rounded(.up))) min" }
        if seconds < 86400 {
            let minutes = Int(seconds) / 60
            return "se reinicia en \(minutes / 60) h \(String(format: "%02d", minutes % 60)) min"
        }
        return "se reinicia el " + format(date, "EEE d, HH:mm")
    }

    static func format(_ date: Date, _ pattern: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "es_ES")
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }
}
