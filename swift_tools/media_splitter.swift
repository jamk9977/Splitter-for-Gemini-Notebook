import Foundation
import AVFoundation

struct MediaPartInfo: Codable {
    let filename: String
    let path: String
    let sizeBytes: Int64
    let startSeconds: Double
    let endSeconds: Double
    let durationSeconds: Double
}

struct MediaSplitResult: Codable {
    let totalDurationSeconds: Double
    let originalSizeBytes: Int64
    let parts: [MediaPartInfo]
    let warnings: [String]
}

func formatTimeShort(_ seconds: Double) -> String {
    let total = Int(max(0, seconds))
    let h = total / 3600
    let m = (total % 3600) / 60
    let s = total % 60
    if h > 0 {
        return String(format: "%dh%02dm%02ds", h, m, s)
    }
    return String(format: "%dm%02ds", m, s)
}

func printJSON<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted]
    if let data = try? encoder.encode(value), let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

func exportSegment(asset: AVURLAsset, startSec: Double, endSec: Double, outURL: URL) throws -> Int64 {
    if FileManager.default.fileExists(atPath: outURL.path) {
        try FileManager.default.removeItem(at: outURL)
    }
    guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetAppleM4A) else {
        throw NSError(domain: "MediaSplitter", code: 1, userInfo: [NSLocalizedDescriptionKey: "Failed to create AVAssetExportSession (AppleM4A)."])
    }
    let startTime = CMTime(seconds: startSec, preferredTimescale: 600)
    let durationTime = CMTime(seconds: max(0.1, endSec - startSec), preferredTimescale: 600)
    session.timeRange = CMTimeRange(start: startTime, duration: durationTime)
    session.outputURL = outURL
    session.outputFileType = .m4a
    session.shouldOptimizeForNetworkUse = true

    let semaphore = DispatchSemaphore(value: 0)
    session.exportAsynchronously {
        semaphore.signal()
    }
    semaphore.wait()

    if session.status != .completed {
        let msg = session.error?.localizedDescription ?? "Unknown export error (status \(session.status.rawValue))"
        throw NSError(domain: "MediaSplitter", code: 2, userInfo: [NSLocalizedDescriptionKey: msg])
    }
    let attrs = try FileManager.default.attributesOfItem(atPath: outURL.path)
    return (attrs[.size] as? NSNumber)?.int64Value ?? 0
}

func run() throws {
    let args = CommandLine.arguments
    guard args.count >= 6 else {
        fputs("Usage: media_splitter split <input_media> <output_dir> <base_name> <max_bytes>\n", stderr)
        exit(1)
    }
    let mode = args[1]
    guard mode == "split" else {
        fputs("Unsupported mode: \(mode)\n", stderr)
        exit(1)
    }

    let inputPath = args[2]
    let outputDir = URL(fileURLWithPath: args[3], isDirectory: true)
    let baseName = args[4]
    let maxBytes = Int64(args[5]) ?? (180 * 1024 * 1024)

    let inputURL = URL(fileURLWithPath: inputPath)
    let attrs = try FileManager.default.attributesOfItem(atPath: inputPath)
    let origSize = (attrs[.size] as? NSNumber)?.int64Value ?? 0

    try FileManager.default.createDirectory(at: outputDir, withIntermediateDirectories: true)

    let asset = AVURLAsset(url: inputURL)
    let totalDuration = CMTimeGetSeconds(asset.duration)
    guard totalDuration.isFinite && totalDuration > 0 else {
        throw NSError(domain: "MediaSplitter", code: 3, userInfo: [NSLocalizedDescriptionKey: "音声または動画の長さを読み取れませんでした。対応していないコーデックの可能性があります。"])
    }

    // AppleM4A preset exports ~128-256 kbps AAC (at most ~32 KB/s).
    // Start conservatively using ~256 kbps (32 KB/s) or ~3.5 hours max per chunk, then verify actual output size and shrink if needed.
    let estimatedBytesPerSec: Double = 32_000.0
    var chunkDuration = max(30.0, Double(maxBytes) * 0.85 / estimatedBytesPerSec)
    // Cap initial chunk at 6 hours so progress is reasonable
    chunkDuration = min(chunkDuration, 6.0 * 3600.0)

    var parts: [MediaPartInfo] = []
    var warnings: [String] = []
    var cursor: Double = 0.0
    var partIdx = 1

    while cursor < totalDuration - 0.1 {
        var endSec = min(totalDuration, cursor + chunkDuration)
        var outFilename = String(format: "%@_part%03d_%@-%@.m4a", baseName, partIdx, formatTimeShort(cursor), formatTimeShort(endSec))
        var outURL = outputDir.appendingPathComponent(outFilename)
        var size = try exportSegment(asset: asset, startSec: cursor, endSec: endSec, outURL: outURL)

        // If somehow exported chunk exceeds maxBytes, shrink proportionally and re-export
        var retries = 0
        while size > maxBytes && (endSec - cursor) > 10.0 && retries < 4 {
            try? FileManager.default.removeItem(at: outURL)
            let ratio = Double(maxBytes) * 0.9 / Double(max(1, size))
            let newDur = max(10.0, (endSec - cursor) * ratio)
            chunkDuration = newDur
            endSec = min(totalDuration, cursor + newDur)
            outFilename = String(format: "%@_part%03d_%@-%@.m4a", baseName, partIdx, formatTimeShort(cursor), formatTimeShort(endSec))
            outURL = outputDir.appendingPathComponent(outFilename)
            size = try exportSegment(asset: asset, startSec: cursor, endSec: endSec, outURL: outURL)
            retries += 1
        }

        if size > maxBytes {
            warnings.append("\(outFilename) が指定サイズを超えています (\(String(format: "%.1f", Double(size) / 1048576.0)) MB)。")
        }

        parts.append(MediaPartInfo(
            filename: outFilename,
            path: outURL.path,
            sizeBytes: size,
            startSeconds: cursor,
            endSeconds: endSec,
            durationSeconds: endSec - cursor
        ))

        cursor = endSec
        partIdx += 1
    }

    printJSON(MediaSplitResult(
        totalDurationSeconds: totalDuration,
        originalSizeBytes: origSize,
        parts: parts,
        warnings: warnings
    ))
}

do {
    try run()
} catch {
    fputs("Error: \(error.localizedDescription)\n", stderr)
    exit(1)
}
