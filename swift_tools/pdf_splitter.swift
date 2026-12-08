import Foundation
import PDFKit

struct InspectResult: Codable {
    let pages: Int
    let fileSizeBytes: Int64
    let estimatedWords: Int
}

struct PartInfo: Codable {
    let filename: String
    let path: String
    let sizeBytes: Int64
    let startPage: Int
    let endPage: Int
    let pageCount: Int
    let estimatedWords: Int
}

struct SplitResult: Codable {
    let totalPages: Int
    let originalSizeBytes: Int64
    let parts: [PartInfo]
    let warnings: [String]
}

func countWords(in text: String) -> Int {
    if text.isEmpty { return 0 }
    // Count whitespace-delimited words plus CJK characters (divided by 2 as conservative token/word estimate)
    let wsWords = text.split { $0.isWhitespace || $0.isNewline }.count
    var cjkCount = 0
    for scalar in text.unicodeScalars {
        let v = scalar.value
        if (0x3040...0x30FF).contains(v) || (0x4E00...0x9FFF).contains(v) || (0x3400...0x4DBF).contains(v) {
            cjkCount += 1
        }
    }
    return max(wsWords, cjkCount / 2 + wsWords / 2)
}

func buildSubDocument(from source: PDFDocument, startIndex: Int, endIndex: Int) -> PDFDocument {
    let doc = PDFDocument()
    for i in startIndex...endIndex {
        if let page = source.page(at: i) {
            doc.insert(page, at: doc.pageCount)
        }
    }
    return doc
}

func writePDF(_ doc: PDFDocument, to url: URL) throws -> Int64 {
    if !doc.write(to: url) {
        throw NSError(domain: "PDFSplitter", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to write PDF to \(url.path)"])
    }
    let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
    return (attrs[.size] as? NSNumber)?.int64Value ?? 0
}

func printJSON<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted]
    if let data = try? encoder.encode(value), let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

func run() throws {
    let args = CommandLine.arguments
    guard args.count >= 3 else {
        fputs("Usage: pdf_splitter <inspect|split> <input.pdf> [output_dir base_name max_bytes max_words]\n", stderr)
        exit(1)
    }

    let mode = args[1]
    let inputPath = args[2]
    let inputURL = URL(fileURLWithPath: inputPath)

    guard let pdf = PDFDocument(url: inputURL) else {
        fputs("Error: Could not open PDF file: \(inputPath)\n", stderr)
        exit(1)
    }

    let attrs = try FileManager.default.attributesOfItem(atPath: inputPath)
    let fileSize = (attrs[.size] as? NSNumber)?.int64Value ?? 0
    let pageCount = pdf.pageCount

    if mode == "inspect" {
        var totalWords = 0
        for i in 0..<pageCount {
            if let text = pdf.page(at: i)?.string {
                totalWords += countWords(in: text)
            }
        }
        printJSON(InspectResult(pages: pageCount, fileSizeBytes: fileSize, estimatedWords: totalWords))
        return
    }

    guard mode == "split", args.count >= 7 else {
        fputs("Usage: pdf_splitter split <input.pdf> <output_dir> <base_name> <max_bytes> <max_words>\n", stderr)
        exit(1)
    }

    let outputDir = URL(fileURLWithPath: args[3], isDirectory: true)
    let baseName = args[4]
    let maxBytes = Int64(args[5]) ?? (180 * 1024 * 1024)
    let maxWords = Int(args[6]) ?? 450_000

    try FileManager.default.createDirectory(at: outputDir, withIntermediateDirectories: true)

    // Precompute per-page word counts
    var pageWords = [Int](repeating: 0, count: pageCount)
    for i in 0..<pageCount {
        if let text = pdf.page(at: i)?.string {
            pageWords[i] = countWords(in: text)
        }
    }

    var parts: [PartInfo] = []
    var warnings: [String] = []
    var currentStart = 0
    var partIndex = 1
    let avgBytesPerPage = pageCount > 0 ? max(1, fileSize / Int64(pageCount)) : fileSize

    let tempURL = outputDir.appendingPathComponent(".\(baseName)_tmp_\(UUID().uuidString).pdf")
    defer { try? FileManager.default.removeItem(at: tempURL) }

    while currentStart < pageCount {
        // Estimate initial end page based on maxWords and average bytes/page
        var maxEndByWords = currentStart
        var runningWords = 0
        while maxEndByWords < pageCount {
            let nextW = runningWords + pageWords[maxEndByWords]
            if maxWords > 0 && nextW > maxWords && maxEndByWords > currentStart {
                break
            }
            runningWords = nextW
            maxEndByWords += 1
        }
        maxEndByWords -= 1

        let estPagesByBytes = max(1, Int(Double(maxBytes) * 0.92 / Double(max(1, avgBytesPerPage))))
        var candidateEnd = min(maxEndByWords, currentStart + estPagesByBytes - 1)
        if candidateEnd < currentStart { candidateEnd = currentStart }

        // Test candidateEnd and grow or binary-search shrink to fit strictly <= maxBytes
        var bestEnd = currentStart
        var bestSize: Int64 = 0

        // First check candidateEnd
        let initialDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: candidateEnd)
        let initialSize = try writePDF(initialDoc, to: tempURL)

        if initialSize <= maxBytes {
            bestEnd = candidateEnd
            bestSize = initialSize

            // Try to expand smoothly if well under maxBytes and below maxEndByWords
            var low = candidateEnd + 1
            var high = maxEndByWords
            // Exponential probe first so mostly-text PDFs don't waste steps
            var step = max(1, (candidateEnd - currentStart + 1) / 2)
            while bestEnd < maxEndByWords {
                let probe = min(maxEndByWords, bestEnd + step)
                let probeDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: probe)
                let probeSize = try writePDF(probeDoc, to: tempURL)
                if probeSize <= maxBytes {
                    bestEnd = probe
                    bestSize = probeSize
                    if probe == maxEndByWords { break }
                    step *= 2
                } else {
                    high = probe - 1
                    low = bestEnd + 1
                    // Binary search between low..high
                    while low <= high {
                        let mid = (low + high) / 2
                        let midDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: mid)
                        let midSize = try writePDF(midDoc, to: tempURL)
                        if midSize <= maxBytes {
                            bestEnd = mid
                            bestSize = midSize
                            low = mid + 1
                        } else {
                            high = mid - 1
                        }
                    }
                    break
                }
            }
        } else {
            // Candidate was too big -> binary search between currentStart and candidateEnd - 1
            var low = currentStart
            var high = candidateEnd - 1
            var foundFit = false
            while low <= high {
                let mid = (low + high) / 2
                let midDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: mid)
                let midSize = try writePDF(midDoc, to: tempURL)
                if midSize <= maxBytes {
                    bestEnd = mid
                    bestSize = midSize
                    foundFit = true
                    low = mid + 1
                } else {
                    high = mid - 1
                }
            }
            if !foundFit {
                // Single page exceeds maxBytes
                bestEnd = currentStart
                let singleDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: currentStart)
                bestSize = try writePDF(singleDoc, to: tempURL)
                warnings.append("ページ \(currentStart + 1) 単体で上限サイズを超えています (\(String(format: "%.1f", Double(bestSize) / 1048576.0)) MB)。")
            }
        }

        // Write final part file (or move tempURL after writing bestEnd)
        let partFilename = String(format: "%@_part%03d_p%d-%d.pdf", baseName, partIndex, currentStart + 1, bestEnd + 1)
        let partURL = outputDir.appendingPathComponent(partFilename)
        let finalDoc = buildSubDocument(from: pdf, startIndex: currentStart, endIndex: bestEnd)
        let finalSize = try writePDF(finalDoc, to: partURL)

        let chunkWords = (currentStart...bestEnd).reduce(0) { $0 + pageWords[$1] }
        parts.append(PartInfo(
            filename: partFilename,
            path: partURL.path,
            sizeBytes: finalSize,
            startPage: currentStart + 1,
            endPage: bestEnd + 1,
            pageCount: bestEnd - currentStart + 1,
            estimatedWords: chunkWords
        ))

        currentStart = bestEnd + 1
        partIndex += 1
    }

    printJSON(SplitResult(
        totalPages: pageCount,
        originalSizeBytes: fileSize,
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
