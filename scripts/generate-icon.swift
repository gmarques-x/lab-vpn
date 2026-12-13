#!/usr/bin/env swift
import AppKit
import CoreGraphics
import Foundation

// MARK: - Helpers

func rgba(_ hex: UInt32, _ alpha: CGFloat = 1.0) -> NSColor {
    let r = CGFloat((hex >> 16) & 0xFF) / 255.0
    let g = CGFloat((hex >> 8) & 0xFF) / 255.0
    let b = CGFloat(hex & 0xFF) / 255.0
    return NSColor(srgbRed: r, green: g, blue: b, alpha: alpha)
}

func cgRGBA(_ hex: UInt32, _ alpha: CGFloat = 1.0) -> CGColor {
    rgba(hex, alpha).cgColor
}

/// True Apple-style continuous superellipse squircle path (n ≈ 5.4 matches macOS Dock icons) inside `rect`.
func squirclePath(in rect: CGRect, exponent n: CGFloat = 5.4) -> CGPath {
    let cx = rect.midX
    let cy = rect.midY
    let rx = rect.width / 2.0
    let ry = rect.height / 2.0
    let steps = 256
    let path = CGMutablePath()
    for i in 0...steps {
        let theta = (CGFloat(i) / CGFloat(steps)) * (.pi * 2.0)
        let cosT = cos(theta)
        let sinT = sin(theta)
        let x = cx + rx * (cosT >= 0 ? 1 : -1) * pow(abs(cosT), 2.0 / n)
        let y = cy + ry * (sinT >= 0 ? 1 : -1) * pow(abs(sinT), 2.0 / n)
        if i == 0 {
            path.move(to: CGPoint(x: x, y: y))
        } else {
            path.addLine(to: CGPoint(x: x, y: y))
        }
    }
    path.closeSubpath()
    return path
}

func roundedRectPath(_ rect: CGRect, radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func drawLinearGradient(
    in ctx: CGContext,
    colors: [CGColor],
    locations: [CGFloat]? = nil,
    start: CGPoint,
    end: CGPoint
) {
    guard let space = CGColorSpace(name: CGColorSpace.sRGB),
          let gradient = CGGradient(colorsSpace: space, colors: colors as CFArray, locations: locations) else { return }
    ctx.drawLinearGradient(gradient, start: start, end: end, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
}

func drawRadialGradient(
    in ctx: CGContext,
    colors: [CGColor],
    locations: [CGFloat]? = nil,
    center: CGPoint,
    radius: CGFloat
) {
    guard let space = CGColorSpace(name: CGColorSpace.sRGB),
          let gradient = CGGradient(colorsSpace: space, colors: colors as CFArray, locations: locations) else { return }
    ctx.drawRadialGradient(
        gradient,
        startCenter: center,
        startRadius: 0,
        endCenter: center,
        endRadius: radius,
        options: [.drawsAfterEndLocation]
    )
}

// MARK: - Shared Suite Matte Base

/// Draws the standard macOS 824x824 squircle inside a 1024x1024 canvas with cohesive matte suite finish.
func drawSuiteBase(
    in ctx: CGContext,
    glowHex: UInt32,
    topTintHex: UInt32 = 0x2C353B,
    bottomTintHex: UInt32 = 0x1A2024
) -> CGRect {
    let iconRect = CGRect(x: 100, y: 100, width: 824, height: 824)
    let basePath = squirclePath(in: iconRect)

    // 1. Soft macOS Dock drop shadow
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -24), blur: 36, color: cgRGBA(0x000000, 0.42))
    ctx.addPath(basePath)
    ctx.setFillColor(cgRGBA(bottomTintHex, 1.0))
    ctx.fillPath()
    ctx.restoreGState()

    // 2. Clipped interior layers
    ctx.saveGState()
    ctx.addPath(basePath)
    ctx.clip()

    // Satin vertical base gradient (CoreGraphics origin is bottom-left: y=924 is top, y=100 is bottom)
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(topTintHex), cgRGBA(0x232B30), cgRGBA(bottomTintHex)],
        locations: [0.0, 0.52, 1.0],
        start: CGPoint(x: 512, y: 924),
        end: CGPoint(x: 512, y: 100)
    )

    // Soft top studio spotlight
    drawRadialGradient(
        in: ctx,
        colors: [cgRGBA(0xFFFFFF, 0.085), cgRGBA(0xFFFFFF, 0.0)],
        locations: [0.0, 1.0],
        center: CGPoint(x: 512, y: 860),
        radius: 560
    )

    // Subtle colored ambient aura behind the hero glyph
    drawRadialGradient(
        in: ctx,
        colors: [cgRGBA(glowHex, 0.22), cgRGBA(glowHex, 0.05), cgRGBA(glowHex, 0.0)],
        locations: [0.0, 0.55, 1.0],
        center: CGPoint(x: 512, y: 470),
        radius: 440
    )

    // Subtle precision dot grid etched into matte slate
    ctx.setFillColor(cgRGBA(0xEDE1CB, 0.042))
    let step: CGFloat = 44
    var gx: CGFloat = 148
    while gx <= 880 {
        var gy: CGFloat = 148
        while gy <= 880 {
            ctx.fillEllipse(in: CGRect(x: gx - 1.6, y: gy - 1.6, width: 3.2, height: 3.2))
            gy += step
        }
        gx += step
    }

    // Inner specular bevel rim
    ctx.saveGState()
    ctx.addPath(basePath)
    ctx.setLineWidth(5)
    ctx.setStrokeColor(cgRGBA(0xFFFFFF, 0.11))
    ctx.strokePath()
    ctx.restoreGState()

    // Subtle dark bottom inner rim
    ctx.saveGState()
    ctx.clip(to: CGRect(x: 100, y: 100, width: 824, height: 220))
    ctx.addPath(basePath)
    ctx.setLineWidth(6)
    ctx.setStrokeColor(cgRGBA(0x000000, 0.32))
    ctx.strokePath()
    ctx.restoreGState()

    ctx.restoreGState()

    // Crisp outer hairline for definition on dark wallpapers
    ctx.saveGState()
    ctx.addPath(basePath)
    ctx.setLineWidth(2.0)
    ctx.setStrokeColor(cgRGBA(0xFFFFFF, 0.09))
    ctx.strokePath()
    ctx.restoreGState()

    return iconRect
}

// MARK: - Lab VPN Icon (Sculpted Alpine Steel-Blue Shield + Parchment-Glass Lab Flask)

/// Builds a smooth, symmetric modern heraldic shield path centered at x=512.
func shieldPath(inset: CGFloat) -> CGPath {
    let cx: CGFloat = 512
    let topPeakY: CGFloat = 796 - inset * 1.08
    let shoulderX: CGFloat = 266 - inset
    let shoulderY: CGFloat = 716 - inset * 0.85
    let flankBottomY: CGFloat = 486 + inset * 0.25
    let bottomPeakY: CGFloat = 226 + inset * 1.18

    let p = CGMutablePath()
    // Start at top crown peak (softly rounded)
    p.move(to: CGPoint(x: cx, y: topPeakY))

    // Crown right curve to right shoulder
    p.addCurve(
        to: CGPoint(x: cx + shoulderX, y: shoulderY),
        control1: CGPoint(x: cx + shoulderX * 0.34, y: topPeakY - 12),
        control2: CGPoint(x: cx + shoulderX * 0.78, y: shoulderY + 34)
    )

    // Right shoulder round corner down into flank
    p.addCurve(
        to: CGPoint(x: cx + shoulderX, y: flankBottomY),
        control1: CGPoint(x: cx + shoulderX + 6, y: shoulderY - 34),
        control2: CGPoint(x: cx + shoulderX + 4, y: flankBottomY + 72)
    )

    // Right lower sweep converging to rounded bottom apex
    p.addCurve(
        to: CGPoint(x: cx, y: bottomPeakY),
        control1: CGPoint(x: cx + shoulderX - 10, y: flankBottomY - 118),
        control2: CGPoint(x: cx + shoulderX * 0.44, y: bottomPeakY + 38)
    )

    // Left lower sweep rising from bottom apex
    p.addCurve(
        to: CGPoint(x: cx - shoulderX, y: flankBottomY),
        control1: CGPoint(x: cx - shoulderX * 0.44, y: bottomPeakY + 38),
        control2: CGPoint(x: cx - shoulderX + 10, y: flankBottomY - 118)
    )

    // Left flank rising to left shoulder
    p.addCurve(
        to: CGPoint(x: cx - shoulderX, y: shoulderY),
        control1: CGPoint(x: cx - shoulderX - 4, y: flankBottomY + 72),
        control2: CGPoint(x: cx - shoulderX - 6, y: shoulderY - 34)
    )

    // Left shoulder curve back to top peak
    p.addCurve(
        to: CGPoint(x: cx, y: topPeakY),
        control1: CGPoint(x: cx - shoulderX * 0.78, y: shoulderY + 34),
        control2: CGPoint(x: cx - shoulderX * 0.34, y: topPeakY - 12)
    )

    p.closeSubpath()
    return p
}

/// Builds a crisp Erlenmeyer flask body path (excluding the top lip collar).
func flaskBodyPath(
    centerX cx: CGFloat,
    neckHalfW: CGFloat,
    baseHalfW: CGFloat,
    topY: CGFloat,
    neckBottomY: CGFloat,
    bottomY: CGFloat,
    cornerR: CGFloat
) -> CGPath {
    let p = CGMutablePath()
    p.move(to: CGPoint(x: cx - neckHalfW, y: topY))
    p.addLine(to: CGPoint(x: cx + neckHalfW, y: topY))
    p.addLine(to: CGPoint(x: cx + neckHalfW, y: neckBottomY))

    // Right conical flare to rounded bottom-right base
    let rightFlareEndX = cx + baseHalfW - cornerR * 0.12
    let rightFlareEndY = bottomY + cornerR * 1.15
    p.addLine(to: CGPoint(x: rightFlareEndX, y: rightFlareEndY))
    p.addQuadCurve(
        to: CGPoint(x: cx + baseHalfW - cornerR * 1.15, y: bottomY),
        control: CGPoint(x: cx + baseHalfW + cornerR * 0.22, y: bottomY)
    )

    // Flat bottom base
    p.addLine(to: CGPoint(x: cx - baseHalfW + cornerR * 1.15, y: bottomY))

    // Left rounded bottom-left corner up conical flare
    p.addQuadCurve(
        to: CGPoint(x: cx - baseHalfW + cornerR * 0.12, y: rightFlareEndY),
        control: CGPoint(x: cx - baseHalfW - cornerR * 0.22, y: bottomY)
    )
    p.addLine(to: CGPoint(x: cx - neckHalfW, y: neckBottomY))
    p.closeSubpath()
    return p
}

func drawLabVPNIcon(in ctx: CGContext) {
    let iconRect = drawSuiteBase(in: ctx, glowHex: 0x7BA4CC, topTintHex: 0x26313B, bottomTintHex: 0x171F26)
    ctx.saveGState()
    ctx.addPath(squirclePath(in: iconRect))
    ctx.clip()

    let outerShield = shieldPath(inset: 0)
    let innerShield = shieldPath(inset: 44)

    // 1. Cast shadow for sculpted outer shield
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -24), blur: 36, color: cgRGBA(0x000000, 0.54))
    ctx.addPath(outerShield)
    ctx.setFillColor(cgRGBA(0x6D96BC))
    ctx.fillPath()
    ctx.restoreGState()

    // 2. Alpine Steel-Blue sculpted outer armor plate (faceted left/right subtle lighting)
    ctx.saveGState()
    ctx.addPath(outerShield)
    ctx.clip()

    // Left facet (slightly warmer/brighter studio catchlight)
    ctx.saveGState()
    ctx.clip(to: CGRect(x: 100, y: 100, width: 412, height: 824))
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0xA4C7E8), cgRGBA(0x7CA5CA), cgRGBA(0x557CA1)],
        locations: [0.0, 0.50, 1.0],
        start: CGPoint(x: 380, y: 800),
        end: CGPoint(x: 380, y: 226)
    )
    ctx.restoreGState()

    // Right facet (subtle architectural shade)
    ctx.saveGState()
    ctx.clip(to: CGRect(x: 512, y: 100, width: 412, height: 824))
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0x90B6DA), cgRGBA(0x6991B6), cgRGBA(0x476C90)],
        locations: [0.0, 0.50, 1.0],
        start: CGPoint(x: 644, y: 800),
        end: CGPoint(x: 644, y: 226)
    )
    ctx.restoreGState()

    // Crisp top crown specular rim (smooth dedicated curve, no rectangular clip seam)
    ctx.saveGState()
    let crownHighlight = CGMutablePath()
    crownHighlight.move(to: CGPoint(x: 512 - 252, y: 718))
    crownHighlight.addCurve(
        to: CGPoint(x: 512, y: 794),
        control1: CGPoint(x: 512 - 266 * 0.78, y: 716 + 32),
        control2: CGPoint(x: 512 - 266 * 0.34, y: 794 - 12)
    )
    crownHighlight.addCurve(
        to: CGPoint(x: 512 + 252, y: 718),
        control1: CGPoint(x: 512 + 266 * 0.34, y: 794 - 12),
        control2: CGPoint(x: 512 + 266 * 0.78, y: 716 + 32)
    )
    ctx.addPath(crownHighlight)
    ctx.setStrokeColor(cgRGBA(0xE8F4FF, 0.44))
    ctx.setLineWidth(4.0)
    ctx.setLineCap(.round)
    ctx.strokePath()
    ctx.restoreGState()

    // Subtle overall outer bevel
    ctx.addPath(outerShield)
    ctx.setStrokeColor(cgRGBA(0xFFFFFF, 0.20))
    ctx.setLineWidth(2.5)
    ctx.strokePath()
    ctx.restoreGState() // end outer shield clip

    // 3. Recessed dark matte slate inner shield face
    ctx.saveGState()
    ctx.addPath(innerShield)
    ctx.clip()

    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0x1C252C), cgRGBA(0x182026), cgRGBA(0x13191E)],
        locations: [0.0, 0.55, 1.0],
        start: CGPoint(x: 512, y: 760),
        end: CGPoint(x: 512, y: 260)
    )

    // Subtle right-side recessed split (echoing Files dual-pane & shield spine)
    ctx.setFillColor(cgRGBA(0x0C1115, 0.34))
    ctx.fill(CGRect(x: 512, y: 200, width: 300, height: 600))

    // Ambient aqua-teal glow behind the lab flask
    drawRadialGradient(
        in: ctx,
        colors: [cgRGBA(0x7FBBB3, 0.28), cgRGBA(0x7FBBB3, 0.06), cgRGBA(0x7FBBB3, 0.0)],
        locations: [0.0, 0.58, 1.0],
        center: CGPoint(x: 512, y: 468),
        radius: 215
    )

    // Subtle inner top shadow cast by the blue armor lip
    ctx.saveGState()
    ctx.addPath(innerShield)
    ctx.setStrokeColor(cgRGBA(0x000000, 0.45))
    ctx.setLineWidth(8)
    ctx.strokePath()
    ctx.restoreGState()

    ctx.restoreGState() // end inner shield clip

    // Crisp rim outlining recessed inner shield well
    ctx.saveGState()
    ctx.addPath(innerShield)
    ctx.setStrokeColor(cgRGBA(0xDCEEFF, 0.22))
    ctx.setLineWidth(2.5)
    ctx.strokePath()
    ctx.restoreGState()

    // 4. Sculpted Warm Parchment-Glass Erlenmeyer Flask
    let outerFlask = flaskBodyPath(
        centerX: 512,
        neckHalfW: 50,
        baseHalfW: 146,
        topY: 656,
        neckBottomY: 572,
        bottomY: 368,
        cornerR: 34
    )
    let lipRect = CGRect(x: 438, y: 644, width: 148, height: 36)
    let lipPath = roundedRectPath(lipRect, radius: 18)

    // Cast shadow for entire flask (body + lip)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -14), blur: 24, color: cgRGBA(0x000000, 0.56))
    ctx.addPath(outerFlask)
    ctx.addPath(lipPath)
    ctx.setFillColor(cgRGBA(0xEDE1CB))
    ctx.fillPath()
    ctx.restoreGState()

    // Fill warm parchment-glass outer flask silhouette
    ctx.saveGState()
    ctx.addPath(outerFlask)
    ctx.clip()
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0xF8F0DF), cgRGBA(0xEADDC5), cgRGBA(0xD2C3A9)],
        locations: [0.0, 0.56, 1.0],
        start: CGPoint(x: 440, y: 656),
        end: CGPoint(x: 590, y: 368)
    )
    ctx.restoreGState()

    // Recessed dark glass interior chamber
    let innerFlask = flaskBodyPath(
        centerX: 512,
        neckHalfW: 28,
        baseHalfW: 118,
        topY: 644,
        neckBottomY: 564,
        bottomY: 392,
        cornerR: 22
    )

    ctx.saveGState()
    ctx.addPath(innerFlask)
    ctx.clip()

    // Dark glass interior backdrop
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0x1B252B), cgRGBA(0x243138)],
        start: CGPoint(x: 512, y: 644),
        end: CGPoint(x: 512, y: 392)
    )

    // Glowing Everforest Aqua-Teal Lab Elixir filling the lower chamber with wave meniscus
    let liquidPath = CGMutablePath()
    let liqY: CGFloat = 486
    liquidPath.move(to: CGPoint(x: 370, y: liqY + 4))
    liquidPath.addCurve(
        to: CGPoint(x: 512, y: liqY),
        control1: CGPoint(x: 422, y: liqY + 20),
        control2: CGPoint(x: 472, y: liqY - 12)
    )
    liquidPath.addCurve(
        to: CGPoint(x: 654, y: liqY + 6),
        control1: CGPoint(x: 552, y: liqY + 12),
        control2: CGPoint(x: 604, y: liqY - 8)
    )
    liquidPath.addLine(to: CGPoint(x: 654, y: 380))
    liquidPath.addLine(to: CGPoint(x: 370, y: 380))
    liquidPath.closeSubpath()

    ctx.saveGState()
    ctx.addPath(liquidPath)
    ctx.clip()
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0x98DAC7), cgRGBA(0x6AB4A4), cgRGBA(0x45857A)],
        locations: [0.0, 0.50, 1.0],
        start: CGPoint(x: 512, y: liqY + 16),
        end: CGPoint(x: 512, y: 392)
    )
    // Bright meniscus top sheen
    ctx.setStrokeColor(cgRGBA(0xDDF9F0, 0.65))
    ctx.setLineWidth(5)
    ctx.move(to: CGPoint(x: 380, y: liqY + 4))
    ctx.addCurve(
        to: CGPoint(x: 512, y: liqY),
        control1: CGPoint(x: 424, y: liqY + 20),
        control2: CGPoint(x: 472, y: liqY - 12)
    )
    ctx.addCurve(
        to: CGPoint(x: 644, y: liqY + 6),
        control1: CGPoint(x: 552, y: liqY + 12),
        control2: CGPoint(x: 602, y: liqY - 8)
    )
    ctx.strokePath()
    ctx.restoreGState()

    // Subtle measurement tick lines on right glass wall
    ctx.setFillColor(cgRGBA(0xF6EEDC, 0.34))
    ctx.addPath(roundedRectPath(CGRect(x: 540, y: 454, width: 22, height: 5), radius: 2.5))
    ctx.addPath(roundedRectPath(CGRect(x: 546, y: 430, width: 16, height: 5), radius: 2.5))
    ctx.fillPath()

    // Rising laboratory elixir bubbles inside upper chamber
    let b1 = CGRect(x: 484, y: 512, width: 28, height: 28)
    ctx.setFillColor(cgRGBA(0x9ADAC8, 0.94))
    ctx.fillEllipse(in: b1)
    ctx.setFillColor(cgRGBA(0xE8FBF5, 0.65))
    ctx.fillEllipse(in: CGRect(x: 490, y: 526, width: 9, height: 9))

    let b2 = CGRect(x: 518, y: 548, width: 18, height: 18)
    ctx.setFillColor(cgRGBA(0x88CCB9, 0.85))
    ctx.fillEllipse(in: b2)
    ctx.setFillColor(cgRGBA(0xE8FBF5, 0.55))
    ctx.fillEllipse(in: CGRect(x: 522, y: 557, width: 6, height: 6))

    // Tiny submerged bubble in elixir
    ctx.setFillColor(cgRGBA(0xCFF5EA, 0.45))
    ctx.fillEllipse(in: CGRect(x: 452, y: 422, width: 15, height: 15))

    ctx.restoreGState() // end inner flask clip

    // Flask rim collar lip (layered cleanly on top of neck)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -5), blur: 10, color: cgRGBA(0x000000, 0.28))
    ctx.addPath(lipPath)
    ctx.setFillColor(cgRGBA(0xF4EBD7))
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(lipPath)
    ctx.clip()
    drawLinearGradient(
        in: ctx,
        colors: [cgRGBA(0xFBF4E6), cgRGBA(0xE5D7BE)],
        start: CGPoint(x: 512, y: lipRect.maxY),
        end: CGPoint(x: 512, y: lipRect.minY)
    )
    // Top highlight on collar lip
    ctx.setStrokeColor(cgRGBA(0xFFFFFF, 0.65))
    ctx.setLineWidth(3.5)
    ctx.move(to: CGPoint(x: lipRect.minX + 18, y: lipRect.maxY - 2))
    ctx.addLine(to: CGPoint(x: lipRect.maxX - 18, y: lipRect.maxY - 2))
    ctx.strokePath()
    ctx.restoreGState()

    // Soft outer glass highlight along left neck and conical flare
    ctx.saveGState()
    ctx.setStrokeColor(cgRGBA(0xFFFFFF, 0.36))
    ctx.setLineWidth(3.5)
    ctx.setLineCap(.round)
    ctx.setLineJoin(.round)
    ctx.move(to: CGPoint(x: 470, y: 634))
    ctx.addLine(to: CGPoint(x: 470, y: 572))
    ctx.addLine(to: CGPoint(x: 386, y: 416))
    ctx.strokePath()
    ctx.restoreGState()

    ctx.restoreGState() // end squircle clip
}

// MARK: - Rendering & .icns Packaging

func renderPNG(size: Int, draw: (CGContext) -> Void) throws -> Data {
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: size,
        pixelsHigh: size,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else {
        throw NSError(domain: "IconGen", code: 1, userInfo: [NSLocalizedDescriptionKey: "Failed to allocate bitmap"])
    }

    NSGraphicsContext.saveGraphicsState()
    guard let nsCtx = NSGraphicsContext(bitmapImageRep: rep) else {
        throw NSError(domain: "IconGen", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to create graphics context"])
    }
    NSGraphicsContext.current = nsCtx
    let ctx = nsCtx.cgContext
    ctx.interpolationQuality = .high
    ctx.setAllowsAntialiasing(true)
    ctx.setShouldAntialias(true)
    ctx.clear(CGRect(x: 0, y: 0, width: size, height: size))

    let scale = CGFloat(size) / 1024.0
    ctx.scaleBy(x: scale, y: scale)
    draw(ctx)

    NSGraphicsContext.restoreGraphicsState()

    guard let png = rep.representation(using: .png, properties: [:]) else {
        throw NSError(domain: "IconGen", code: 3, userInfo: [NSLocalizedDescriptionKey: "Failed to encode PNG"])
    }
    return png
}

func buildICNS(name: String, outputDir: URL, draw: (CGContext) -> Void) throws -> URL {
    let fm = FileManager.default
    let tmpDir = fm.temporaryDirectory.appendingPathComponent("icns-\(name)-\(UUID().uuidString)")
    let iconsetDir = tmpDir.appendingPathComponent("\(name).iconset", isDirectory: true)
    try fm.createDirectory(at: iconsetDir, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: tmpDir) }

    let sizes: [(String, Int)] = [
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024)
    ]

    for (filename, px) in sizes {
        let png = try renderPNG(size: px, draw: draw)
        try png.write(to: iconsetDir.appendingPathComponent(filename))
    }

    try fm.createDirectory(at: outputDir, withIntermediateDirectories: true)
    let icnsURL = outputDir.appendingPathComponent("\(name).icns")

    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
    proc.arguments = ["-c", "icns", iconsetDir.path, "-o", icnsURL.path]
    let errPipe = Pipe()
    proc.standardError = errPipe
    try proc.run()
    proc.waitUntilExit()
    if proc.terminationStatus != 0 {
        let msg = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "unknown error"
        throw NSError(domain: "IconGen", code: Int(proc.terminationStatus), userInfo: [NSLocalizedDescriptionKey: "iconutil failed: \(msg)"])
    }
    return icnsURL
}

// MARK: - Main

let scriptPath = CommandLine.arguments[0]
let repoRoot = URL(fileURLWithPath: scriptPath).resolvingSymlinksInPath()
    .deletingLastPathComponent()
    .deletingLastPathComponent()
let outputDir = repoRoot.appendingPathComponent("Assets", isDirectory: true)

let icnsURL = try buildICNS(name: "LabVPN", outputDir: outputDir, draw: drawLabVPNIcon)
print("Generated: \(icnsURL.path)")

if let previewPath = ProcessInfo.processInfo.environment["LAB_VPN_ICON_PREVIEW"], !previewPath.isEmpty {
    let png = try renderPNG(size: 1024, draw: drawLabVPNIcon)
    try png.write(to: URL(fileURLWithPath: previewPath))
    print("Preview: \(previewPath)")
}
