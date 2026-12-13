import CoreLocation
import UIKit
import Vision
import XCTest

enum RunnerError: Error, CustomStringConvertible {
    case badRequest(String)
    case actionFailed(String)

    var description: String {
        switch self {
        case .badRequest(let message), .actionFailed(let message): return message
        }
    }
}

/// Always called on the main thread.
final class Router {
    static let springboardID = "com.apple.springboard"
    static let spotlightID = "com.apple.Spotlight"
    /// System prompts that iOS shows over the app asking for them, as apps of their own. They are
    /// not among the installed apps the host lists, so they are named here. Add one when a prompt
    /// on screen is missing from the tree.
    static let promptServices = [
        "com.apple.ContactsUI.LimitedAccessPromptView",  // "How do you want to share contacts?"
    ]
    static let tappableTypes: [XCUIElement.ElementType] = [
        .button, .link, .cell, .icon, .switch, .toggle, .menuItem, .segmentedControl, .textField, .searchField,
    ]

    private(set) var shouldStop = false
    /// The app the host last launched or activated; the tree and gestures target it.
    private var currentBundleID: String?
    /// Apps that never stop animating (Safari on an iPhone, with its welcome card): XCUITest waits for their
    /// animations to end before and after each action, up to minutes. Once one action took that long, the
    /// runner stops waiting for that app's animations; waiting for its event loop to be idle stays.
    private var restless: Set<String> = []
    static let restlessSeconds: TimeInterval = 10
    private var pendingIssues: [String] = []
    /// Installed apps, sent by the host, used to find the foreground app.
    private var knownApps: [String] = []
    /// The status bar's frame per orientation: it never moves otherwise, and a query costs ~90 ms.
    private var statusBarFrames: [Int: CGRect] = [:]

    func recordIssue(_ message: String) {
        pendingIssues.append(message)
    }

    func handle(_ request: HTTPRequest) -> HTTPResponse {
        pendingIssues.removeAll()
        let started = Date()
        defer { noteRestless(request, seconds: Date().timeIntervalSince(started)) }
        do {
            let response = try route(request)
            if !pendingIssues.isEmpty {
                return .error(pendingIssues.joined(separator: "\n"), status: 500)
            }
            return response
        } catch let error as RunnerError {
            if case .badRequest = error { return .error(error.description, status: 400) }
            return .error(error.description, status: 500)
        } catch {
            return .error("\(error)", status: 500)
        }
    }

    /// An XCUIApplication, told not to wait for the animations of an app known to animate without end.
    private func application(_ bundleID: String, waitForAnimations: Bool = true) -> XCUIApplication {
        let app = XCUIApplication(bundleIdentifier: bundleID)
        if !waitForAnimations || restless.contains(bundleID) {
            Self.waitForAnimations(app, false)
        }
        return app
    }

    /// XCUIApplication's own switch (not in its public header): checked before use, so a later Xcode without it
    /// only loses the speed-up.
    private static func waitForAnimations(_ app: XCUIApplication, _ wait: Bool) {
        if app.responds(to: NSSelectorFromString("setIdleAnimationWaitEnabled:")) {
            app.setValue(wait, forKey: "idleAnimationWaitEnabled")
        }
    }

    /// Actions that wait for the app to settle. One of them slower than `restlessSeconds` (beyond what it asked
    /// for: a long press, a slow swipe) means the app never settles: stop waiting for its animations.
    private func noteRestless(_ request: HTTPRequest, seconds: TimeInterval) {
        let waits = ["/tap", "/swipe", "/type", "/erase", "/pinch", "/press", "/adjust", "/launch", "/terminate"]
        guard seconds > Self.restlessSeconds, request.method == "POST", waits.contains(request.path) else { return }
        let body = (try? request.json()) ?? [:]
        let asked = (body["duration"] as? Double ?? 0) + (body["seconds"] as? Double ?? 0)
        guard seconds - asked > Self.restlessSeconds else { return }
        let appID = request.path == "/launch" ? body["bundleId"] as? String : activeAppID()
        if let appID, appID != Self.springboardID, !restless.contains(appID) {
            restless.insert(appID)
            NSLog("Ghosthand: \(appID) took \(Int(seconds)) s to settle; no longer waiting for its animations")
        }
    }

    private func route(_ request: HTTPRequest) throws -> HTTPResponse {
        switch (request.method, request.path) {
        case ("GET", "/health"):
            let system = try systemUI()
            return .json(["ok": true, "currentApp": activeAppID(system), "locked": system.locked,
                          "restless": restless.sorted()])

        case ("GET", "/screen"):
            let size = layout().size
            return .json([
                "width": size.width,
                "height": size.height,
                "scale": UIScreen.main.scale,
                "orientation": orientationName(XCUIDevice.shared.orientation),
            ])

        case ("GET", "/screenshot"):
            let layout = layout()
            let shot = XCUIScreen.main.screenshot()
            guard request.query["format"] == "jpeg" else {
                let png = layout.orientation == .up
                    ? shot.pngRepresentation
                    : render(shot.image, layout, scale: UIScreen.main.scale).pngData() ?? Data()
                return HTTPResponse(status: 200, contentType: "image/png", body: png)
            }
            // One pixel per point, compressed: about 20x less to send than the full PNG,
            // which matters over Wi-Fi.
            let jpeg = render(shot.image, layout, scale: 1).jpegData(compressionQuality: 0.8) ?? Data()
            return HTTPResponse(status: 200, contentType: "image/jpeg", body: jpeg)

        case ("GET", "/text"):
            // Text read off the screen, for what the accessibility tree misses (web content,
            // custom-drawn views). Frames are in points, like the tree.
            let accurate = request.query["level"] != "fast"
            let layout = layout()
            let texts = try recognizeText(in: XCUIScreen.main.screenshot().image, layout: layout, accurate: accurate)
            // The status bar (clock, signal) is SpringBoard's and its icons read as noise. An app in
            // landscape hides it on an iPhone, and SpringBoard's frames stay in portrait.
            let bar = layout.orientation == .up ? statusBarFrame() : .null
            return .json(["texts": texts.filter { text in
                guard let frame = text["frame"] as? [String: CGFloat] else { return false }
                return !bar.contains(CGPoint(x: frame["x"]! + frame["width"]! / 2, y: frame["y"]! + frame["height"]! / 2))
            }])

        case ("GET", "/tree"):
            let system = try systemUI()
            let appID = request.query["bundleId"] ?? activeAppID(system)
            let app = application(appID)
            let maxDepth = Int(request.query["maxDepth"] ?? "") ?? 60
            var tree = serialize(try app.snapshot(), depth: 0, maxDepth: maxDepth)
            tree["bundleId"] = appID
            tree["locked"] = system.locked
            var children = tree["children"] as? [[String: Any]] ?? []
            // System alerts (permissions, etc.) belong to SpringBoard but sit on top of the app.
            if appID != Self.springboardID {
                children = system.alerts.map { serialize($0, depth: 0, maxDepth: maxDepth) } + children
            }
            // Picture in Picture: the app playing the video may list its window at (0, 0), which
            // is wrong, so windows smaller than the screen are dropped; SpringBoard's copy has the
            // real position. The host marks what it covers, since a tap there would hit the video.
            children = children.filter { !isSmallerThanScreen($0) }
            children += system.pictureInPicture.map { window in
                var node = serialize(window, depth: 0, maxDepth: maxDepth)
                node["floating"] = true
                return node
            }
            tree["children"] = children
            return .json(tree)

        case ("POST", "/tap"):
            let body = try request.json()
            let point = coordinate(x: try number(body, "x"), y: try number(body, "y"))
            if let duration = body["duration"] as? Double, duration > 0 {
                point.press(forDuration: duration)
            } else if body["taps"] as? Int == 2 {
                point.doubleTap()
            } else {
                point.tap()
            }
            return .json(["ok": true])

        case ("POST", "/sequence"):
            // Several taps in one request, for controls that disappear before another round trip
            // (video player controls, menus). A step naming an element waits for it to appear.
            let body = try request.json()
            guard let steps = body["steps"] as? [[String: Any]], !steps.isEmpty else {
                throw RunnerError.badRequest("missing 'steps'")
            }
            let timeout = body["timeout"] as? Double ?? 3
            let videos = try systemUI().pictureInPicture
            for (index, step) in steps.enumerated() {
                do {
                    try runStep(step, timeout: timeout, videos: videos)
                } catch let error as RunnerError {
                    let done = index == 0 ? "nothing was tapped" : "steps 1-\(index) were done"
                    throw RunnerError.actionFailed("step \(index + 1) of \(steps.count): \(error); \(done)")
                }
            }
            return .json(["ok": true, "steps": steps.count])

        case ("POST", "/adjust"):
            // Picker wheels and sliders: a swipe lands on a value only by luck, XCUITest sets it exactly.
            let body = try request.json()
            let point = CGPoint(x: try number(body, "x"), y: try number(body, "y"))
            let app = application(activeAppID())
            let at = { (query: XCUIElementQuery) in
                query.allElementsBoundByIndex.last { $0.frame.contains(point) }
            }
            if let wheel = at(app.pickerWheels) {
                guard let value = body["value"] as? String else {
                    throw RunnerError.badRequest("a picker wheel takes a 'value' string, one of its rows")
                }
                wheel.adjust(toPickerWheelValue: value)
                // XCUITest names a wheel's rows only when the value is none of them. They go back to the
                // host, which finds the row that was meant ("7" for "7 minutes", whatever the language).
                if let rows = Self.wheelRows(in: pendingIssues) {
                    pendingIssues.removeAll()
                    return .json(["ok": false, "rows": rows, "value": wheel.value as? String ?? ""])
                }
                return .json(["ok": true, "value": wheel.value as? String ?? ""])
            }
            if let slider = at(app.sliders) {
                guard let position = body["value"] as? Double, (0...1).contains(position) else {
                    throw RunnerError.badRequest("a slider takes a 'value' number from 0 to 1")
                }
                slider.adjust(toNormalizedSliderPosition: CGFloat(position))
                return .json(["ok": true, "value": slider.value as? String ?? ""])
            }
            throw RunnerError.actionFailed("no picker wheel or slider at (\(Int(point.x)), \(Int(point.y)))")

        case ("POST", "/swipe"):
            let body = try request.json()
            let fromX = try number(body, "fromX"), fromY = try number(body, "fromY")
            let toX = try number(body, "toX"), toY = try number(body, "toY")
            let duration = max(body["duration"] as? Double ?? 0.3, 0.05)
            // A drag is a swipe that first holds long enough to pick the thing up (a list row, an icon),
            // then holds at the end so it is dropped there rather than flung.
            let hold = min(max(body["hold"] as? Double ?? 0.05, 0.05), 5)
            let holdAtEnd = min(max(body["holdAtEnd"] as? Double ?? 0, 0), 5)
            let distance = hypot(toX - fromX, toY - fromY)
            coordinate(x: fromX, y: fromY).press(
                forDuration: hold,
                thenDragTo: coordinate(x: toX, y: toY),
                withVelocity: XCUIGestureVelocity(max(distance, 1) / duration),
                thenHoldForDuration: holdAtEnd
            )
            return .json(["ok": true])

        case ("POST", "/pinch"):
            // XCUITest pinches an element, at its center: the smallest zoomable view under the point
            // (a map, a photo, a web page), else the whole app.
            let body = try request.json()
            let scale = try number(body, "scale")
            guard scale > 0 else { throw RunnerError.badRequest("'scale' must be above 0: below 1 zooms out") }
            let point = CGPoint(x: try number(body, "x"), y: try number(body, "y"))
            let app = application(activeAppID())
            let views = [app.maps, app.webViews, app.scrollViews, app.images]
                .flatMap { $0.allElementsBoundByIndex }
                .filter { $0.frame.contains(point) }
            let target = views.min { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height } ?? app
            // Velocity is in scale factor per second, signed like the scale: zoom in fast, out fast.
            target.pinch(withScale: CGFloat(scale), velocity: scale >= 1 ? 2 : -2)
            let frame = target.frame
            return .json(["ok": true, "center": ["x": frame.midX, "y": frame.midY]])

        case ("POST", "/type"):
            let body = try request.json()
            guard let text = body["text"] as? String else { throw RunnerError.badRequest("missing 'text'") }
            guard let target = focusedApp() else {
                throw RunnerError.actionFailed("no text field has keyboard focus; tap one first")
            }
            target.typeText(text)
            return .json(["ok": true])

        case ("POST", "/erase"):
            // The Delete key, as many times as the field holds characters (or `count`). It deletes before the
            // cursor, so text after the cursor stays: the answer says how much is left.
            let body = try request.json()
            guard let target = focusedApp() else {
                throw RunnerError.actionFailed("no text field has keyboard focus; tap one first")
            }
            let field = target.descendants(matching: .any)
                .matching(NSPredicate(format: "hasKeyboardFocus == true")).firstMatch
            let length = { () -> Int in
                let value = field.value as? String ?? ""
                return value == (field.placeholderValue ?? "") ? 0 : value.count  // an empty field shows its placeholder
            }
            let count = body["count"] as? Int ?? length()
            guard count >= 0 else { throw RunnerError.badRequest("'count' cannot be negative") }
            if count > 0 {
                target.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: count))
            }
            return .json(["ok": true, "erased": count, "left": length()])

        case ("POST", "/press"):
            let body = try request.json()
            switch body["button"] as? String {
            case "home":
                XCUIDevice.shared.press(.home)
                currentBundleID = nil
            #if !targetEnvironment(simulator)
            case "volumeUp": XCUIDevice.shared.press(.volumeUp)
            case "volumeDown": XCUIDevice.shared.press(.volumeDown)
            #endif
            default:
                throw RunnerError.badRequest("unknown button; expected home, volumeUp or volumeDown (device only)")
            }
            return .json(["ok": true])

        case ("POST", "/launch"):
            let body = try request.json()
            let bundleID = try string(body, "bundleId")
            // Ready means its event loop is idle; an app may animate for minutes after (Safari's welcome card).
            let app = application(bundleID, waitForAnimations: false)
            if body["relaunch"] as? Bool == true {
                app.launch()
            } else {
                app.activate()
            }
            _ = app.wait(for: .runningForeground, timeout: 5)  // without the animation wait, it may still be coming up
            currentBundleID = bundleID
            return .json(["ok": true, "state": stateName(app.state)])

        case ("POST", "/orientation"):
            let body = try request.json()
            let names: [String: UIDeviceOrientation] = [
                "portrait": .portrait, "portraitUpsideDown": .portraitUpsideDown,
                "landscapeLeft": .landscapeLeft, "landscapeRight": .landscapeRight,
            ]
            let name = try string(body, "orientation")
            guard let orientation = names[name] else {
                throw RunnerError.badRequest("orientation must be one of \(names.keys.sorted().joined(separator: ", "))")
            }
            XCUIDevice.shared.orientation = orientation
            Thread.sleep(forTimeInterval: 0.6)  // the rotation animation
            let now = XCUIDevice.shared.orientation
            return .json(["orientation": orientationName(now), "applied": now == orientation])

        case ("GET", "/location"):
            return .json(locationPayload())

        case ("POST", "/location"):
            let body = try request.json()
            if body["clear"] as? Bool == true {
                XCUIDevice.shared.location = nil
            } else {
                guard let latitude = body["latitude"] as? Double, (-90...90).contains(latitude),
                      let longitude = body["longitude"] as? Double, (-180...180).contains(longitude) else {
                    throw RunnerError.badRequest("'latitude' must be within ±90 and 'longitude' within ±180")
                }
                XCUIDevice.shared.location = XCUILocation(location: CLLocation(latitude: latitude, longitude: longitude))
            }
            return .json(locationPayload())

        case ("GET", "/clipboard"):
            return .json(["text": UIPasteboard.general.string as Any? ?? NSNull()])

        case ("POST", "/clipboard"):
            let body = try request.json()
            UIPasteboard.general.string = try string(body, "text")
            return .json(["ok": true])

        case ("POST", "/terminate"):
            let body = try request.json()
            let bundleID = try string(body, "bundleId")
            application(bundleID).terminate()
            if currentBundleID == bundleID { currentBundleID = nil }
            return .json(["ok": true])

        case ("POST", "/open-url"):
            let body = try request.json()
            guard let url = URL(string: try string(body, "url")) else { throw RunnerError.badRequest("invalid 'url'") }
            XCUIDevice.shared.system.open(url)
            return .json(["ok": true])

        case ("POST", "/known-apps"):
            let body = try request.json()
            guard let ids = body["bundleIds"] as? [String] else { throw RunnerError.badRequest("missing 'bundleIds'") }
            let system: Set<String> = [Self.springboardID, Self.spotlightID]
            knownApps = ids.filter { !system.contains($0) }
            return .json(["ok": true, "count": knownApps.count])

        case ("POST", "/shutdown"):
            shouldStop = true
            return .json(["ok": true])

        default:
            return .error("no route for \(request.method) \(request.path)", status: 404)
        }
    }

    /// What SpringBoard shows. One snapshot of its tree costs about as much as two queries
    /// on it, and this needs four.
    private struct SystemUI {
        var homeScreen = false
        var locked = false
        var alerts: [XCUIElementSnapshot] = []
        /// Picture in Picture videos on screen, at their real position.
        var pictureInPicture: [XCUIElementSnapshot] = []
    }

    private func systemUI() throws -> SystemUI {
        var system = SystemUI()
        let screen = UIScreen.main.bounds
        func visit(_ node: XCUIElementSnapshot) {
            switch node.elementType {
            // Home screen icons are only in the tree while the home screen is visible.
            case .icon:
                system.homeScreen = true
                return
            case .alert:
                system.alerts.append(node)
                return
            // SpringBoard draws each Picture in Picture video in a window identified "PIP-…";
            // one stashed at the edge of the screen is off screen.
            case .window where node.identifier.hasPrefix("PIP-"):
                if node.frame.intersects(screen) { system.pictureInPicture.append(node) }
                return
            default:
                break
            }
            #if !targetEnvironment(simulator)
            // The lock screen shows a padlock with this identifier, whatever the language.
            if node.identifier == "proud-lock" { system.locked = true }
            #endif
            node.children.forEach(visit)
        }
        visit(try application(Self.springboardID).snapshot())
        return system
    }

    private func activeAppID() -> String {
        activeAppID((try? systemUI()) ?? SystemUI())
    }

    /// Which app is in front. XCUITest has no public call for this, so we check Spotlight
    /// (an overlay), the home screen, then the apps in the foreground.
    ///
    /// Several apps can report `runningForeground`: one playing a video in Picture in Picture
    /// stays in that state behind the home screen or another app.
    private func activeAppID(_ system: SystemUI) -> String {
        if isForeground(Self.spotlightID) { return Self.spotlightID }
        if let prompt = Self.promptServices.first(where: isForeground) { return prompt }
        var found: String?
        if !system.homeScreen {
            let current = currentBundleID.flatMap { isForeground($0) ? $0 : nil }
            // Apps opened by tapping an icon, a link or a notification.
            let others = knownApps.filter { $0 != currentBundleID && isForeground($0) }
            // A Picture in Picture app owns a window smaller than the screen (the video); the
            // app really in front does not. Checking `current` costs most, so it is checked
            // only when another app could be in front.
            let otherInFront = others.first { !hasFloatingWindow($0) }
            if let current, otherInFront == nil || !hasFloatingWindow(current) {
                found = current
            } else {
                found = otherInFront ?? current ?? others.first
            }
        }
        currentBundleID = found
        return found ?? Self.springboardID
    }

    /// True if the app has a window smaller than the screen, such as a Picture in Picture video.
    private func hasFloatingWindow(_ bundleID: String) -> Bool {
        // A block predicate: XCTest rejects key paths into `frame`, and reading each window's
        // frame would cost one query per window.
        let smaller = NSPredicate { element, _ in
            guard let frame = (element as? XCUIElementAttributes)?.frame else { return false }
            return !Self.fillsScreen(frame)
        }
        return application(bundleID).windows.matching(smaller).firstMatch.exists
    }

    private func isSmallerThanScreen(_ node: [String: Any]) -> Bool {
        guard node["type"] as? String == "Window", let frame = node["frame"] as? [String: CGFloat] else { return false }
        return !Self.fillsScreen(CGRect(x: 0, y: 0, width: frame["width"] ?? 0, height: frame["height"] ?? 0))
    }

    /// True if the frame covers the whole screen, in portrait or in landscape: `UIScreen` stays in
    /// portrait in the runner, while an app in landscape lays out its windows sideways.
    private static func fillsScreen(_ frame: CGRect) -> Bool {
        let screen = UIScreen.main.bounds.size
        return (frame.width >= screen.width && frame.height >= screen.height)
            || (frame.width >= screen.height && frame.height >= screen.width)
    }

    /// How the app in front lays out the screen. Screenshots always come in the device's native
    /// portrait, while an app in landscape reports its frames in landscape points.
    private struct Layout {
        var size: CGSize
        /// How a screenshot must turn to match the app's frames.
        var orientation: UIImage.Orientation = .up
        var rect: CGRect { CGRect(origin: .zero, size: size) }
    }

    private func layout() -> Layout {
        let portrait = UIScreen.main.bounds.size
        // SpringBoard stays in portrait on an iPhone; only an app turns with the device.
        let app = application(currentBundleID ?? Self.springboardID)
        guard app.state == .runningForeground else { return Layout(size: portrait) }
        let frame = app.frame
        guard frame.width > frame.height else { return Layout(size: portrait) }
        let turn: UIImage.Orientation = XCUIDevice.shared.orientation == .landscapeRight ? .right : .left
        return Layout(size: CGSize(width: portrait.height, height: portrait.width), orientation: turn)
    }

    /// The screenshot as the user sees it, in points at `scale` pixels per point.
    private func render(_ image: UIImage, _ layout: Layout, scale: CGFloat) -> UIImage {
        let turned = image.cgImage.map { UIImage(cgImage: $0, scale: image.scale, orientation: layout.orientation) }
        let format = UIGraphicsImageRendererFormat()
        format.scale = scale
        return UIGraphicsImageRenderer(size: layout.size, format: format).image { _ in
            (turned ?? image).draw(in: layout.rect)
        }
    }

    private func isForeground(_ bundleID: String) -> Bool {
        application(bundleID).state == .runningForeground
    }

    private func activeApp() -> XCUIApplication {
        application(activeAppID())
    }

    /// The app owning keyboard focus. System UI such as Spotlight runs in its own
    /// process, so the current app isn't always the one being typed into.
    private func focusedApp() -> XCUIApplication? {
        let candidates = [activeApp(), application(Self.spotlightID),
                          application(Self.springboardID)]
        let focused = NSPredicate(format: "hasKeyboardFocus == true")
        return candidates.first { app in
            app.state == .runningForeground && app.descendants(matching: .any).matching(focused).firstMatch.exists
        }
    }

    /// Taps a point `{x, y}`, or the element `{label, identifier}` once it is on screen, unless
    /// one of the Picture in Picture `videos` covers it.
    private func runStep(_ step: [String: Any], timeout: Double, videos: [XCUIElementSnapshot]) throws {
        let appID = activeAppID()
        if let x = step["x"] as? Double, let y = step["y"] as? Double {
            coordinate(x: x, y: y, in: appID).tap()
            return
        }
        let label = step["label"] as? String ?? "", identifier = step["identifier"] as? String ?? ""
        guard !label.isEmpty || !identifier.isEmpty else {
            throw RunnerError.badRequest("a step needs x and y, a label or an identifier")
        }
        let wanted = NSPredicate(format: "(%@ == '' OR label == %@) AND (%@ == '' OR identifier == %@)",
                                 label, label, identifier, identifier)
        // A title often repeats a button's label: what can be tapped comes first.
        let tappable = NSCompoundPredicate(andPredicateWithSubpredicates: [
            wanted, NSPredicate(format: "elementType IN %@", Self.tappableTypes.map { $0.rawValue }),
        ])
        let name = label.isEmpty ? "identifier \"\(identifier)\"" : "\"\(label)\""
        // System UI (Picture in Picture controls, alerts) belongs to SpringBoard.
        let appIDs = [appID, Self.springboardID]
        let screen = layout().rect
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            for owner in appIDs {
                let all = application(owner).descendants(matching: .any)
                var matches = all.matching(tappable).allElementsBoundByIndex
                if matches.isEmpty { matches = all.matching(wanted).allElementsBoundByIndex }
                // A sheet comes after the view it covers in the tree, so the last match on screen
                // is the one in front: the date in a picker, not the same date in the page below.
                guard let element = matches.last(where: { screen.contains(center(of: $0.frame)) })
                else { continue }
                let center = center(of: settledFrame(of: element))
                if owner != Self.springboardID, let video = videos.first(where: { $0.frame.contains(center) }) {
                    throw RunnerError.actionFailed("\(name) is under a floating window (\(video.label))")
                }
                // The keyboard lies over the app too: a tap under it would type a key.
                let keyboard = application(owner).keyboards.firstMatch
                if element.elementType != .key, keyboard.exists, keyboard.frame.contains(center) {
                    throw RunnerError.actionFailed("\(name) is under the keyboard")
                }
                coordinate(x: center.x, y: center.y, in: appID).tap()
                return
            }
        } while Date() < deadline
        throw RunnerError.actionFailed("no element \(name) appeared on screen within \(timeout) s")
    }

    /// The frame once the element stops moving: a view that appears is often still sliding into place.
    private func settledFrame(of element: XCUIElement, within limit: TimeInterval = 1) -> CGRect {
        var frame = element.frame
        let deadline = Date().addingTimeInterval(limit)
        while Date() < deadline {
            Thread.sleep(forTimeInterval: 0.1)
            let next = element.frame
            if next == frame { break }
            frame = next
        }
        return frame
    }

    private func center(of frame: CGRect) -> CGPoint {
        CGPoint(x: frame.midX, y: frame.midY)
    }

    /// Screen coordinates in points, from the top-left corner.
    private func coordinate(x: Double, y: Double, in appID: String? = nil) -> XCUICoordinate {
        application(appID ?? activeAppID())
            .coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0))
            .withOffset(CGVector(dx: x, dy: y))
    }

    private func statusBarFrame() -> CGRect {
        let orientation = XCUIDevice.shared.orientation.rawValue
        if let frame = statusBarFrames[orientation] { return frame }
        let statusBar = application(Self.springboardID).statusBars.firstMatch
        guard statusBar.exists else { return .null }  // hidden (full-screen video): ask again later
        statusBarFrames[orientation] = statusBar.frame
        return statusBar.frame
    }

    private func recognizeText(in image: UIImage, layout: Layout, accurate: Bool) throws -> [[String: Any]] {
        guard let cgImage = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = accurate ? .accurate : .fast
        request.automaticallyDetectsLanguage = true
        // Vision turns the image itself, and then reports boxes in the turned image.
        let orientation: CGImagePropertyOrientation = switch layout.orientation {
        case .left: .left
        case .right: .right
        default: .up
        }
        try VNImageRequestHandler(cgImage: cgImage, orientation: orientation).perform([request])
        let screen = layout.size
        return (request.results ?? []).compactMap { observation in
            guard let best = observation.topCandidates(1).first else { return nil }
            // Vision boxes are normalized, with the origin at the bottom left.
            let box = observation.boundingBox
            return [
                "text": best.string,
                "confidence": best.confidence,
                "frame": ["x": box.minX * screen.width, "y": (1 - box.maxY) * screen.height,
                          "width": box.width * screen.width, "height": box.height * screen.height],
            ]
        }
    }

    /// The rows listed by XCUITest's failure for a value that is not on a picker wheel: "Requested adjust
    /// to value 'x' which is not one of the possible values A, B, C for the picker wheel …".
    private static func wheelRows(in issues: [String]) -> [String]? {
        let start = "which is not one of the possible values ", end = " for the picker wheel"
        for issue in issues {
            guard let from = issue.range(of: start), let to = issue.range(of: end, options: .backwards),
                  from.upperBound <= to.lowerBound else { continue }
            return issue[from.upperBound..<to.lowerBound].components(separatedBy: ", ")
        }
        return nil
    }

    private func number(_ body: [String: Any], _ key: String) throws -> Double {
        guard let value = body[key] as? Double else { throw RunnerError.badRequest("missing number '\(key)'") }
        return value
    }

    private func string(_ body: [String: Any], _ key: String) throws -> String {
        guard let value = body[key] as? String, !value.isEmpty else { throw RunnerError.badRequest("missing '\(key)'") }
        return value
    }
}


/// The simulated location, or none: the device then reports its real position.
private func locationPayload() -> [String: Any] {
    guard let location = XCUIDevice.shared.location?.location else { return ["simulated": false] }
    return ["simulated": true, "latitude": location.coordinate.latitude, "longitude": location.coordinate.longitude]
}
