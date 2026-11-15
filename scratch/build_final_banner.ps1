Add-Type -AssemblyName System.Drawing

$width = 1600
$height = 600

$bmp = New-Object System.Drawing.Bitmap($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit

# Helper function for rounded rectangles
function Add-RoundedRect($path, $rect, $radius) {
    $d = $radius * 2
    $path.AddArc($rect.X, $rect.Y, $d, $d, 180, 90)
    $path.AddArc(($rect.Right - $d), $rect.Y, $d, $d, 270, 90)
    $path.AddArc(($rect.Right - $d), ($rect.Bottom - $d), $d, $d, 0, 90)
    $path.AddArc($rect.X, ($rect.Bottom - $d), $d, $d, 90, 90)
    $path.CloseFigure()
}

# 1. Base Dark Background: Deep Navy (#020610 / #01040b)
$bgRect = New-Object System.Drawing.Rectangle(0, 0, $width, $height)
$bgColor = [System.Drawing.Color]::FromArgb(255, 2, 6, 16)
$bgBrush = New-Object System.Drawing.SolidBrush($bgColor)
$g.FillRectangle($bgBrush, $bgRect)
$bgBrush.Dispose()

# 2. Composite Neural Vault Artwork on Right
$artPath = "C:\Users\SANKET\.gemini\antigravity\brain\808b49be-28fa-4f42-a80f-2077f7498b45\offlinemind_hero_banner_1794748792644.jpg"
if (Test-Path $artPath) {
    $artImg = [System.Drawing.Bitmap]::FromFile($artPath)
    
    $targetH = 640
    $targetW = [int]($artImg.Width * ($targetH / $artImg.Height))
    $artX = $width - $targetW + 50
    $artY = -20
    
    $destRect = New-Object System.Drawing.Rectangle($artX, $artY, $targetW, $targetH)
    $g.DrawImage($artImg, $destRect, 0, 0, $artImg.Width, $artImg.Height, [System.Drawing.GraphicsUnit]::Pixel)
    $artImg.Dispose()
    
    # Smooth horizontal gradient fade on the left side of artwork (from x=520 to x=920)
    for ($x = 520; $x -le 920; $x += 2) {
        $factor = 1.0 - [Math]::Pow((($x - 520) / (920 - 520)), 1.6)
        $alpha = [int](255 * $factor)
        if ($alpha -gt 255) { $alpha = 255 }
        if ($alpha -gt 0) {
            $sliceBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb($alpha, 2, 6, 16))
            $g.FillRectangle($sliceBrush, $x, 0, 2, $height)
            $sliceBrush.Dispose()
        }
    }

    # Top & Bottom soft boundary fades
    for ($y = 0; $y -le 70; $y += 2) {
        $alpha = [int](230 * (1.0 - ($y / 70.0)))
        if ($alpha -gt 0) {
            $tb = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb($alpha, 2, 6, 16))
            $g.FillRectangle($tb, 0, $y, $width, 2)
            $tb.Dispose()
        }
    }
    for ($y = 530; $y -le 600; $y += 2) {
        $alpha = [int](240 * (($y - 530) / 70.0))
        if ($alpha -gt 0) {
            $bb = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb($alpha, 2, 6, 16))
            $g.FillRectangle($bb, 0, $y, $width, 2)
            $bb.Dispose()
        }
    }
}

# 3. Ambient Lighting & Subtle Radial Auras
# Soft cyan aura behind title
for ($r = 280; $r -ge 20; $r -= 15) {
    $alpha = [int](12 * (1.0 - ($r / 280.0)))
    $glowPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb($alpha, 0, 242, 254), 16)
    $g.DrawEllipse($glowPen, (320 - $r), (160 - [int]($r * 0.6)), ($r * 2), [int]($r * 1.2))
    $glowPen.Dispose()
}

# Emerald/Teal lower glow
for ($r = 220; $r -ge 20; $r -= 15) {
    $alpha = [int](8 * (1.0 - ($r / 220.0)))
    $glowPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb($alpha, 56, 239, 125), 16)
    $g.DrawEllipse($glowPen, (200 - $r), (420 - [int]($r * 0.5)), ($r * 2), [int]($r * 1.0))
    $glowPen.Dispose()
}

# 4. Subtle Architectural Tech Grid on the Left (x: 50 to 720)
$gridPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(10, 0, 242, 254), 1)
$gridPen.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dash
for ($gx = 60; $gx -lt 720; $gx += 50) {
    $g.DrawLine($gridPen, $gx, 35, $gx, 565)
}
for ($gy = 45; $gy -lt 565; $gy += 50) {
    $g.DrawLine($gridPen, 60, $gy, 720, $gy)
}
$gridPen.Dispose()

# Grid micro coordinate dots
$dotBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(35, 0, 242, 254))
for ($gx = 60; $gx -le 720; $gx += 150) {
    for ($gy = 45; $gy -le 565; $gy += 150) {
        $g.FillEllipse($dotBrush, ($gx - 2), ($gy - 2), 4, 4)
    }
}
$dotBrush.Dispose()

# 5. Top Kicker Pill Badge
$pillX = 100
$pillY = 68
$pillW = 278
$pillH = 30
$pillRect = New-Object System.Drawing.Rectangle($pillX, $pillY, $pillW, $pillH)
$pillPath = New-Object System.Drawing.Drawing2D.GraphicsPath
Add-RoundedRect $pillPath $pillRect 15

$pillBg = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(220, 4, 18, 34))
$pillBorder = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(170, 0, 242, 254), 1.2)
$g.FillPath($pillBg, $pillPath)
$g.DrawPath($pillBorder, $pillPath)
$pillBg.Dispose()
$pillBorder.Dispose()
$pillPath.Dispose()

# Live Status Indicator Dot (Pulsing Emerald Green)
$liveHalo = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(70, 56, 239, 125))
$g.FillEllipse($liveHalo, ($pillX + 12), ($pillY + 8), 14, 14)
$liveHalo.Dispose()

$liveDot = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 56, 239, 125))
$g.FillEllipse($liveDot, ($pillX + 15), ($pillY + 11), 8, 8)
$liveDot.Dispose()

# Pill Text
$pillFont = New-Object System.Drawing.Font("Cascadia Code", 9.2, [System.Drawing.FontStyle]::Bold)
$pillTextBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(240, 180, 245, 255))
$g.DrawString("100% PRIVATE • LOCAL-FIRST AI", $pillFont, $pillTextBrush, [float]($pillX + 33), [float]($pillY + 6.5))
$pillFont.Dispose()
$pillTextBrush.Dispose()

# 6. Logo Vector Mark + Main Title "OfflineMind"
# Custom Shield Vector Icon
$iconX = 100
$iconY = 124
$iconW = 52
$iconH = 62

# Shield Outer Contour
$shieldPath = New-Object System.Drawing.Drawing2D.GraphicsPath
$sp0 = New-Object System.Drawing.PointF([float]($iconX + 26), [float]($iconY))
$sp1 = New-Object System.Drawing.PointF([float]($iconX + 52), [float]($iconY + 12))
$sp2 = New-Object System.Drawing.PointF([float]($iconX + 52), [float]($iconY + 36))
$sp3 = New-Object System.Drawing.PointF([float]($iconX + 26), [float]($iconY + 60))
$sp4 = New-Object System.Drawing.PointF([float]($iconX), [float]($iconY + 36))
$sp5 = New-Object System.Drawing.PointF([float]($iconX), [float]($iconY + 12))
$shieldPath.AddPolygon(@($sp0, $sp1, $sp2, $sp3, $sp4, $sp5))

# Shield Gradient Fill
$shieldGradRect = New-Object System.Drawing.Rectangle($iconX, $iconY, $iconW, $iconH)
$shieldGradBrush = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    $shieldGradRect,
    [System.Drawing.Color]::FromArgb(255, 0, 242, 254),
    [System.Drawing.Color]::FromArgb(255, 56, 239, 125),
    45.0
)
$g.FillPath($shieldGradBrush, $shieldPath)
$shieldGradBrush.Dispose()

# Shield Inner Core (Dark cutout)
$inShieldPath = New-Object System.Drawing.Drawing2D.GraphicsPath
$isp0 = New-Object System.Drawing.PointF([float]($iconX + 26), [float]($iconY + 5))
$isp1 = New-Object System.Drawing.PointF([float]($iconX + 47), [float]($iconY + 15))
$isp2 = New-Object System.Drawing.PointF([float]($iconX + 47), [float]($iconY + 34))
$isp3 = New-Object System.Drawing.PointF([float]($iconX + 26), [float]($iconY + 54))
$isp4 = New-Object System.Drawing.PointF([float]($iconX + 5), [float]($iconY + 34))
$isp5 = New-Object System.Drawing.PointF([float]($iconX + 5), [float]($iconY + 15))
$inShieldPath.AddPolygon(@($isp0, $isp1, $isp2, $isp3, $isp4, $isp5))

$inBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 3, 11, 25))
$g.FillPath($inBrush, $inShieldPath)
$inBrush.Dispose()
$inShieldPath.Dispose()

# Inner Neural Brain / Circuit nodes inside shield
$iconPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(255, 0, 242, 254), 1.8)
$g.DrawLine($iconPen, [float]($iconX + 26), [float]($iconY + 15), [float]($iconX + 26), [float]($iconY + 44))
$g.DrawLine($iconPen, [float]($iconX + 16), [float]($iconY + 27), [float]($iconX + 36), [float]($iconY + 27))
$g.DrawLine($iconPen, [float]($iconX + 19), [float]($iconY + 37), [float]($iconX + 33), [float]($iconY + 37))
$iconPen.Dispose()

# Glowing central node inside shield
$glowHalo = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(100, 0, 242, 254))
$g.FillEllipse($glowHalo, [float]($iconX + 21), [float]($iconY + 22), 10, 10)
$glowHalo.Dispose()

$centerDot = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 255, 255, 255))
$g.FillEllipse($centerDot, [float]($iconX + 23), [float]($iconY + 24), 6, 6)
$centerDot.Dispose()

$shieldPath.Dispose()

# Main Title: "OfflineMind"
# "Offline" in White at X=168, "Mind" in Gradient at X=420 (Flawless typographic connection)
$titleFont = New-Object System.Drawing.Font("Segoe UI Variable Display", 58, [System.Drawing.FontStyle]::Bold)

# Multi-layer soft title bloom
for ($ox = -2; $ox -le 2; $ox += 2) {
    for ($oy = -2; $oy -le 2; $oy += 2) {
        $glowBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(15, 0, 242, 254))
        $g.DrawString("Offline", $titleFont, $glowBrush, (168 + $ox), (112 + $oy))
        $g.DrawString("Mind", $titleFont, $glowBrush, (420 + $ox), (112 + $oy))
        $glowBrush.Dispose()
    }
}

# Crisp White "Offline"
$titleWhiteBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 255, 255, 255))
$g.DrawString("Offline", $titleFont, $titleWhiteBrush, 168, 112)
$titleWhiteBrush.Dispose()

# Gradient "Mind" (#00f2fe to #38ef7d)
$mindRect = New-Object System.Drawing.Rectangle(420, 112, 240, 90)
$mindBrush = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    $mindRect,
    [System.Drawing.Color]::FromArgb(255, 0, 242, 254),
    [System.Drawing.Color]::FromArgb(255, 75, 245, 160),
    0.0
)
$g.DrawString("Mind", $titleFont, $mindBrush, 420, 112)
$mindBrush.Dispose()
$titleFont.Dispose()

# 7. Subtitle: "Your Private, Local-First Intelligence System"
$subFont = New-Object System.Drawing.Font("Segoe UI", 21.0, [System.Drawing.FontStyle]::Regular)
$subText = "Your Private, Local-First Intelligence System"
$subBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(245, 200, 220, 238))
$g.DrawString($subText, $subFont, $subBrush, 100, 218)
$subFont.Dispose()
$subBrush.Dispose()

# 8. Tagline: "YOUR KNOWLEDGE. YOUR DEVICE. YOUR CONTROL."
$tagFont = New-Object System.Drawing.Font("Cascadia Code", 13.5, [System.Drawing.FontStyle]::Bold)
$tagText = "YOUR KNOWLEDGE. YOUR DEVICE. YOUR CONTROL."

# Glassmorphic Tagline Container
$tagBarX = 100
$tagBarY = 278
$tagBarW = 490
$tagBarH = 40
$tagBarRect = New-Object System.Drawing.Rectangle($tagBarX, $tagBarY, $tagBarW, $tagBarH)
$tagBarPath = New-Object System.Drawing.Drawing2D.GraphicsPath
Add-RoundedRect $tagBarPath $tagBarRect 8

$tagBarBg = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(160, 2, 24, 46))
$tagBarBorder = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(190, 0, 242, 254), 1.2)
$g.FillPath($tagBarBg, $tagBarPath)
$g.DrawPath($tagBarBorder, $tagBarPath)
$tagBarBg.Dispose()
$tagBarBorder.Dispose()
$tagBarPath.Dispose()

# Left Accent Notch in Tagline Box
$notchBrush = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    (New-Object System.Drawing.Rectangle($tagBarX, ($tagBarY + 8), 3, ($tagBarH - 16))),
    [System.Drawing.Color]::FromArgb(255, 0, 242, 254),
    [System.Drawing.Color]::FromArgb(255, 56, 239, 125),
    90.0
)
$g.FillRectangle($notchBrush, $tagBarX, ($tagBarY + 8), 3, ($tagBarH - 16))
$notchBrush.Dispose()

# Tagline text with horizontal teal-to-emerald gradient
$tagBrush = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
    $tagBarRect,
    [System.Drawing.Color]::FromArgb(255, 0, 242, 254),
    [System.Drawing.Color]::FromArgb(255, 80, 250, 160),
    0.0
)
$g.DrawString($tagText, $tagFont, $tagBrush, [float]($tagBarX + 22), [float]($tagBarY + 10.5))
$tagFont.Dispose()
$tagBrush.Dispose()

# 9. Sleek Tech Divider Line with Center Diamond
$divPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(45, 0, 242, 254), 1)
$g.DrawLine($divPen, 100, 348, 660, 348)
$divPen.Dispose()

$diaBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(200, 0, 242, 254))
$diaPath = New-Object System.Drawing.Drawing2D.GraphicsPath
$diaPath.AddPolygon(@(
    (New-Object System.Drawing.PointF(380, 345)),
    (New-Object System.Drawing.PointF(383, 348)),
    (New-Object System.Drawing.PointF(380, 351)),
    (New-Object System.Drawing.PointF(377, 348))
))
$g.FillPath($diaBrush, $diaPath)
$diaBrush.Dispose()
$diaPath.Dispose()

# 10. Key Architecture Feature Chips (Balanced 3x2 Grid)
$row1 = @("Zero Cloud Telemetry", "Local Ollama LLMs", "Embedded SQLite RAG")
$row2 = @("Hardware Killswitch", "4-Tier Local Memory", "Extractive QA Fallback")

$featFont = New-Object System.Drawing.Font("Segoe UI", 10.0, [System.Drawing.FontStyle]::Bold)
$featBg = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(210, 5, 18, 36))
$featPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(100, 0, 242, 254), 1)
$featTextBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(240, 205, 230, 248))
$featDotBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 0, 242, 254))

$pillHeight = 32

# Render Row 1
$fx = 100
$fy = 374
foreach ($item in $row1) {
    $size = $g.MeasureString($item, $featFont)
    $pw = [int]($size.Width + 34)
    $fRect = New-Object System.Drawing.Rectangle($fx, $fy, $pw, $pillHeight)
    $fPath = New-Object System.Drawing.Drawing2D.GraphicsPath
    Add-RoundedRect $fPath $fRect 6
    $g.FillPath($featBg, $fPath)
    $g.DrawPath($featPen, $fPath)
    $g.FillEllipse($featDotBrush, ($fx + 10), ($fy + 12), 8, 8)
    $g.DrawString($item, $featFont, $featTextBrush, [float]($fx + 24), [float]($fy + 6.5))
    $fPath.Dispose()
    $fx += $pw + 12
}

# Render Row 2
$fx = 100
$fy = 416
foreach ($item in $row2) {
    $size = $g.MeasureString($item, $featFont)
    $pw = [int]($size.Width + 34)
    $fRect = New-Object System.Drawing.Rectangle($fx, $fy, $pw, $pillHeight)
    $fPath = New-Object System.Drawing.Drawing2D.GraphicsPath
    Add-RoundedRect $fPath $fRect 6
    $g.FillPath($featBg, $fPath)
    $g.DrawPath($featPen, $fPath)
    $g.FillEllipse($featDotBrush, ($fx + 10), ($fy + 12), 8, 8)
    $g.DrawString($item, $featFont, $featTextBrush, [float]($fx + 24), [float]($fy + 6.5))
    $fPath.Dispose()
    $fx += $pw + 12
}

$featFont.Dispose()
$featBg.Dispose()
$featPen.Dispose()
$featTextBrush.Dispose()
$featDotBrush.Dispose()

# 11. Subtle Monospace System Architecture Specs at Bottom
$metaFont = New-Object System.Drawing.Font("Cascadia Code", 8.5, [System.Drawing.FontStyle]::Regular)
$metaBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(160, 100, 150, 180))
$g.DrawString("ENGINE: STANDALONE PYTHON 3.11+  •  CORE: SQLite WAL + FTS5  •  ENV: 100% AIR-GAPPED READY", $metaFont, $metaBrush, 100, 485)
$metaFont.Dispose()
$metaBrush.Dispose()

# 12. Full-Width Subtle Cyber Edge Highlights with Corner Accents
$topEdgePen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(60, 0, 242, 254), 1)
$g.DrawLine($topEdgePen, 0, 0, $width, 0)
$g.DrawLine($topEdgePen, 0, ($height - 1), $width, ($height - 1))
$topEdgePen.Dispose()

# Outer High-Tech Corner Brackets
$bracketPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(140, 0, 242, 254), 1.5)
# Top-Left
$g.DrawLine($bracketPen, 20, 20, 45, 20)
$g.DrawLine($bracketPen, 20, 20, 20, 45)
# Top-Right
$g.DrawLine($bracketPen, ($width - 45), 20, ($width - 20), 20)
$g.DrawLine($bracketPen, ($width - 20), 20, ($width - 20), 45)
# Bottom-Left
$g.DrawLine($bracketPen, 20, ($height - 20), 45, ($height - 20))
$g.DrawLine($bracketPen, 20, ($height - 45), 20, ($height - 20))
# Bottom-Right
$g.DrawLine($bracketPen, ($width - 45), ($height - 20), ($width - 20), ($height - 20))
$g.DrawLine($bracketPen, ($width - 20), ($height - 45), ($width - 20), ($height - 20))
$bracketPen.Dispose()

# Ensure assets directory exists
$assetsDir = "C:\Users\SANKET\OfflineMind\OfflineMind\assets"
if (-not (Test-Path $assetsDir)) {
    New-Item -ItemType Directory -Force -Path $assetsDir | Out-Null
}

# Save final production banner
$finalPath = Join-Path $assetsDir "offlinemind-banner.png"
$bmp.Save($finalPath, [System.Drawing.Imaging.ImageFormat]::Png)

$g.Dispose()
$bmp.Dispose()
Write-Output "Successfully generated production banner: $finalPath"
