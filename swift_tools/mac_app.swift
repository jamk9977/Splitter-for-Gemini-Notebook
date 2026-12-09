import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var serverProcess: Process?
    private var serverPort: UInt16 = 0
    private var pendingOpenFileURLs: [URL] = []
    private var pageLoaded = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()
        setupWindow()

        do {
            let port = try findFreePort()
            serverPort = port
            try startPythonServer(port: port)
            waitForServerAndLoad(port: port)
        } catch {
            showFatalError(
                title: "起動エラー / Launch Error",
                message: error.localizedDescription
            )
            NSApp.terminate(nil)
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        let files = urls.filter { $0.isFileURL }
        guard !files.isEmpty else { return }
        if pageLoaded {
            dispatchLocalFilesToWebView(files)
        } else {
            pendingOpenFileURLs.append(contentsOf: files)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopPythonServer()
    }

    // MARK: - Menu Bar

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App Menu
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Splitter for Gemini Notebook について", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Splitter for Gemini Notebook を隠す", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "ほかを隠す", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "すべてを表示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Splitter for Gemini Notebook を終了", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // Edit Menu (required for Cmd+C / Cmd+V / Cmd+A inside WKWebView)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "編集")
        editMenu.addItem(withTitle: "取り消す", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "やり直す", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "カット", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "コピー", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "ペースト", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "すべてを選択", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // Window Menu
        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "ウインドウ")
        windowMenu.addItem(withTitle: "しまう", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "閉じる", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = windowMenu
    }

    // MARK: - Window & WebView

    private func setupWindow() {
        let contentRect = NSRect(x: 0, y: 0, width: 980, height: 840)
        window = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Splitter for Gemini Notebook"
        window.minSize = NSSize(width: 720, height: 600)
        window.appearance = NSAppearance(named: .aqua)
        window.backgroundColor = NSColor(red: 214/255, green: 212/255, blue: 208/255, alpha: 1.0)
        window.center()
        window.delegate = self

        let config = WKWebViewConfiguration()
        let ucc = WKUserContentController()
        ucc.add(self, name: "nativeBridge")
        config.userContentController = ucc

        webView = WKWebView(frame: contentRect, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        let loadingHTML = """
        <!DOCTYPE html>
        <html>
        <body style="margin:0;background:#0f172a;color:#94a3b8;font-family:-apple-system,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;">
          <div style="text-align:center;">
            <div style="font-size:28px;margin-bottom:8px;">📄</div>
            <div style="font-size:14px;">Splitter for Gemini Notebook を起動しています...</div>
          </div>
        </body>
        </html>
        """
        webView.loadHTMLString(loadingHTML, baseURL: nil)

        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // MARK: - Python Server Lifecycle

    private func locateAppDirectory() -> URL? {
        if let resURL = Bundle.main.resourceURL {
            let bundled = resURL.appendingPathComponent("app", isDirectory: true)
            if FileManager.default.fileExists(atPath: bundled.appendingPathComponent("app.py").path) {
                return bundled
            }
        }
        let devFallback = Bundle.main.bundleURL.deletingLastPathComponent()
        if FileManager.default.fileExists(atPath: devFallback.appendingPathComponent("app.py").path) {
            return devFallback
        }
        return nil
    }

    private func locatePythonExecutable() -> String? {
        var candidates: [String] = []
        if let envPy = ProcessInfo.processInfo.environment["NLM_PYTHON"], !envPy.isEmpty {
            candidates.append(envPy)
        }
        candidates.append(contentsOf: [
            "/usr/bin/python3",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"
        ])
        for path in candidates {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        return nil
    }

    // A fixed port keeps the page origin (http://127.0.0.1:PORT) the same on every
    // launch, so settings saved in localStorage (language, checkboxes) persist.
    private static let preferredPort: UInt16 = 47615

    private func findFreePort() throws -> UInt16 {
        if let port = try? bindPort(AppDelegate.preferredPort) { return port }
        return try bindPort(0)
    }

    private func bindPort(_ requested: UInt16) throws -> UInt16 {
        let sock = socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else {
            throw NSError(domain: "GeminiNotebookSplitter", code: 1, userInfo: [NSLocalizedDescriptionKey: "ソケットの作成に失敗しました。"])
        }
        defer { close(sock) }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = requested.bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bindResult = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else {
            throw NSError(domain: "GeminiNotebookSplitter", code: 2, userInfo: [NSLocalizedDescriptionKey: "空きポートの確保に失敗しました。"])
        }

        var boundAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameResult = withUnsafeMutablePointer(to: &boundAddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(sock, $0, &len)
            }
        }
        guard nameResult == 0 else {
            throw NSError(domain: "GeminiNotebookSplitter", code: 3, userInfo: [NSLocalizedDescriptionKey: "ポート番号の取得に失敗しました。"])
        }
        return UInt16(bigEndian: boundAddr.sin_port)
    }

    private func startPythonServer(port: UInt16) throws {
        guard let appDir = locateAppDirectory() else {
            throw NSError(domain: "GeminiNotebookSplitter", code: 10, userInfo: [NSLocalizedDescriptionKey: "アプリ内の app.py が見つかりませんでした。"])
        }
        guard let pythonPath = locatePythonExecutable() else {
            throw NSError(
                domain: "GeminiNotebookSplitter",
                code: 11,
                userInfo: [NSLocalizedDescriptionKey: "Python 3 (python3) が見つかりませんでした。Xcode Command Line Tools または Python 3 をインストールしてください。"]
            )
        }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonPath)
        proc.currentDirectoryURL = appDir
        proc.arguments = [
            appDir.appendingPathComponent("app.py").path,
            "--port", String(port),
            "--no-browser"
        ]

        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        let currentPath = env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + currentPath
        proc.environment = env

        let logDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs", isDirectory: true)
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logFileURL = logDir.appendingPathComponent("Splitter-for-Gemini-Notebook.log")
        FileManager.default.createFile(atPath: logFileURL.path, contents: nil)
        if let logHandle = try? FileHandle(forWritingTo: logFileURL) {
            logHandle.truncateFile(atOffset: 0)
            proc.standardOutput = logHandle
            proc.standardError = logHandle
        }

        try proc.run()
        serverProcess = proc
    }

    private func stopPythonServer() {
        guard let proc = serverProcess else { return }
        if proc.isRunning {
            proc.terminate()
            let deadline = Date().addingTimeInterval(1.5)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
        serverProcess = nil
    }

    private func waitForServerAndLoad(port: UInt16) {
        let healthURL = URL(string: "http://127.0.0.1:\(port)/api/defaults")!
        let appURL = URL(string: "http://127.0.0.1:\(port)/")!

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let deadline = Date().addingTimeInterval(12.0)
            var ready = false

            while Date() < deadline {
                if let proc = self?.serverProcess, !proc.isRunning {
                    break
                }
                let sem = DispatchSemaphore(value: 0)
                var ok = false
                var req = URLRequest(url: healthURL)
                req.timeoutInterval = 0.5
                URLSession.shared.dataTask(with: req) { _, resp, _ in
                    if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                        ok = true
                    }
                    sem.signal()
                }.resume()
                sem.wait()

                if ok {
                    ready = true
                    break
                }
                Thread.sleep(forTimeInterval: 0.08)
            }

            DispatchQueue.main.async {
                guard let self = self else { return }
                if ready {
                    self.webView.load(URLRequest(url: appURL))
                } else {
                    self.showFatalError(
                        title: "ローカルサーバー起動失敗",
                        message: "バックグラウンドサーバーに接続できませんでした。ログ (~/Library/Logs/Splitter-for-Gemini-Notebook.log) をご確認ください。"
                    )
                    NSApp.terminate(nil)
                }
            }
        }
    }

    // MARK: - Native JS Bridge (File & Folder Pickers)

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "nativeBridge",
              let body = message.body as? [String: Any],
              let action = body["action"] as? String else { return }
        let requestId = body["requestId"] as? String ?? ""

        switch action {
        case "pickFile":
            presentOpenPanel(chooseDirectories: false, requestId: requestId)
        case "pickFolder":
            presentOpenPanel(chooseDirectories: true, requestId: requestId)
        default:
            break
        }
    }

    private func presentOpenPanel(chooseDirectories: Bool, requestId: String) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = !chooseDirectories
        panel.canChooseDirectories = chooseDirectories
        panel.allowsMultipleSelection = !chooseDirectories
        panel.canCreateDirectories = chooseDirectories
        panel.prompt = chooseDirectories ? "選択" : "開く"
        panel.message = chooseDirectories
            ? "分割ファイルの保存先フォルダを選択してください"
            : "Gemini Notebook 用に分割するファイルを選択してください（複数可）"

        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self = self else { return }
            if response == .OK, chooseDirectories, let url = panel.url {
                self.sendBridgeCallback(requestId: requestId, payload: ["cancelled": false, "path": url.path])
            } else if response == .OK, !panel.urls.isEmpty {
                let payload: [String: Any] = [
                    "cancelled": false,
                    "files": panel.urls.map { self.fileInfo($0) }
                ]
                self.sendBridgeCallback(requestId: requestId, payload: payload)
            } else {
                self.sendBridgeCallback(requestId: requestId, payload: ["cancelled": true])
            }
        }
    }

    private func sendBridgeCallback(requestId: String, payload: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let jsonStr = String(data: data, encoding: .utf8) else { return }
        let escapedId = requestId.replacingOccurrences(of: "'", with: "\\'")
        let js = "window.__nativeBridgeResolve && window.__nativeBridgeResolve('\(escapedId)', \(jsonStr));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func fileInfo(_ url: URL) -> [String: Any] {
        let attrs = try? FileManager.default.attributesOfItem(atPath: url.path)
        let sizeBytes = (attrs?[.size] as? NSNumber)?.int64Value ?? 0
        let sizeMB = (Double(sizeBytes) / (1024.0 * 1024.0) * 100).rounded() / 100.0
        return [
            "path": url.path,
            "filename": url.lastPathComponent,
            "size_bytes": sizeBytes,
            "size_mb": sizeMB
        ]
    }

    private func dispatchLocalFilesToWebView(_ urls: [URL]) {
        let payload = urls.map { fileInfo($0) }
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let jsonStr = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.addLocalFiles && window.addLocalFiles(\(jsonStr));", completionHandler: nil)
    }

    // MARK: - WKUIDelegate (<input type="file">)

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in
            if response == .OK {
                completionHandler(panel.urls)
            } else {
                completionHandler(nil)
            }
        }
    }

    // MARK: - WKNavigationDelegate & WKDownloadDelegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView.url?.host == "127.0.0.1" {
            pageLoaded = true
            if !pendingOpenFileURLs.isEmpty {
                let pending = pendingOpenFileURLs
                pendingOpenFileURLs = []
                dispatchLocalFilesToWebView(pending)
            }
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        if let url = navigationAction.request.url,
           url.host == "127.0.0.1",
           (url.path.hasPrefix("/api/download/") || url.path.hasPrefix("/api/download-zip/")) {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let url = navigationResponse.response.url,
           url.host == "127.0.0.1",
           (url.path.hasPrefix("/api/download/") || url.path.hasPrefix("/api/download-zip/") || !navigationResponse.canShowMIMEType) {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.canCreateDirectories = true
        panel.beginSheetModal(for: window) { response in
            if response == .OK {
                completionHandler(panel.url)
            } else {
                completionHandler(nil)
            }
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "ダウンロードエラー"
        alert.informativeText = error.localizedDescription
        alert.beginSheetModal(for: window, completionHandler: nil)
    }

    // MARK: - Helpers

    private func showFatalError(title: String, message: String) {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = title
        alert.informativeText = message
        alert.runModal()
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
