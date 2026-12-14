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
  WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler
{
  var window: NSWindow!
  var web: WKWebView!
  var launcher: Process?
  var stopping = false
  var loaded = false
  var documents = ""
  // An update under way: the release being moved to, and the one to go back
  // to if it will not start.
  var updatingTo: String?
  var updatingFrom: String?
  var restarting = false
  var updateItem: NSMenuItem?
  // A document picked in the open dialog that texai could not take until it
  // had been restarted on a wider folder: made a workspace once it is back.
  var pendingPick: String?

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
    guard let folder = documentsFolder() else {
      NSApp.terminate(nil)
      return
    }
    documents = folder
    adoptBundledVersion()
    buildWindow()
    startLauncher(documents: documents)
    waitForServer(since: Date())
    // For a test with nobody at the keyboard: update without being asked.
    if ProcessInfo.processInfo.environment["TEXAI_APP_UPDATE_NOW"] != nil {
      DispatchQueue.main.asyncAfter(deadline: .now() + 20) { self.checkForUpdates(quiet: true) }
    }
  }

  var folderFile: URL { state.appendingPathComponent("folder") }

  /// Where texai may open documents from: everything under it can be made a
  /// workspace. The home folder unless another was chosen (the texai menu),
  /// so a document is simply picked in the open dialog, wherever it is.
  func documentsFolder() -> String? {
    if let path = try? String(contentsOf: folderFile, encoding: .utf8)
      .trimmingCharacters(in: .whitespacesAndNewlines), !path.isEmpty,
      FileManager.default.fileExists(atPath: path)
    {
      return path
    }
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    try? home.write(to: folderFile, atomically: true, encoding: .utf8)
    return home
  }

  /// The texai menu's "Documents Folder…": keep texai to one folder, or widen it.
  @objc func chooseDocumentsFolder(_ sender: Any?) {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.allowsMultipleSelection = false
    panel.prompt = "Choose"
    panel.directoryURL = URL(fileURLWithPath: documents)
    panel.message =
      "texai opens only documents under this folder (now \(documents)). Workspaces outside the new one stay listed but will not open."
    guard panel.runModal() == .OK, let url = panel.url, url.path != documents else { return }
    useFolder(url.path)
  }

  /// Start texai again on another folder, and show its page.
  func useFolder(_ path: String) {
    try? path.write(to: folderFile, atomically: true, encoding: .utf8)
    documents = path
    restartServer(title: "Restarting texai…", detail: "Now opening documents under \(path).")
  }

  func restartServer(title: String, detail: String) {
    restarting = true
    loaded = false
    showStarting(detail, title: title)
    let old = launcher
    DispatchQueue.global().async {
      if let process = old, process.isRunning {
        process.terminate()
        process.waitUntilExit()
      }
      DispatchQueue.main.async {
        self.restarting = false
        self.startLauncher(documents: self.documents)
        self.waitForServer(since: Date())
      }
    }
  }

  // ------------------------------------------------- picking a document
  //
  // "New workspace" on texai's page asks here (see home.js), and gets back the
  // path picked in the Mac's own open dialog.

  func pickDocument() {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = true
    panel.allowsMultipleSelection = false
    panel.prompt = "Open"
    panel.message = "Choose a LaTeX document (its .tex), or the folder it is in."
    panel.allowedFileTypes = ["tex"]
    if lastPicked == nil { panel.directoryURL = URL(fileURLWithPath: documents) }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    lastPicked = url.deletingLastPathComponent().path
    handBack(url.path)
  }

  var lastPicked: String?

  /// Give texai's page the path that was picked.
  func handBack(_ path: String) {
    guard let data = try? JSONSerialization.data(withJSONObject: [path]),
      let list = String(data: data, encoding: .utf8)
    else { return }
    web.evaluateJavaScript("window.texaiPicked && window.texaiPicked(\(list)[0])", completionHandler: nil)
  }

  /// The document is outside the folder texai is kept to. Offer to widen it.
  func widen(for path: String) {
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    let wider = path.hasPrefix(home + "/") ? home : URL(fileURLWithPath: path).deletingLastPathComponent().path
    let alert = NSAlert()
    alert.messageText = "That document is outside texai's folder"
    alert.informativeText =
      "texai is set to open documents under \(documents). Open documents under \(wider) instead? texai restarts, and then opens the document."
    alert.addButton(withTitle: "Use \(wider == home ? "my home folder" : "that folder")")
    alert.addButton(withTitle: "Cancel")
    guard alert.runModal() == .alertFirstButtonReturn else { return }
    pendingPick = path
    useFolder(wider)
  }

  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    // Back on texai's page after a restart for a document: make its workspace.
    if loaded, let path = pendingPick, isOurs(webView.url) {
      pendingPick = nil
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { self.handBack(path) }
    }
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
    process.terminationHandler = { [weak self] ended in
      DispatchQueue.main.async { self?.launcherEnded(ended) }
    }
    do {
      try process.run()
      launcher = process
    } catch {
      fail("texai could not be started: \(error.localizedDescription)")
    }
  }

  /// texai stopped by itself: say what it said last, and go too.
  func launcherEnded(_ ended: Process) {
    // One that was stopped to make way for another is not texai stopping.
    if stopping || restarting || ended !== launcher { return }
    if let failed = updatingTo, let previous = updatingFrom {
      // The release just moved to would not start: back to the one that did.
      updatingTo = nil
      updatingFrom = nil
      writeVersion(previous)
      showStarting("texai \(failed) would not start. Going back to \(previous)…")
      loaded = false
      startLauncher(documents: documents)
      waitForServer(since: Date())
      let alert = NSAlert()
      alert.alertStyle = .warning
      alert.messageText = "The update did not work"
      alert.informativeText = "texai \(failed) would not start, so \(previous) is running again."
      alert.runModal()
      return
    }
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
          // An update that got this far has started: there is nothing to go back from.
          self.updatingTo = nil
          self.updatingFrom = nil
          self.window.title = "texai"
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
    // The page is a document being read, not text being written: the system's
    // own helpers on a selection (Writing Tools, "Ask Siri…") are in the way
    // of texai's, which appear in the same place.
    // Asked for by name: the setting came with macOS 15, and this is built
    // with tools that may be older than the Mac it runs on. -1 is "none".
    if configuration.responds(to: Selector(("setWritingToolsBehavior:"))) {
      configuration.setValue(-1, forKey: "writingToolsBehavior")
    }
    // The page's own Update button asks here, so there is one way to update.
    configuration.userContentController.add(self, name: "texaiUpdate")
    // "New workspace": the Mac's own open dialog, and what to do when the
    // document picked is outside the folder texai is kept to.
    configuration.userContentController.add(self, name: "texaiPick")
    configuration.userContentController.add(self, name: "texaiWiden")
    web = WKWebView(frame: .zero, configuration: configuration)
    web.navigationDelegate = self
    web.uiDelegate = self
    web.allowsBackForwardNavigationGestures = false
    // No preview bubble on a pressed link either: links here are texai's own.
    web.allowsLinkPreview = false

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

    showStarting("The first start fetches texai, which can take a minute.")
  }

  /// The page shown while texai is not there to show its own.
  func showStarting(_ detail: String, title: String = "Starting texai…") {
    let safe = detail.replacingOccurrences(of: "<", with: "&lt;")
    web.loadHTMLString(
      """
      <!doctype html><meta charset="utf-8">
      <body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
        background:#1b1d21;color:#c9d1d9;font:15px -apple-system,sans-serif;text-align:center">
      <div><div style="font-size:22px;margin-bottom:10px">\(title)</div>
      <div style="color:#8b949e">\(safe)</div></div>
      """, baseURL: nil)
  }

  // --------------------------------------------------------------- updating
  //
  // The release to run is a line in a file (see launcher.sh). Updating is:
  // ask PyPI what the newest is, have uv fetch it while texai goes on running,
  // then stop texai, change the line, and start it again. If the new release
  // will not start, the line is put back and the old one started.

  var versionFile: URL { state.appendingPathComponent("version") }

  func currentVersion() -> String {
    let kept = (try? String(contentsOf: versionFile, encoding: .utf8)) ?? ""
    let bundled =
      (try? String(contentsOf: resources.appendingPathComponent("version"), encoding: .utf8)) ?? ""
    let version = kept.trimmingCharacters(in: .whitespacesAndNewlines)
    return version.isEmpty ? bundled.trimmingCharacters(in: .whitespacesAndNewlines) : version
  }

  /// A newer application brings a newer texai: installing one should not
  /// leave the machine on the release an older one was last running. The
  /// release kept is only ever moved forward here, so an update made from
  /// inside an older application is not undone by starting it again.
  func adoptBundledVersion() {
    let bundled =
      ((try? String(contentsOf: resources.appendingPathComponent("version"), encoding: .utf8)) ?? "")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    let kept = ((try? String(contentsOf: versionFile, encoding: .utf8)) ?? "")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    // (Not in the test that starts on an older release to watch it update.)
    if ProcessInfo.processInfo.environment["TEXAI_APP_UPDATE_NOW"] != nil { return }
    if parts(bundled) != nil, kept.isEmpty || isNewer(bundled, than: kept) {
      writeVersion(bundled)
    }
  }

  func writeVersion(_ version: String) {
    try? (version + "\n").write(to: versionFile, atomically: true, encoding: .utf8)
  }

  /// "0.3.14" as numbers to compare; nil for anything that is not a plain release.
  func parts(_ version: String) -> [Int]? {
    let pieces = version.split(separator: ".").map { Int($0) }
    return pieces.isEmpty || pieces.contains(where: { $0 == nil }) ? nil : pieces.map { $0! }
  }

  func isNewer(_ latest: String, than current: String) -> Bool {
    guard let a = parts(latest), let b = parts(current) else { return false }
    for i in 0..<max(a.count, b.count) {
      let x = i < a.count ? a[i] : 0
      let y = i < b.count ? b[i] : 0
      if x != y { return x > y }
    }
    return false
  }

  @objc func checkForUpdatesFromMenu(_ sender: Any?) {
    checkForUpdates(quiet: false)
  }

  /// Ask PyPI for the newest release. `quiet`: update without asking (a click
  /// on the page's own Update button already said yes).
  func checkForUpdates(quiet: Bool) {
    if updatingTo != nil || restarting { return }
    var request = URLRequest(url: URL(string: "https://pypi.org/pypi/texai/json")!)
    request.timeoutInterval = 10
    request.cachePolicy = .reloadIgnoringLocalCacheData
    URLSession.shared.dataTask(with: request) { [weak self] data, _, _ in
      var latest: String?
      if let data = data,
        let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
        let info = json["info"] as? [String: Any]
      {
        latest = info["version"] as? String
      }
      DispatchQueue.main.async {
        guard let self = self else { return }
        let current = self.currentVersion()
        guard let latest = latest else {
          if !quiet { self.say("texai could not reach PyPI to look for an update.") }
          return
        }
        if !self.isNewer(latest, than: current) {
          if !quiet { self.say("texai \(current) is the newest there is.") }
          // A test waiting for a release PyPI has only just been given.
          if ProcessInfo.processInfo.environment["TEXAI_APP_UPDATE_NOW"] != nil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 30) { self.checkForUpdates(quiet: true) }
          }
          return
        }
        if !quiet {
          let alert = NSAlert()
          alert.messageText = "texai \(latest) is available"
          alert.informativeText = "You have \(current). Updating restarts texai, which takes a moment."
          alert.addButton(withTitle: "Update")
          alert.addButton(withTitle: "Later")
          if alert.runModal() != .alertFirstButtonReturn { return }
        }
        self.update(to: latest, from: current)
      }
    }.resume()
  }

  func say(_ message: String) {
    let alert = NSAlert()
    alert.messageText = "texai"
    alert.informativeText = message
    alert.runModal()
  }

  /// Fetch the release with uv while texai goes on running, then swap.
  func update(to latest: String, from current: String) {
    guard parts(latest) != nil else { return }
    updatingTo = latest
    updateItem?.isEnabled = false
    window.title = "texai — fetching \(latest)…"
    let fetch = Process()
    fetch.executableURL = resources.appendingPathComponent("uv")
    // Asked afresh: uv remembers for a while which releases there are, and
    // would say there is no such one of a release PyPI has only just listed.
    fetch.arguments = [
      "tool", "run", "--refresh-package", "texai", "--from", "texai==\(latest)", "texai",
      "--version",
    ]
    if let handle = try? FileHandle(forWritingTo: log) {
      handle.seekToEndOfFile()
      fetch.standardOutput = handle
      fetch.standardError = handle
    }
    fetch.terminationHandler = { [weak self] done in
      DispatchQueue.main.async {
        guard let self = self else { return }
        self.updateItem?.isEnabled = true
        if done.terminationStatus != 0 {
          self.updatingTo = nil
          self.window.title = "texai"
          self.say("texai \(latest) could not be fetched, so nothing was changed. See \(self.log.path).")
          return
        }
        self.swap(to: latest, from: current)
      }
    }
    do {
      try fetch.run()
    } catch {
      updatingTo = nil
      window.title = "texai"
      say("The update could not be started: \(error.localizedDescription)")
    }
  }

  /// Stop texai, name the new release, start it, and show its page again.
  func swap(to latest: String, from current: String) {
    updatingFrom = current
    window.title = "texai — updating to \(latest)…"
    writeVersion(latest)
    restartServer(title: "Updating texai…", detail: "Restarting on \(latest).")
  }

  /// The page's own Update button, pressed inside this window.
  func userContentController(
    _ userContentController: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    switch message.name {
    case "texaiUpdate":
      checkForUpdates(quiet: true)
    case "texaiPick":
      pickDocument()
    case "texaiWiden":
      if let body = message.body as? [String: Any], let path = body["path"] as? String {
        widen(for: path)
      }
    default:
      break
    }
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
    let update = appMenu.addItem(
      withTitle: "Check for Updates…", action: #selector(checkForUpdatesFromMenu(_:)),
      keyEquivalent: "")
    update.target = self
    updateItem = update
    let folder = appMenu.addItem(
      withTitle: "Documents Folder…", action: #selector(chooseDocumentsFolder(_:)),
      keyEquivalent: "")
    folder.target = self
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
