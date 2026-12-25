import Foundation

/// 手工拼 zstd 帧（RFC 8878）：一帧里是一串独立成段的块，可以只取头一块，也可以放原样的内容。
enum ZstdFrames {
    static let magic: [UInt8] = [0x28, 0xB5, 0x2F, 0xFD]
    static let largestBlock = 128 << 10
    /// 不写内容长度、不带校验、不用字典；窗口 1 MiB，一块解开最多 128 KiB
    private static let header = Data(magic + [0x00, 10 << 3])
    private static let raw = 0, rle = 1, compressed = 2

    /// 原样装进一帧，不压缩。
    static func frame(_ content: Data) -> Data {
        var result = header
        var start = content.startIndex
        repeat {
            let end = min(start + largestBlock, content.endIndex)
            result += block(raw, end - start, content[start..<end], last: end == content.endIndex)
            start = end
        } while start < content.endIndex
        return result
    }

    /// 一个压缩文件的第一块，单独成一帧。认不出的返回 nil。
    static func firstBlock(of path: String, reading guess: Int = 64 << 10) -> Data? {
        guard let handle = FileHandle(forReadingAtPath: path) else { return nil }
        defer { try? handle.close() }
        guard var data = try? handle.read(upToCount: guess), let start = headerSize(data), start + 3 <= data.count else { return nil }
        let word = Int(data[start]) | Int(data[start + 1]) << 8 | Int(data[start + 2]) << 16
        let kind = word >> 1 & 3, size = word >> 3
        let end = start + 3 + (kind == rle ? 1 : size)
        guard kind <= compressed, size <= largestBlock else { return nil }
        if end > data.count, let more = try? handle.read(upToCount: end - data.count) { data += more }
        guard end <= data.count else { return nil }
        return header + block(kind, size, data[(start + 3)..<end], last: true)
    }

    private static func block(_ kind: Int, _ size: Int, _ content: Data, last: Bool) -> Data {
        let word = size << 3 | kind << 1 | (last ? 1 : 0)
        return Data([UInt8(word & 0xFF), UInt8(word >> 8 & 0xFF), UInt8(word >> 16 & 0xFF)]) + content
    }

    private static func headerSize(_ data: Data) -> Int? {
        guard data.count >= 6, data.starts(with: magic) else { return nil }
        let flags = Int(data[4])
        guard flags & 3 == 0 else { return nil }  // 要字典才解得开
        let single = flags >> 5 & 1 == 1
        return 5 + (single ? 0 : 1) + [single ? 1 : 0, 2, 4, 8][flags >> 6]
    }
}

/// 逐行读 Codex 的记录文件。压缩的一批只起一个 zstd 进程，边解边读，整段对话不落盘也不进内存。
enum CodexRolloutReader {
    /// 第几个文件、一条记录；返回 false 就不再往下读。
    typealias Handler = (Int, [String: Any]) -> Bool
    private static let bufferSize = 1 << 20

    /// 按顺序读完这些文件，每个文件的记录连在一起。全部读完整了才返回 true。
    @discardableResult
    static func read(_ paths: [String], _ handle: Handler) -> Bool {
        let packed = paths.indices.filter { CodexArchive.isPacked(paths[$0]) }
        for index in paths.indices where !CodexArchive.isPacked(paths[index]) {
            guard readPlain(paths[index], { handle(index, $0) }) else { return false }
        }
        guard !packed.isEmpty else { return true }
        return withMarker { marker, markerFile in
            decode(packed.flatMap { [paths[$0], markerFile] }, marker: marker) { handle(packed[$0], $1) }?.whole
        } ?? false
    }

    /// 只解每个压缩文件的头一块（最多 128 KB），认出会话和项目够用了。
    /// handle 返回 false 表示这个文件看够了，后面的行不再解析，直接等下一个文件。
    static func readBeginnings(_ paths: [String], _ handle: Handler) {
        var start = 0
        while start < paths.count, !Task.isCancelled {  // 有一段坏了，zstd 会停在那里：跳过它，从下一个接着解
            let first = start
            guard let reached = readUntilBroken(paths[first...], { handle(first + $0, $1) }) else { return }
            start += reached + 1
        }
    }

    /// 返回停在第几个；命令跑不起来返回 nil。
    private static func readUntilBroken(_ paths: ArraySlice<String>, _ handle: Handler) -> Int? {
        withMarker { marker, _ in
            let separator = ZstdFrames.frame(marker)
            var frames = Data()
            for path in paths {
                if let block = ZstdFrames.firstBlock(of: path) { frames.append(block) }
                frames.append(separator)
            }
            var enough: Int?
            return withTemporaryFile(frames) { source in
                decode([source], marker: marker, wants: { $0 != enough }) { index, record in
                    if !handle(index, record) { enough = index }
                    return true
                }?.reached
            }
        }
    }

    private static func readPlain(_ path: String, _ handle: ([String: Any]) -> Bool) -> Bool {
        let file = open(path, O_RDONLY)
        guard file >= 0 else { return false }
        defer { close(file) }
        return pump(file) { line in parse(line).map(handle) ?? true }
    }

    /// 文件之间夹着一个随机标记，读到标记就是换下一个文件了。
    /// 返回读过几个标记、是不是全都完整；命令跑不起来返回 nil。
    /// wants: 第几个文件还要不要往下看，不要的行连解析都省了。
    private static func decode(_ sources: [String], marker: Data, wants: (Int) -> Bool = { _ in true },
                               _ handle: Handler) -> (reached: Int, whole: Bool)? {
        guard let zstd = CodexArchive.zstdPath else { return nil }
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: zstd)
        process.arguments = ["-dcq", "--"] + sources
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.qualityOfService = .utility
        guard (try? process.run()) != nil else { return nil }

        let line = marker.filter { $0 != 0x0A }
        var index = 0
        let finished = pump(output.fileHandleForReading.fileDescriptor) { bytes in
            if bytes.count == line.count, bytes.elementsEqual(line) {
                index += 1
                return true
            }
            guard wants(index) else { return true }
            return parse(bytes).map { handle(index, $0) } ?? true
        }
        if !finished { process.terminate() }  // 只会是上面起的这一个
        process.waitUntilExit()
        return (index, finished && process.terminationStatus == 0)
    }

    /// 读到尽头返回 true；取消、读错、或者 handle 说够了都返回 false。
    private static func pump(_ file: Int32, _ handle: (UnsafeRawBufferPointer) -> Bool) -> Bool {
        let buffer = UnsafeMutableRawBufferPointer.allocate(byteCount: bufferSize, alignment: 16)
        defer { buffer.deallocate() }
        var splitter = CodexLineSplitter()
        var wantsMore = true
        while wantsMore, !Task.isCancelled {
            let count = Darwin.read(file, buffer.baseAddress, buffer.count)
            if count < 0 {
                if errno == EINTR { continue }
                return false
            }
            if count == 0 {
                splitter.finish { line in wantsMore = wantsMore && handle(line) }
                return wantsMore
            }
            splitter.feed(UnsafeRawBufferPointer(rebasing: buffer[..<count])) { line in
                if wantsMore { wantsMore = handle(line) }
            }
        }
        return false
    }

    private static func parse(_ line: UnsafeRawBufferPointer) -> [String: Any]? {
        guard let base = line.baseAddress else { return nil }
        let data = Data(bytesNoCopy: UnsafeMutableRawPointer(mutating: base), count: line.count, deallocator: .none)
        return autoreleasepool { try? JSONSerialization.jsonObject(with: data) as? [String: Any] }
    }

    private static func withMarker<T>(_ work: (Data, String) -> T?) -> T? {
        // 前面的换行把没写完的半行和标记隔开；内容随机，文件里伪造不出来
        let marker = Data("\n\(UUID().uuidString)\(UUID().uuidString)\n".utf8)
        return withTemporaryFile(ZstdFrames.frame(marker)) { work(marker, $0) }
    }

    private static func withTemporaryFile<T>(_ content: Data, _ work: (String) -> T?) -> T? {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("cc-stats-\(UUID().uuidString).zst")
        guard (try? content.write(to: file)) != nil else { return nil }
        defer { try? FileManager.default.removeItem(at: file) }
        return work(file.path)
    }
}
