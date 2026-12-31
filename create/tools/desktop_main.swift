// Finder entry point for the local Create bundle.
import AppKit
import Darwin
import Foundation
import Metal

func fail(_ message: String, alert: Bool = false) -> Never {
    fputs("Create. \(message)\n", stderr)
    if alert {
        NSApplication.shared.setActivationPolicy(.accessory)
        let panel = NSAlert()
        panel.messageText = "Create could not start"
        panel.informativeText = message
        panel.alertStyle = .warning
        panel.runModal()
    }
    exit(EXIT_FAILURE)
}

func canonical(_ path: String) -> String? {
    guard let absolute = realpath(path, nil) else { return nil }
    defer { free(absolute) }
    return String(validatingUTF8: absolute)
}

func details(_ path: String) -> stat? {
    var info = stat()
    guard lstat(path, &info) == 0 else { return nil }
    return info
}

func trusted(_ path: String, kind: mode_t) -> Bool {
    guard let info = details(path) else { return false }
    return (info.st_mode & S_IFMT) == kind && (info.st_mode & 0o022) == 0 &&
        (info.st_uid == 0 || info.st_uid == getuid())
}

func trustedChain(_ path: String, kind: mode_t, runtime: String, hops: Int = 0) -> Bool {
    guard let info = details(path), info.st_uid == 0 || info.st_uid == getuid() else { return false }
    let parent = (path as NSString).deletingLastPathComponent
    if (info.st_mode & S_IFMT) == S_IFLNK {
        guard hops < 8, path.hasPrefix(runtime + "/"),
              let link = try? FileManager.default.destinationOfSymbolicLink(atPath: path),
              !link.split(separator: "/").contains("..")
        else { return false }
        let directory = URL(fileURLWithPath: parent, isDirectory: true)
        let target = URL(fileURLWithPath: link, relativeTo: directory).standardizedFileURL.path
        guard target.hasPrefix(runtime + "/"),
              trustedChain(target, kind: kind, runtime: runtime, hops: hops + 1)
        else { return false }
    } else {
        guard (info.st_mode & S_IFMT) == kind, (info.st_mode & 0o022) == 0 else { return false }
    }
    return path == "/" || (!parent.isEmpty && trustedChain(parent, kind: S_IFDIR, runtime: runtime, hops: hops))
}

func interpreter(venv: String, runtime: String) -> String? {
    let python = venv + "/bin/python"
    guard let binary = canonical(python), binary.hasPrefix(runtime + "/"), access(binary, X_OK) == 0,
          trustedChain(python, kind: S_IFREG, runtime: runtime),
          trustedChain(venv + "/pyvenv.cfg", kind: S_IFREG, runtime: runtime)
    else { return nil }
    // Execute through the venv entry point so Python discovers its own pyvenv.cfg.
    return python
}

func runtimeBinding(under home: String, record: Any?) -> (venv: String, root: String, single: Bool)? {
    // An absent key identifies the earlier local bundles. A present invalid
    // value never selects the historical runtime.
    guard let record = record else {
        let root = home + "/Developer/Neo/QCAM-Native-Run"
        return (root + "/.venv", root, false)
    }
    guard let value = record as? [String: String], value.count == 2,
          value["Mode"] == "single-venv-1", let relative = value["Venv"],
          !relative.isEmpty, relative.utf8.count <= 4096,
          !relative.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
          !relative.split(separator: "/", omittingEmptySubsequences: false)
              .contains(where: { $0.isEmpty || $0 == "." || $0 == ".." })
    else { return nil }
    let venv = home + "/" + relative
    return (venv, venv, true)
}

func smokeHome(account: String, environment: [String: String]) -> String? {
    guard environment["QT_QPA_PLATFORM"] == "offscreen",
          let supplied = environment["HOME"], supplied.hasPrefix("/"),
          let isolated = canonical(supplied), isolated != account,
          let info = details(isolated), (info.st_mode & S_IFMT) == S_IFDIR,
          info.st_uid == getuid(), (info.st_mode & 0o077) == 0
    else { return nil }
    return isolated
}

func replaceProcess(_ program: String, arguments: [String], environment: [String: String]) {
    let env = environment.map { "\($0.key)=\($0.value)" }
    var argv = arguments.map { strdup($0) } + [nil]
    var envp = env.map { strdup($0) } + [nil]
    defer {
        for item in argv { free(item) }
        for item in envp { free(item) }
    }
    guard !argv.dropLast().contains(nil), !envp.dropLast().contains(nil) else { return }
    argv.withUnsafeMutableBufferPointer { args in
        envp.withUnsafeMutableBufferPointer { values in
            _ = execve(program, args.baseAddress!, values.baseAddress!)
        }
    }
}

let arguments = Array(CommandLine.arguments.dropFirst())
let smoke = arguments == ["--smoke"]
let finder = arguments.isEmpty || (arguments.count == 1 &&
    arguments[0].range(of: #"^-psn_[0-9]+_[0-9]+$"#, options: .regularExpression) != nil)
guard smoke || finder else { fail("Use the app directly or use --smoke alone.") }
guard let user = getpwuid(getuid()), let home = canonical(String(cString: user.pointee.pw_dir))
else { fail("The local account home is unavailable.", alert: finder) }

var environment = ["HOME": home, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"]
if smoke {
    guard let isolated = smokeHome(account: home, environment: ProcessInfo.processInfo.environment)
    else { fail("Smoke needs QT_QPA_PLATFORM=offscreen and a separate private HOME.") }
    environment["HOME"] = isolated
    environment["TMPDIR"] = isolated
    environment["QT_QPA_PLATFORM"] = "offscreen"
}
guard let metadata = Bundle.main.infoDictionary
else { fail("The app’s bundle information is unavailable.", alert: finder) }
let record = metadata["QCAMCreateRuntime"]
guard let runtime = runtimeBinding(under: home, record: record),
      !runtime.single || details(runtime.venv)?.st_uid == getuid(),
      let python = interpreter(venv: runtime.venv, runtime: runtime.root)
else {
    fail(record == nil ? "The trusted QCAM Native Run Python environment is unavailable." :
         "The app’s pinned Python environment is unavailable or untrusted. Rebuild from the local venv.",
         alert: finder)
}
guard let script = Bundle.main.resourceURL?
    .appendingPathComponent("project/studio/launch.py").path,
    trusted(script, kind: S_IFREG)
else { fail("The app’s bundled project is unavailable.", alert: finder) }

// A headless Mac may have no graphics device. Use the same software
// renderer in the workspace and its isolated launch diagnostic.
if MTLCreateSystemDefaultDevice() == nil {
    environment["CREATE_NO_METAL"] = "1"
    if smoke { fputs("Create. No Metal device. Using software rendering.\n", stderr) }
} else if smoke {
    fputs("Create. Metal device available.\n", stderr)
}
umask(0o077)
// Bind the selected entry to the launcher's fresh environment. A framework
// interpreter can re-exec before Python receives the application arguments.
environment["CREATE_BUNDLE_ENTRY"] = (runtime.single ? "single-" : "legacy-") + (smoke ? "smoke" : "window")
replaceProcess(python, arguments: [python, "-IB", script], environment: environment)
fail("The local Python runtime could not be started.", alert: finder)
