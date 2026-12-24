import Darwin
import Foundation

// MARK: - CLI Entrypoint (`trackpad-solo`)

func printUsage() {
    print("""
    trackpad-solo — Force Touch Haptic Holiday Bell, PVC-Pipe & Drum Kit
    Mute your Mac. Your trackpad plays 12 percussion voices + 6 PVC tubes + a crystalline bell.

    USAGE:
      trackpad-solo play <slug|score.json> [options]
      trackpad-solo list                           List all built-in presets from presets/_manifest.json
      trackpad-solo demo [options]                 Shortcut for presets/carol-of-the-bells.json
      trackpad-solo calibrate [options]            10s gentle glass resonance calibration
      trackpad-solo voices [--glass <path>]        List all 19 voice specs (12 drums + 6 PVC + bell)

    PLAY / DEMO OPTIONS:
      --glass <path>        Glass resonance profile JSON (defaults to glass_profile.json / presets/default_glass_profile.json)
      --preview             Speaker/headphone acoustic software twin (zero haptic motor actuation)
      --render-wav <path>   Offline 44.1 kHz 16-bit mono WAV render (zero haptic motor actuation)
      --external            Target an external Force Touch Magic Trackpad 2+
      --slice-ms <float>    Haptic slice period in ms (4.0..40.0; default: 4 built-in, 16 external)
      --max-amp <float>     Master amplitude ceiling (default: 0.75, hard clamped <= 0.85)
      --slate <seconds>     Camera-ready countdown overlay before t=0 (e.g., --slate 5)
      --sync-clap           Crisp rimshot spike + white visual flash at t=0 for ffmpeg A/V sync
      --no-voice            Skip the 2s deadpan trackpad-voice cold open
      --no-tui              Plain stdout output instead of 24-bit ANSI drum-kit + PVC TUI
      --require-muted       Exit non-zero if macOS speakers are not muted (live haptic mode)

    CALIBRATE OPTIONS:
      --out <path>          Output JSON path (default: glass_profile.json)
      --external            Calibrate an external Magic Trackpad 2+
      --amp <float>         Gentle sweep amplitude (default: 0.35, hard clamped <= 0.55)

    SAFETY:
      Adaptive HID pacing (4 ms built-in SPI / 16 ms external USB-C & Bluetooth default, --slice-ms 4..40),
      max 6 tones/slice, normalized weights <= 1.0, master amp <= 0.85, and a rolling 5.0 s thermal governor
      (warn 0.35, soft duck 0.45..0.55, cool clamp > 0.55).
    """)
}

func failCLI(_ message: String, code: Int32 = 1) -> Never {
    cleanupHardwareAndTerminal()
    FileHandle.standardError.write(Data("\n  trackpad-solo: \(message)\n\n".utf8))
    exit(code)
}

func requireValue(flag: String, args: [String], index: inout Int) -> String {
    guard index + 1 < args.count else {
        failCLI("\(flag) requires a value. See --help.", code: 64)
    }
    index += 1
    return args[index]
}

func printVoices(glassPath: String?) {
    let (profile, source) = loadGlassProfile(at: glassPath)
    let pvcHz = profile.recommendedPvcHz.count == 6 ? profile.recommendedPvcHz : PvcTuningConfig.defaultTubesHz
    let specs = voiceCatalog(pvcHz: pvcHz)

    func pad(_ s: String, _ w: Int) -> String {
        s.padding(toLength: w, withPad: " ", startingAt: 0)
    }
    print("")
    print("  TRACKPAD SOLO — 19 VOICES (12 PERCUSSION + 6 BLUE MAN PVC TUBES + 1 CRYSTALLINE BELL)")
    print("  Glass profile: \(source) (\(profile.deviceModel))")
    print("  ------------------------------------------------------------------------")
    print("  \(pad("VOICE", 12)) \(pad("TYPE", 11)) \(pad("DUR", 6))  \(pad("SPECTRUM", 28))  NOTES")
    print("  ------------------------------------------------------------------------")
    for s in specs {
        let durStr = String(format: "%4.0fms", s.defaultDurationMs)
        print("  \(pad(s.id.rawValue, 12)) \(pad(s.category, 11)) \(durStr)  \(pad(s.pitchSummary, 28))  \(s.description)")
    }
    print("")
    print("  Choke rule: hat_closed immediately chokes any ringing hat_open.")
    print("  Rudiments:  single | flam (-18ms) | drag (-36,-18ms) | double (+32ms) | buzz (4x20ms)")
    print("")
}

func printPresetsList() {
    guard let manifest = loadPresetManifest(), !manifest.presets.isEmpty else {
        failCLI("could not load presets/_manifest.json. Run from the repository root or pass a direct <score.json> path.")
    }

    func pad(_ s: String, _ w: Int) -> String {
        s.padding(toLength: w, withPad: " ", startingAt: 0)
    }

    print("")
    print("  TRACKPAD SOLO — PRESET LIBRARY (\(manifest.presets.count) presets)")
    print("  -----------------------------------------------------------------------------------------------")
    print("  \(pad("SLUG", 22)) \(pad("BPM", 5))  \(pad("STYLE", 32))  DESCRIPTION")
    print("  -----------------------------------------------------------------------------------------------")
    for entry in manifest.presets {
        let bpmStr = entry.bpm.map { String(format: "%3.0f", $0) } ?? "  -"
        let styleStr = entry.style ?? ""
        let descStr = entry.description ?? (entry.title ?? "")
        print("  \(pad(entry.slug, 22)) \(pad(bpmStr, 5))  \(pad(styleStr, 32))  \(descStr)")
    }
    print("")
    print("  Play any preset by short slug:")
    let sampleSlug = manifest.presets.first?.slug ?? "carol-of-the-bells"
    print("    ./trackpad-solo play \(sampleSlug) --external")
    print("    ./trackpad-solo play jingle-bells --external")
    print("    ./trackpad-solo play silver-bells --preview")
    print("")
}

func printRunSummary(
    title: String,
    modeLabel: String,
    telemetry: ThermalTelemetry,
    liveResult: LiveRunResult? = nil,
    wavPath: String? = nil
) {
    print("")
    print("  ──────────────────────────────────────────────────────────────")
    print("  \(title)  [\(modeLabel)]")
    if let wavPath {
        print("  wav output:     \(wavPath)  (44.1 kHz, 16-bit mono)")
    }
    if let live = liveResult {
        let fmt = NumberFormatter()
        fmt.numberStyle = .decimal
        let countStr = fmt.string(from: NSNumber(value: live.actuations)) ?? "\(live.actuations)"
        print("  actuations:     \(countStr)  (speakers used: 0)")
        print(String(
            format: "  hid latency:    avg %.1f ms (max %.1f ms) · slice %.1f ms · actual %.1fs / score %.1fs",
            live.avgActuateMs, live.maxActuateMs, live.effectiveSliceMs,
            live.actualDurationSeconds, live.scoreDurationSeconds
        ))
    }
    print(String(
        format: "  thermal 5s:     peak %.3f / cap %.2f  (ducked %d · clamped %d slices)",
        telemetry.peakRollingLoad, telemetry.hardCap, telemetry.duckedSlices, telemetry.clampedSlices
    ))
    print(String(format: "  amp ceiling:    %.2f  (active %d / %d slices)", telemetry.ampCeiling, telemetry.activeSlices, telemetry.totalSlices))
    print("  ──────────────────────────────────────────────────────────────")
    print("")
}

func handlePlayCommand(defaultScorePath: String?, options: [String]) {
    var scorePath: String? = defaultScorePath
    var glassPath: String? = nil
    var preview = false
    var renderWavPath: String? = nil
    var preferExternal = false
    var cliSliceMs: Double? = nil
    var cliMaxAmp: Double = 0.75
    var slateSeconds: Int = 0
    var syncClap = false
    var includeVoice = true
    var useTui = true
    var requireMuted = false

    var i = 0
    while i < options.count {
        let arg = options[i]
        switch arg {
        case "--glass":
            glassPath = requireValue(flag: arg, args: options, index: &i)
        case "--preview":
            preview = true
        case "--render-wav":
            renderWavPath = requireValue(flag: arg, args: options, index: &i)
        case "--external":
            preferExternal = true
        case "--slice-ms":
            let raw = requireValue(flag: arg, args: options, index: &i)
            guard let val = Double(raw), val >= 4.0 && val <= 40.0 else {
                failCLI("--slice-ms must be a number between 4.0 and 40.0 ms.", code: 64)
            }
            cliSliceMs = val
        case "--max-amp":
            let raw = requireValue(flag: arg, args: options, index: &i)
            guard let val = Double(raw), val > 0.0 else {
                failCLI("--max-amp must be a positive number (e.g. 0.75).", code: 64)
            }
            if val > ThermalGovernor.absoluteAmpCeiling {
                FileHandle.standardError.write(
                    Data(String(format: "  note: --max-amp %.2f clamped to safety ceiling %.2f.\n", val, ThermalGovernor.absoluteAmpCeiling).utf8)
                )
            }
            cliMaxAmp = min(ThermalGovernor.absoluteAmpCeiling, val)
        case "--slate":
            let raw = requireValue(flag: arg, args: options, index: &i)
            guard let val = Int(raw), val >= 0 && val <= 30 else {
                failCLI("--slate must be an integer between 0 and 30 seconds.", code: 64)
            }
            slateSeconds = val
        case "--sync-clap":
            syncClap = true
        case "--no-voice":
            includeVoice = false
        case "--no-tui":
            useTui = false
        case "--require-muted":
            requireMuted = true
        case "-h", "--help":
            printUsage()
            exit(0)
        default:
            if !arg.hasPrefix("-") && scorePath == nil {
                scorePath = arg
            } else {
                failCLI("unknown option \"\(arg)\". See --help.", code: 64)
            }
        }
        i += 1
    }

    guard let requestedScoreArg = scorePath else {
        failCLI("play requires <slug|score.json>. Example: ./trackpad-solo play carol-of-the-bells --external (or run ./trackpad-solo list)", code: 64)
    }
    let resolvedScorePath = resolveScorePath(requestedScoreArg)

    do {
        let score = try loadScore(at: resolvedScorePath)
        let (glassProfile, glassLabel) = loadGlassProfile(at: glassPath)
        let applyGlassRetune = (glassPath != nil) || (glassLabel == "glass_profile.json")

        if let wavOut = renderWavPath {
            let rendered = AcousticTwinRenderer.render(
                score: score,
                glassProfile: glassProfile,
                applyGlassRetune: applyGlassRetune,
                cliMaxAmp: cliMaxAmp,
                includeVoice: includeVoice,
                includeSyncClap: syncClap
            )
            try AcousticTwinRenderer.writeMonoWav16(samples: rendered.samples, to: wavOut)
            printRunSummary(
                title: score.meta.title,
                modeLabel: "WAV RENDER · \(glassLabel)",
                telemetry: rendered.telemetry,
                wavPath: wavOut
            )
            return
        }

        if preview {
            let telemetry = try AcousticTwinRenderer.playPreview(
                score: score,
                glassProfile: glassProfile,
                applyGlassRetune: applyGlassRetune,
                cliMaxAmp: cliMaxAmp,
                includeVoice: includeVoice,
                slateSeconds: slateSeconds,
                syncClap: syncClap,
                useTui: useTui
            )
            printRunSummary(
                title: score.meta.title,
                modeLabel: "AUDIO PREVIEW · \(glassLabel)",
                telemetry: telemetry
            )
            return
        }

        let result = try runLiveHapticSolo(
            score: score,
            glassProfile: glassProfile,
            applyGlassRetune: applyGlassRetune,
            preferExternal: preferExternal,
            cliMaxAmp: cliMaxAmp,
            cliSliceMs: cliSliceMs,
            includeVoice: includeVoice,
            slateSeconds: slateSeconds,
            syncClap: syncClap,
            requireMuted: requireMuted,
            useTui: useTui
        )
        printRunSummary(
            title: score.meta.title,
            modeLabel: result.isBuiltIn ? "LIVE HAPTIC (BUILT-IN)" : "LIVE HAPTIC (EXTERNAL)",
            telemetry: result.telemetry,
            liveResult: result
        )
    } catch {
        failCLI(error.localizedDescription)
    }
}

func handleCalibrateCommand(options: [String]) {
    var outPath = "glass_profile.json"
    var preferExternal = false
    var amp = 0.35

    var i = 0
    while i < options.count {
        let arg = options[i]
        switch arg {
        case "--out":
            outPath = requireValue(flag: arg, args: options, index: &i)
        case "--external":
            preferExternal = true
        case "--amp":
            let raw = requireValue(flag: arg, args: options, index: &i)
            guard let val = Double(raw), val > 0.0 else {
                failCLI("--amp must be a positive number (default 0.35).", code: 64)
            }
            amp = val
        case "-h", "--help":
            printUsage()
            exit(0)
        default:
            failCLI("unknown option \"\(arg)\" for calibrate. See --help.", code: 64)
        }
        i += 1
    }

    do {
        _ = try GlassCalibrator.run(outPath: outPath, preferExternal: preferExternal, rawAmp: amp)
    } catch {
        failCLI(error.localizedDescription)
    }
}

// MARK: - Top-Level Main Execution

installGlobalSignalHandlers()

let cliArgs = Array(CommandLine.arguments.dropFirst())
if cliArgs.isEmpty || cliArgs[0] == "-h" || cliArgs[0] == "--help" {
    printUsage()
    exit(0)
}

let subcommand = cliArgs[0]
let subArgs = Array(cliArgs.dropFirst())

switch subcommand {
case "play":
    handlePlayCommand(defaultScorePath: nil, options: subArgs)

case "list":
    for arg in subArgs {
        if arg == "-h" || arg == "--help" {
            printUsage()
            exit(0)
        } else {
            failCLI("unknown option \"\(arg)\" for list. See --help.", code: 64)
        }
    }
    printPresetsList()

case "demo":
    let defaultDemo = resolveRepoRelativePath("presets/carol-of-the-bells.json")
    handlePlayCommand(defaultScorePath: defaultDemo, options: subArgs)

case "calibrate":
    handleCalibrateCommand(options: subArgs)

case "voices":
    var glassPath: String? = nil
    var i = 0
    while i < subArgs.count {
        if subArgs[i] == "--glass" {
            glassPath = requireValue(flag: "--glass", args: subArgs, index: &i)
        } else if subArgs[i] == "-h" || subArgs[i] == "--help" {
            printUsage()
            exit(0)
        } else {
            failCLI("unknown option \"\(subArgs[i])\" for voices.", code: 64)
        }
        i += 1
    }
    printVoices(glassPath: glassPath)

default:
    failCLI("unknown subcommand \"\(subcommand)\". Try play, list, demo, calibrate, voices, or --help.", code: 64)
}
