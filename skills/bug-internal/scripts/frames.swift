// Pull still frames out of a screen recording so the video can actually be read.
// No ffmpeg needed, uses AVFoundation from the macOS command line tools.
//
//   swift frames.swift <video> <outdir> n:14                    14 evenly spaced frames
//   swift frames.swift <video> <outdir> 0.4,0.9,2.0,5.5         those timestamps
//   swift frames.swift <video> <outdir> 0.9,2.0 20,860,420,50 4 cropped to x,y,w,h at 4x
//
// The crop form is for reading detail the full frame loses to compression:
// scrollbars, focus rings, one-pixel misalignments, small error text.

import AVFoundation
import Foundation
import AppKit

let a = CommandLine.arguments
guard a.count >= 4 else {
    print("usage: swift frames.swift <video> <outdir> <n:COUNT | t1,t2,...> [x,y,w,h] [scale]")
    exit(2)
}

let asset = AVURLAsset(url: URL(fileURLWithPath: a[1]))
let outDir = URL(fileURLWithPath: a[2])
let duration = CMTimeGetSeconds(asset.duration)

if let track = asset.tracks(withMediaType: .video).first {
    print("size: \(track.naturalSize)  fps: \(track.nominalFrameRate)  duration: \(duration)s")
    print("note: this is the video's pixel size. If the recording shows a device frame,")
    print("      the emulated viewport is narrower than this. Measure it before quoting a width.")
}

var times: [Double] = []
if a[3].hasPrefix("n:") {
    let n = Int(a[3].dropFirst(2)) ?? 12
    let denom = Double(max(n - 1, 1))
    times = (0..<n).map { min(duration * Double($0) / denom, max(duration - 0.05, 0)) }
} else {
    times = a[3].split(separator: ",").compactMap { Double($0) }
}

let crop: [Double]? = a.count > 4 ? a[4].split(separator: ",").compactMap { Double($0) } : nil
let scale = a.count > 5 ? (Double(a[5]) ?? 1.0) : 1.0

let gen = AVAssetImageGenerator(asset: asset)
gen.appliesPreferredTrackTransform = true
gen.requestedTimeToleranceBefore = .zero
gen.requestedTimeToleranceAfter = .zero
if crop == nil { gen.maximumSize = CGSize(width: 1000, height: 1000) }

try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

for t in times {
    guard var cg = try? gen.copyCGImage(at: CMTime(seconds: t, preferredTimescale: 600), actualTime: nil) else {
        print("no frame at \(t)s")
        continue
    }
    if let r = crop, r.count == 4, let sub = cg.cropping(to: CGRect(x: r[0], y: r[1], width: r[2], height: r[3])) {
        let w = Int(r[2] * scale), h = Int(r[3] * scale)
        let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue)!
        ctx.interpolationQuality = .none   // keep pixels honest, no smoothing
        ctx.draw(sub, in: CGRect(x: 0, y: 0, width: w, height: h))
        cg = ctx.makeImage()!
    }
    let rep = NSBitmapImageRep(cgImage: cg)
    let ext = crop == nil ? "jpg" : "png"
    let data = crop == nil
        ? rep.representation(using: .jpeg, properties: [.compressionFactor: 0.8])
        : rep.representation(using: .png, properties: [:])
    if let data {
        let f = outDir.appendingPathComponent(String(format: "f_%06.2fs.%@", t, ext))
        try? data.write(to: f)
        print("wrote \(f.lastPathComponent)")
    }
}
