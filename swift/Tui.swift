import Darwin
import Dispatch
import Foundation

// MARK: - Live Shared Performance State for TUI

enum PlaybackMode: String {
    case haptic = "LIVE HAPTIC"
    case preview = "AUDIO PREVIEW"
}

struct PerformanceSnapshot {
    var mode: PlaybackMode = .haptic
    var title: String = ""
    var style: String = ""
    var bpm: Double = 120.0
    var totalBars: Int = 16
    var currentBar: Int = 1
    var currentBeat: Int = 1
    var currentSixteenth: Int = 0
    var sectionLabel: String = "READY"
    var sectionType: String = "intro"
    var sectionFeel: String = ""
    var sectionEnergy: Int = 1
    var directorNotes: String = ""
    var voiceCaption: String = ""
    var voiceActive: Bool = false

    // Slate & sync clap overlay
    var slateRemaining: Int = 0
    var syncClapFlashUntil: Double = -9.0

    // Hardware & thermal telemetry
    var speakersMuted: Bool? = nil
    var externalTrackpad: Bool = false
    var activeHz: Double = 0.0
    var activeLevel: Double = 0.0
    var lastActuationAt: Double = -9.0
    var actuations: Int = 0
    var rollingThermal: Double = 0.0
    var thermalHardCap: Double = 0.55
    var thermalStatus: ThermalStatus = .cool

    // Tuned PVC frequencies (6 tubes) & latest crystalline bell frequency
    var pvcHz: [Double] = PvcTuningConfig.defaultTubesHz
    var lastBellHz: Double = 880.0

    // Per-voice last trigger time & velocity for glow decay
    var lastHitTime: [VoiceID: Double] = [:]
    var lastHitVel: [VoiceID: Double] = [:]

    var elapsed: Double = 0.0
    var totalDuration: Double = 0.0
}

final class LiveStateStore {
    private let lock = NSLock()
    private var state = PerformanceSnapshot()

    func update(_ body: (inout PerformanceSnapshot) -> Void) {
        lock.lock()
        body(&state)
        lock.unlock()
    }

    func snapshot() -> PerformanceSnapshot {
        lock.lock()
        defer { lock.unlock() }
        return state
    }
}

// MARK: - 24-Bit ANSI Canvas & Drum-Kit + Blue Man Group PVC TUI

private struct RGB: Equatable {
    let r: UInt8
    let g: UInt8
    let b: UInt8

    var fgSeq: String { "\u{1B}[38;2;\(r);\(g);\(b)m" }
    var bgSeq: String { "\u{1B}[48;2;\(r);\(g);\(b)m" }

    static func lerp(_ a: RGB, _ b: RGB, _ t: Double) -> RGB {
        let u = min(1.0, max(0.0, t))
        func chan(_ c0: UInt8, _ c1: UInt8) -> UInt8 {
            let v = (Double(c0) + Double(Int(c1) - Int(c0)) * u).rounded()
            return UInt8(min(255.0, max(0.0, v)))
        }
        return RGB(r: chan(a.r, b.r), g: chan(a.g, b.g), b: chan(a.b, b.b))
    }

    static let bg      = RGB(r: 10, g: 12, b: 18)
    static let panel   = RGB(r: 18, g: 22, b: 32)
    static let border  = RGB(r: 52, g: 64, b: 86)
    static let dim     = RGB(r: 112, g: 128, b: 152)
    static let text    = RGB(r: 228, g: 234, b: 244)
    static let white   = RGB(r: 255, g: 255, b: 255)
    static let black   = RGB(r: 8, g: 10, b: 14)

    static let green   = RGB(r: 16, g: 205, b: 128)
    static let red     = RGB(r: 239, g: 68, b: 68)
    static let amber   = RGB(r: 245, g: 180, b: 36)
    static let orange  = RGB(r: 249, g: 115, b: 22)
    static let cyan    = RGB(r: 34, g: 211, b: 238)
    static let blueMan = RGB(r: 0, g: 122, b: 255)
    static let violet  = RGB(r: 168, g: 85, b: 247)
    static let magenta = RGB(r: 236, g: 72, b: 153)
}

private struct TuiCell: Equatable {
    var ch: Character = " "
    var fg: RGB = .text
    var bg: RGB = .bg
    var bold: Bool = false
}

private final class TuiCanvas {
    let w: Int = 84
    let h: Int = 26
    var cells: [TuiCell]
    var shown: [TuiCell]?

    init() {
        self.cells = [TuiCell](repeating: TuiCell(), count: 84 * 26)
    }

    func clear(bg: RGB = .bg) {
        let blank = TuiCell(ch: " ", fg: .text, bg: bg, bold: false)
        for i in cells.indices { cells[i] = blank }
    }

    func put(_ x: Int, _ y: Int, _ ch: Character, fg: RGB = .text, bg: RGB = .bg, bold: Bool = false) {
        guard x >= 0, y >= 0, x < w, y < h else { return }
        cells[y * w + x] = TuiCell(ch: ch, fg: fg, bg: bg, bold: bold)
    }

    func text(_ x: Int, _ y: Int, _ str: String, fg: RGB = .text, bg: RGB = .bg, bold: Bool = false) {
        var cx = x
        for ch in str {
            if cx >= w { break }
            if cx >= 0 { put(cx, y, ch, fg: fg, bg: bg, bold: bold) }
            cx += 1
        }
    }

    func centered(_ y: Int, _ str: String, fg: RGB = .text, bg: RGB = .bg, bold: Bool = false) {
        text((w - str.count) / 2, y, str, fg: fg, bg: bg, bold: bold)
    }

    func fillRect(x: Int, y: Int, w rw: Int, h rh: Int, bg: RGB) {
        for yy in y..<(y + rh) {
            for xx in x..<(x + rw) {
                put(xx, yy, " ", fg: .text, bg: bg, bold: false)
            }
        }
    }

    func box(x: Int, y: Int, w rw: Int, h rh: Int, border: RGB, fill: RGB) {
        for yy in y..<(y + rh) {
            for xx in x..<(x + rw) {
                let top = yy == y, bot = yy == y + rh - 1
                let left = xx == x, right = xx == x + rw - 1
                if top && left { put(xx, yy, "┌", fg: border, bg: fill) }
                else if top && right { put(xx, yy, "┐", fg: border, bg: fill) }
                else if bot && left { put(xx, yy, "└", fg: border, bg: fill) }
                else if bot && right { put(xx, yy, "┘", fg: border, bg: fill) }
                else if top || bot { put(xx, yy, "─", fg: border, bg: fill) }
                else if left || right { put(xx, yy, "│", fg: border, bg: fill) }
                else { put(xx, yy, " ", fg: .text, bg: fill) }
            }
        }
    }

    func diffString(originX: Int, originY: Int) -> String {
        var out = ""
        var pen: TuiCell? = nil
        var writeCursor = -1
        for i in 0..<(w * h) {
            let c = cells[i]
            if let shown, shown[i] == c { continue }
            if writeCursor != i {
                out += "\u{1B}[\(originY + i / w + 1);\(originX + i % w + 1)H"
            }
            if pen?.bold != c.bold { out += c.bold ? "\u{1B}[1m" : "\u{1B}[22m" }
            if pen?.fg != c.fg { out += c.fg.fgSeq }
            if pen?.bg != c.bg { out += c.bg.bgSeq }
            out.append(c.ch)
            pen = c
            writeCursor = (i % w == w - 1) ? -1 : i + 1
        }
        shown = cells
        return out.isEmpty ? "" : out + "\u{1B}[0m"
    }
}

final class DrumTUI {
    private let store: LiveStateStore
    private let clock: HighResClock
    private var running = false
    private var terminalActive = false
    private var savedTermios = termios()
    private var outFD: Int32 = STDOUT_FILENO
    private var savedOut: Int32 = -1
    private var savedErr: Int32 = -1
    private var lastMutePoll: Double = -9.0
    private var renderDone: DispatchSemaphore? = nil

    init(store: LiveStateStore, clock: HighResClock) {
        self.store = store
        self.clock = clock
    }

    static var isInteractiveTerminal: Bool {
        isatty(STDOUT_FILENO) == 1 && isatty(STDIN_FILENO) == 1
    }

    func start() {
        guard !terminalActive else { return }
        takeTerminal()
        gTerminalRestoreFn = { [weak self] in self?.restoreTerminal() }
        running = true
        let sem = DispatchSemaphore(value: 0)
        renderDone = sem
        startKeyThread()
        startRenderThread(doneSignal: sem)
    }

    func stop() {
        running = false
        if let sem = renderDone {
            _ = sem.wait(timeout: .now() + .milliseconds(250))
            renderDone = nil
        }
        restoreTerminal()
        gTerminalRestoreFn = nil
    }

    private func writeRaw(_ s: String) {
        let bytes = Array(s.utf8)
        bytes.withUnsafeBytes { buf in
            guard let base = buf.baseAddress else { return }
            var off = 0
            while off < bytes.count {
                let n = Darwin.write(outFD, base + off, bytes.count - off)
                if n <= 0 { break }
                off += n
            }
        }
    }

    private func terminalSize() -> (w: Int, h: Int) {
        var ws = winsize()
        if ioctl(outFD, TIOCGWINSZ, &ws) == 0, ws.ws_col > 0 {
            return (Int(ws.ws_col), Int(ws.ws_row))
        }
        return (84, 26)
    }

    private func fillBackground(_ size: (w: Int, h: Int)) -> String {
        let row = String(repeating: " ", count: size.w)
        var s = "\u{1B}[0m" + RGB.bg.bgSeq + "\u{1B}[2J"
        for y in 0..<size.h {
            s += "\u{1B}[\(y + 1);1H" + row
        }
        return s
    }

    private func takeTerminal() {
        terminalActive = true
        fflush(stdout); fflush(stderr)
        savedOut = dup(STDOUT_FILENO)
        savedErr = dup(STDERR_FILENO)
        outFD = savedOut
        let nullFD = open("/dev/null", O_WRONLY)
        if nullFD >= 0 {
            dup2(nullFD, STDOUT_FILENO)
            dup2(nullFD, STDERR_FILENO)
            close(nullFD)
        }
        tcgetattr(STDIN_FILENO, &savedTermios)
        var raw = savedTermios
        raw.c_lflag &= ~tcflag_t(ICANON | ECHO)
        tcsetattr(STDIN_FILENO, TCSANOW, &raw)
        let sz = terminalSize()
        writeRaw("\u{1B}[?1049h\u{1B}[?25l" + fillBackground(sz))
    }

    func restoreTerminal() {
        guard terminalActive else { return }
        terminalActive = false
        writeRaw("\u{1B}[0m\u{1B}[2J\u{1B}[?25h\u{1B}[?1049l")
        if savedOut >= 0 {
            fflush(stdout); fflush(stderr)
            dup2(savedOut, STDOUT_FILENO)
            dup2(savedErr, STDERR_FILENO)
            close(savedOut); close(savedErr)
            savedOut = -1; savedErr = -1
            outFD = STDOUT_FILENO
        }
        tcsetattr(STDIN_FILENO, TCSANOW, &savedTermios)
    }

    private func startKeyThread() {
        let th = Thread {
            var ch: UInt8 = 0
            while !gStopRequested && self.running {
                var pfd = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
                if poll(&pfd, 1, 50) > 0, read(STDIN_FILENO, &ch, 1) == 1 {
                    if ch == UInt8(ascii: "q") || ch == UInt8(ascii: "Q") || ch == 27 || ch == 3 {
                        gStopRequested = true
                    }
                }
            }
        }
        th.start()
    }

    private func startRenderThread(doneSignal: DispatchSemaphore) {
        let th = Thread {
            defer { doneSignal.signal() }
            let canvas = TuiCanvas()
            var lastSize = (w: 0, h: 0)
            let fps = 30.0
            let period = 1.0 / fps
            var nextTick = self.clock.nowSeconds()

            while self.running && !gStopRequested {
                let now = self.clock.nowSeconds()
                if now - self.lastMutePoll > 0.45 {
                    self.lastMutePoll = now
                    let m = speakersMuted()
                    self.store.update { $0.speakersMuted = m }
                }

                let snap = self.store.snapshot()
                let sz = self.terminalSize()
                var prefix = ""
                if sz != lastSize {
                    prefix = self.fillBackground(sz)
                    lastSize = sz
                    canvas.shown = nil
                }

                self.render(canvas: canvas, snap: snap, now: now)
                let ox = max(0, (sz.w - canvas.w) / 2)
                let oy = max(0, (sz.h - canvas.h) / 2)
                let delta = prefix + canvas.diffString(originX: ox, originY: oy)
                if !delta.isEmpty { self.writeRaw(delta) }

                nextTick += period
                let wait = nextTick - self.clock.nowSeconds()
                if wait > 0 { usleep(useconds_t(wait * 1e6)) } else { nextTick = self.clock.nowSeconds() }
            }
        }
        th.qualityOfService = .userInitiated
        th.start()
    }

    private func render(canvas cv: TuiCanvas, snap s: PerformanceSnapshot, now t: Double) {
        // Sync clap full-bright visual flash for ffmpeg A/V alignment!
        if t < s.syncClapFlashUntil {
            cv.clear(bg: .white)
            cv.centered(11, "████████████████████████████████████████████████████████████", fg: .black, bg: .white, bold: true)
            cv.centered(12, "                  SYNC CLAP  ·  T = 0.000s                  ", fg: .white, bg: .black, bold: true)
            cv.centered(13, "████████████████████████████████████████████████████████████", fg: .black, bg: .white, bold: true)
            return
        }

        cv.clear(bg: .bg)

        // Header bar
        cv.fillRect(x: 0, y: 0, w: cv.w, h: 1, bg: .panel)
        let titleText = " TRACKPAD SOLO · \(s.title.prefix(32))"
        cv.text(1, 0, titleText, fg: .white, bg: .panel, bold: true)

        // Mute proof badge (top right)
        let badge: (String, RGB, RGB) = {
            if s.mode == .preview {
                return (" PREVIEW · AUDIO TWIN ", .black, .cyan)
            }
            if s.speakersMuted == true {
                return (" SPEAKERS MUTED · 0 AUDIO ", .black, .green)
            }
            let blink = Int(t * 3.0) % 2 == 0
            return (" ! SPEAKERS ON · MUTE MAC ! ", blink ? .white : .black, blink ? .red : .amber)
        }()
        cv.text(cv.w - badge.0.count - 1, 0, badge.0, fg: badge.1, bg: badge.2, bold: true)

        // Camera slate countdown overlay
        if s.slateRemaining > 0 {
            drawSlate(cv, snap: s, now: t)
            return
        }

        // Act / Section & Bar strip (rows 2..4)
        cv.box(x: 1, y: 1, w: 82, h: 4, border: .border, fill: .panel)
        let actBadge = " \(s.sectionType.uppercased()) "
        let actBg: RGB = s.sectionType == "climax" ? .magenta : (s.sectionType == "pvc_theme" ? .blueMan : (s.sectionType == "breakdown" ? .dim : .cyan))
        cv.text(3, 2, actBadge, fg: .black, bg: actBg, bold: true)
        cv.text(3 + actBadge.count + 1, 2, String(s.sectionLabel.prefix(30)), fg: .white, bg: .panel, bold: true)

        let energyDots = String(repeating: "●", count: max(0, min(5, s.sectionEnergy)))
            + String(repeating: "○", count: max(0, 5 - max(0, min(5, s.sectionEnergy))))
        let barInfo = String(
            format: "BAR %02d/%02d · %d.%d · %.0f BPM · E:",
            s.currentBar, s.totalBars, s.currentBeat, (s.currentSixteenth % 4) + 1, s.bpm
        ) + energyDots
        cv.text(82 - barInfo.count, 2, barInfo, fg: .cyan, bg: .panel, bold: true)

        let notesLine: String
        if s.voiceActive && !s.voiceCaption.isEmpty {
            notesLine = "TRACKPAD VOICE: \"\(s.voiceCaption)\""
            cv.text(3, 3, String(notesLine.prefix(78)), fg: .amber, bg: .panel, bold: true)
        } else {
            notesLine = s.directorNotes.isEmpty ? s.style : "DIRECTOR: \(s.directorNotes)"
            cv.text(3, 3, String(notesLine.prefix(78)), fg: .dim, bg: .panel, bold: false)
        }

        // LEFT HALF (x=1..44, y=6..19): 12-Pad Percussion Kit
        cv.box(x: 1, y: 6, w: 44, h: 14, border: .border, fill: .bg)
        cv.text(3, 6, " PERCUSSION KIT (12) ", fg: .text, bg: .bg, bold: true)

        let kitGrid: [[(VoiceID, RGB)]] = [
            [(.crash, .amber), (.hatClosed, .cyan), (.hatOpen, .cyan), (.cowbell, .amber)],
            [(.snare, .white), (.rimshot, .orange), (.tomHigh, .violet), (.tomMid, .violet)],
            [(.kick, .red), (.subKick, .magenta), (.tomFloor, .violet), (.clap, .amber)],
        ]
        for (rowIdx, row) in kitGrid.enumerated() {
            for (colIdx, item) in row.enumerated() {
                let px = 3 + colIdx * 10
                let py = 8 + rowIdx * 4
                let (voice, baseColor) = item
                let age = t - (s.lastHitTime[voice] ?? -9.0)
                let vel = s.lastHitVel[voice] ?? 0.0
                let glow = age >= 0 && age < 0.22 ? max(0.0, (1.0 - age / 0.22)) * max(0.35, vel) : 0.0
                let fillColor = RGB.lerp(.panel, baseColor, glow * 0.92)
                let borderColor: RGB = glow > 0.15 ? .white : .border
                let labelColor: RGB = glow > 0.45 ? .black : (glow > 0.1 ? .white : .dim)

                cv.box(x: px, y: py, w: 9, h: 3, border: borderColor, fill: fillColor)
                let lbl = voice.shortLabel
                cv.text(px + (9 - lbl.count) / 2, py + 1, lbl, fg: labelColor, bg: fillColor, bold: glow > 0.15)
            }
        }

        // RIGHT HALF (x=46..82, y=6..19): Blue Man Group 6-Pipe PVC Rack + Tubular Bell
        cv.box(x: 46, y: 6, w: 37, h: 14, border: .blueMan, fill: .bg)
        cv.text(48, 6, " PVC PIPES (6) + BELL ", fg: .cyan, bg: .bg, bold: true)

        // Gleaming golden/ice BELL chime pad tucked in open sky above shorter pipes T4..T6
        let bellAge = t - (s.lastHitTime[.bell] ?? -9.0)
        let bellVel = s.lastHitVel[.bell] ?? 0.0
        let bellGlow = bellAge >= 0 && bellAge < 0.32 ? max(0.0, 1.0 - bellAge / 0.32) * max(0.45, bellVel) : 0.0
        let bellFill: RGB = bellGlow > 0.60
            ? RGB.lerp(.amber, .white, (bellGlow - 0.60) / 0.40)
            : RGB.lerp(.panel, .amber, bellGlow / 0.60)
        let bellBorder: RGB = bellGlow > 0.20 ? .white : .amber
        let bellFg: RGB = bellGlow > 0.35 ? .black : (bellGlow > 0.08 ? .white : .amber)
        cv.box(x: 65, y: 7, w: 16, h: 3, border: bellBorder, fill: bellFill)
        let bellText = bellGlow > 0.05
            ? String(format: "★ BELL %4.0fHz", s.lastBellHz)
            : "  ★  BELL   "
        cv.text(66, 8, String(bellText.prefix(14)), fg: bellFg, bg: bellFill, bold: bellGlow > 0.15)

        let pvcVoices = VoiceID.pvcVoices
        let pipeHeights = [9, 8, 7, 6, 5, 4] // Low tube longest -> high tube shortest!
        let floorY = 17
        for i in 0..<6 {
            let v = pvcVoices[i]
            let age = t - (s.lastHitTime[v] ?? -9.0)
            let vel = s.lastHitVel[v] ?? 0.0
            let glow = age >= 0 && age < 0.28 ? max(0.0, 1.0 - age / 0.28) * max(0.40, vel) : 0.0

            let pipeX = 49 + i * 5
            let h = pipeHeights[i]
            let topY = floorY - h
            let pipeColor = RGB.lerp(RGB(r: 18, g: 48, b: 92), .cyan, glow)
            let capColor: RGB = glow > 0.25 ? .white : .blueMan

            // Top rim of PVC pipe (where mallet hits!)
            cv.text(pipeX, topY, "╔══╗", fg: capColor, bg: .bg, bold: glow > 0.15)
            for yy in (topY + 1)..<floorY {
                let fillChar: String = glow > 0.55 ? "║██║" : (glow > 0.20 ? "║▓▓║" : "║░░║")
                cv.text(pipeX, yy, fillChar, fg: pipeColor, bg: .bg, bold: glow > 0.25)
            }
            // Frequency label under each tube
            let hzVal = i < s.pvcHz.count ? s.pvcHz[i] : PvcTuningConfig.defaultTubesHz[i]
            cv.text(pipeX, floorY, String(format: "%4.0f", hzVal), fg: glow > 0.2 ? .white : .dim, bg: .bg, bold: glow > 0.2)
            cv.text(pipeX, floorY + 1, " T\(i + 1) ", fg: glow > 0.2 ? .cyan : .border, bg: .bg, bold: glow > 0.2)
        }

        // BOTTOM TELEMETRY & THERMAL GOVERNOR BAR (rows 20..24)
        cv.box(x: 1, y: 20, w: 82, h: 4, border: .border, fill: .panel)

        // Thermal bar (left side)
        let thermColor: RGB = {
            switch s.thermalStatus {
            case .cool:    return .green
            case .warm:    return .amber
            case .ducking: return .orange
            case .clamped: return .red
            }
        }()
        let barW = 24
        let thermFrac = min(1.0, max(0.0, s.rollingThermal / max(0.01, s.thermalHardCap)))
        let filled = Int((thermFrac * Double(barW)).rounded())
        let thermBar = String(repeating: "█", count: filled) + String(repeating: "░", count: max(0, barW - filled))

        cv.text(3, 21, "THERMAL 5s ", fg: .dim, bg: .panel, bold: true)
        cv.text(14, 21, thermBar, fg: thermColor, bg: .panel, bold: true)
        cv.text(
            39, 21,
            String(format: " %.2f/%.2f [", s.rollingThermal, s.thermalHardCap) + s.thermalStatus.rawValue + "]",
            fg: thermColor, bg: .panel, bold: true
        )

        // Live Motor Hz + Actuations (right side)
        let motorActive = t - s.lastActuationAt < 0.08
        let motorStr = motorActive ? String(format: "MOTOR %4.0f Hz · LVL %2.0f%%", s.activeHz, s.activeLevel * 100.0) : "MOTOR IDLE"
        cv.text(81 - motorStr.count, 21, motorStr, fg: motorActive ? .white : .dim, bg: .panel, bold: motorActive)

        // Progress bar + footer hints
        let progFrac = s.totalDuration > 0 ? min(1.0, max(0.0, s.elapsed / s.totalDuration)) : 0.0
        let progW = 34
        let progFill = Int((progFrac * Double(progW)).rounded())
        let progStr = String(repeating: "━", count: progFill) + String(repeating: "─", count: max(0, progW - progFill))
        cv.text(3, 22, String(format: "%04.1fs/%04.1fs ", s.elapsed, s.totalDuration), fg: .text, bg: .panel)
        cv.text(16, 22, progStr, fg: .blueMan, bg: .panel, bold: true)
        let actStr = "ACTUATIONS \(s.actuations) · q quit"
        cv.text(81 - actStr.count, 22, actStr, fg: .dim, bg: .panel)
    }

    private func drawSlate(_ cv: TuiCanvas, snap s: PerformanceSnapshot, now t: Double) {
        let digits: [Int: [String]] = [
            5: [" ██████ ", " ██     ", " █████  ", "     ██ ", " █████  "],
            4: [" ██  ██ ", " ██  ██ ", " ██████ ", "     ██ ", "     ██ "],
            3: [" █████  ", "     ██ ", "  ████  ", "     ██ ", " █████  "],
            2: [" █████  ", "     ██ ", "  ████  ", " ██     ", " ██████ "],
            1: ["   ██   ", "  ███   ", "   ██   ", "   ██   ", " ██████ "],
        ]
        cv.box(x: 8, y: 3, w: 68, h: 19, border: .cyan, fill: .panel)
        cv.centered(5, "CAMERA SLATE  ·  GET READY TO ROLL", fg: .cyan, bg: .panel, bold: true)
        let art = digits[s.slateRemaining] ?? ["   \(s.slateRemaining)   "]
        for (i, line) in art.enumerated() {
            cv.centered(8 + i, line, fg: .white, bg: .panel, bold: true)
        }
        cv.centered(15, "HARD DESK  ·  HANDS OFF TRACKPAD  ·  CLOSE MIC", fg: .amber, bg: .panel, bold: true)
        let muteLine: String = {
            if s.mode == .preview { return "MODE: SPEAKER / HEADPHONE AUDIO TWIN (--preview)" }
            if s.speakersMuted == true { return "PROOF OK: MAC SPEAKERS MUTED (TRACKPAD MOTOR ONLY)" }
            return Int(t * 3) % 2 == 0 ? "WARNING: SPEAKERS ARE NOT MUTED!" : "MUTE SYSTEM VOLUME NOW FOR PROOF!"
        }()
        let muteColor: RGB = (s.mode == .preview || s.speakersMuted == true) ? .green : .red
        cv.centered(17, muteLine, fg: muteColor, bg: .panel, bold: true)
        cv.centered(19, "press q or Ctrl-C to abort", fg: .dim, bg: .panel)
    }
}
