// texai, as a Mac application with a window of its own.
//
// It carries no texai: only `uv` and a launcher (Resources/launcher.sh), which
// fetch the release this machine is on and run `texai serve`. This program
// starts that, shows texai's page in a WebKit view once it answers, and stops
// it on Quit. Everything texai does is still the page; this is the frame.
//
// What a browser does for a page and a bare WebKit view does not is done here:
// links that open a new window go to the default browser (Claude's sign-in
// page, a paper opened in a tab), downloads land in Downloads, and the page's
// own alert and confirm boxes are shown.

import Cocoa
import WebKit

let port = 8765
let address = URL(string: "http://127.0.0.1:\(port)/")!

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate,
  WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate
{
  var window: NSWindow!
  var web: WKWebView!
  var launcher: Process?
  var stopping = false
  var loaded = false

  lazy var resources: URL = Bundle.main.resourceURL!
  lazy var state: URL = {
    let base = FileManager.default.urls(
      for: .applicationSupportDirectory, in: .userDomainMask)[0]
    let dir = base.appendingPathComponent("texai", isDirectory: true)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    return dir
  }()
  var log: URL { state.appendingPathComponent("texai.log") }

  // ------------------------------------------------------------- starting

  func applicationDidFinishLaunching(_ notification: Notification) {
    buildMenu()
    guard let documents = documentsFolder() else {
      NSApp.terminate(nil)
      return
    }
    buildWindow()
    startLauncher(documents: documents)
    waitForServer(since: Date())
  }

  /// Where the documents are: asked once, and kept. texai opens only what is under it.
  func documentsFolder() -> String? {
    let kept = state.appendingPathComponent("folder")
    if let path = try? String(contentsOf: kept, encoding: .utf8)
      .trimmingCharacters(in: .whitespacesAndNewlines), !path.isEmpty,
      FileManager.default.fileExists(atPath: path)
    {
      return path
    }
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.allowsMultipleSelection = false
    panel.canCreateDirectories = true
    panel.prompt = "Choose"
    panel.message =
      "Where are your LaTeX documents? texai opens only what is under the folder you choose."
    NSApp.activate(ignoringOtherApps: true)
    guard panel.runModal() == .OK, let url = panel.url else { return nil }
    try? url.path.write(to: kept, atomically: true, encoding: .utf8)
    return url.path
  }

  func startLauncher(documents: String) {
    FileManager.default.createFile(atPath: log.path, contents: nil)
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/bin/sh")
    process.arguments = [
      resources.appendingPathComponent("start.sh").path,
      resources.path + "/", state.path, documents,
    ]
    var environment = ProcessInfo.processInfo.environment
    // The page is shown here, not in a browser.
    environment["TEXAI_LAUNCHER_NO_OPEN"] = "1"
    process.environment = environment
    if let handle = try? FileHandle(forWritingTo: log) {
      process.standardOutput = handle
      process.standardError = handle
    }
    process.terminationHandler = { [weak self] _ in
      DispatchQueue.main.async { self?.launcherEnded() }
    }
    do {
      try process.run()
      launcher = process
    } catch {
      fail("texai could not be started: \(error.localizedDescription)")
    }
  }

  /// texai stopped by itself: say what it said last, and go too.
  func launcherEnded() {
    if stopping { return }
    let said = (try? String(contentsOf: log, encoding: .utf8)) ?? ""
    let last = said.split(separator: "\n").suffix(12).joined(separator: "\n")
    fail("texai has stopped.\n\n\(last)")
  }

  func fail(_ message: String) {
    stopping = true
    let alert = NSAlert()
    alert.alertStyle = .warning
    alert.messageText = "texai"
    alert.informativeText = message
    alert.runModal()
    NSApp.terminate(nil)
  }

  /// Ask until texai answers, then show its page. The first start fetches
  /// texai, which can take a minute or two.
  func waitForServer(since began: Date) {
    if stopping || loaded { return }
    var request = URLRequest(url: address.appendingPathComponent("api/workspaces"))
    request.timeoutInterval = 2
    request.cachePolicy = .reloadIgnoringLocalCacheData
    URLSession.shared.dataTask(with: request) { [weak self] _, response, _ in
      DispatchQueue.main.async {
        guard let self = self, !self.stopping, !self.loaded else { return }
        if let http = response as? HTTPURLResponse, http.statusCode < 500 {
          self.loaded = true
          self.web.load(URLRequest(url: address))
          return
        }
        if Date().timeIntervalSince(began) > 600 {
          self.fail("texai did not start. See \(self.log.path).")
          return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
          self.waitForServer(since: began)
        }
      }
    }.resume()
  }

  // --------------------------------------------------------------- window

  func buildWindow() {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .default()
    web = WKWebView(frame: .zero, configuration: configuration)
    web.navigationDelegate = self
    web.uiDelegate = self
    web.allowsBackForwardNavigationGestures = false

    let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
    let size = NSSize(width: min(1500, screen.width * 0.9), height: min(1000, screen.height * 0.9))
    window = NSWindow(
      contentRect: NSRect(origin: .zero, size: size),
      styleMask: [.titled, .closable, .miniaturizable, .resizable],
      backing: .buffered, defer: false)
    window.title = "texai"
    window.delegate = self
    window.contentView = web
    window.isReleasedWhenClosed = false
    window.center()
    window.setFrameAutosaveName("texai")
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)

    web.loadHTMLString(
      """
      <!doctype html><meta charset="utf-8">
      <body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
        background:#1b1d21;color:#c9d1d9;font:15px -apple-system,sans-serif;text-align:center">
      <div><div style="font-size:22px;margin-bottom:10px">Starting texai…</div>
      <div style="color:#8b949e">The first start fetches texai, which can take a minute.</div></div>
      """, baseURL: nil)
  }

  /// Closing the window leaves texai running, as an agent may be at work:
  /// the Dock icon brings the window back, and Quit stops it.
  func windowShouldClose(_ sender: NSWindow) -> Bool {
    sender.orderOut(nil)
    return false
  }

  func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
    window?.makeKeyAndOrderFront(nil)
    return true
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    return false
  }

  func applicationWillTerminate(_ notification: Notification) {
    stopping = true
    if let process = launcher, process.isRunning {
      process.terminate()
      let deadline = Date().addingTimeInterval(5)
      while process.isRunning && Date() < deadline {
        Thread.sleep(forTimeInterval: 0.1)
      }
    }
  }

  // ----------------------------------------------------------------- menu

  func buildMenu() {
    let main = NSMenu()

    let appItem = NSMenuItem()
    let appMenu = NSMenu()
    appMenu.addItem(
      withTitle: "About texai", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
      keyEquivalent: "")
    appMenu.addItem(.separator())
    appMenu.addItem(withTitle: "Hide texai", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
    appMenu.addItem(.separator())
    appMenu.addItem(withTitle: "Quit texai", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    appItem.submenu = appMenu
    main.addItem(appItem)

    // Without these the usual keys do nothing in a web view.
    let editItem = NSMenuItem()
    let edit = NSMenu(title: "Edit")
    edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
    let redo = edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
    redo.keyEquivalentModifierMask = [.command, .shift]
    edit.addItem(.separator())
    edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    editItem.submenu = edit
    main.addItem(editItem)

    let viewItem = NSMenuItem()
    let view = NSMenu(title: "View")
    let reload = view.addItem(withTitle: "Reload", action: #selector(reloadPage(_:)), keyEquivalent: "r")
    reload.target = self
    let browser = view.addItem(
      withTitle: "Open in Browser", action: #selector(openInBrowser(_:)), keyEquivalent: "")
    browser.target = self
    viewItem.submenu = view
    main.addItem(viewItem)

    let windowItem = NSMenuItem()
    let windowMenu = NSMenu(title: "Window")
    windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
    windowMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
    let show = windowMenu.addItem(withTitle: "texai", action: #selector(showWindow(_:)), keyEquivalent: "0")
    show.target = self
    windowItem.submenu = windowMenu
    main.addItem(windowItem)
    NSApp.windowsMenu = windowMenu

    NSApp.mainMenu = main
  }

  @objc func reloadPage(_ sender: Any?) {
    if loaded { web.reload() }
  }

  @objc func openInBrowser(_ sender: Any?) {
    NSWorkspace.shared.open(web.url?.scheme == "http" ? web.url! : address)
  }

  @objc func showWindow(_ sender: Any?) {
    window?.makeKeyAndOrderFront(nil)
  }

  // ------------------------------------------------- what a browser would do

  func isOurs(_ url: URL?) -> Bool {
    guard let url = url else { return false }
    if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { return true }
    return (url.host == "127.0.0.1" || url.host == "localhost") && url.port == port
  }

  /// A link that asks for a new window (target=_blank, window.open): the
  /// default browser has it. Claude's sign-in page is one; so is a PDF opened in a tab.
  func webView(
    _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
    for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures
  ) -> WKWebView? {
    if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
    return nil
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    if navigationAction.shouldPerformDownload {
      decisionHandler(.download)
      return
    }
    let url = navigationAction.request.url
    if navigationAction.targetFrame?.isMainFrame == true, !isOurs(url), let url = url {
      // Somewhere else on the web: not in texai's window.
      NSWorkspace.shared.open(url)
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
    decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
  ) {
    decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
  }

  func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
    download.delegate = self
  }

  func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
    download.delegate = self
  }

  var downloaded: [ObjectIdentifier: URL] = [:]

  func download(
    _ download: WKDownload, decideDestinationUsing response: URLResponse,
    suggestedFilename: String, completionHandler: @escaping (URL?) -> Void
  ) {
    let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
    let name = suggestedFilename.isEmpty ? "download" : suggestedFilename
    var target = folder.appendingPathComponent(name)
    let stem = target.deletingPathExtension().lastPathComponent
    let ext = target.pathExtension
    var n = 2
    while FileManager.default.fileExists(atPath: target.path) {
      target = folder.appendingPathComponent(ext.isEmpty ? "\(stem) \(n)" : "\(stem) \(n).\(ext)")
      n += 1
    }
    downloaded[ObjectIdentifier(download)] = target
    completionHandler(target)
  }

  func downloadDidFinish(_ download: WKDownload) {
    if let url = downloaded.removeValue(forKey: ObjectIdentifier(download)) {
      NSWorkspace.shared.activateFileViewerSelecting([url])
    }
  }

  // The page's own boxes: without these, alert does nothing and confirm says no.

  func webView(
    _ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
    initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void
  ) {
    let alert = NSAlert()
    alert.messageText = "texai"
    alert.informativeText = message
    alert.runModal()
    completionHandler()
  }

  func webView(
    _ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
    initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void
  ) {
    let alert = NSAlert()
    alert.messageText = "texai"
    alert.informativeText = message
    alert.addButton(withTitle: "OK")
    alert.addButton(withTitle: "Cancel")
    completionHandler(alert.runModal() == .alertFirstButtonReturn)
  }

  func webView(
    _ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String,
    defaultText: String?, initiatedByFrame frame: WKFrameInfo,
    completionHandler: @escaping (String?) -> Void
  ) {
    let alert = NSAlert()
    alert.messageText = "texai"
    alert.informativeText = prompt
    let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
    field.stringValue = defaultText ?? ""
    alert.accessoryView = field
    alert.addButton(withTitle: "OK")
    alert.addButton(withTitle: "Cancel")
    completionHandler(alert.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
  }

  func webView(
    _ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
    initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void
  ) {
    let panel = NSOpenPanel()
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection
    panel.canChooseDirectories = parameters.allowsDirectories
    completionHandler(panel.runModal() == .OK ? panel.urls : nil)
  }

  /// The view's process died (memory, a crash): show the page again.
  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    if loaded { webView.load(URLRequest(url: address)) }
  }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
