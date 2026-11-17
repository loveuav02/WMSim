param([string]$OutputDirectory = $PSScriptRoot)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

function New-RoundedPath([float]$x,[float]$y,[float]$w,[float]$h,[float]$r) {
    $p = [System.Drawing.Drawing2D.GraphicsPath]::new()
    $d = $r * 2
    $p.AddArc($x,$y,$d,$d,180,90); $p.AddArc($x+$w-$d,$y,$d,$d,270,90)
    $p.AddArc($x+$w-$d,$y+$h-$d,$d,$d,0,90); $p.AddArc($x,$y+$h-$d,$d,$d,90,90)
    $p.CloseFigure(); return $p
}

function New-IconBitmap([int]$size) {
    $b = [System.Drawing.Bitmap]::new($size,$size,[System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($b)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $g.Clear([System.Drawing.Color]::Transparent)
    $s = $size / 512.0
    function P([float]$x,[float]$y) { [System.Drawing.PointF]::new(($x*$s),($y*$s)) }
    function NPen([string]$c,[float]$w) {
        $p=[System.Drawing.Pen]::new([System.Drawing.ColorTranslator]::FromHtml($c),($w*$s))
        $p.StartCap=$p.EndCap=[System.Drawing.Drawing2D.LineCap]::Round
        $p.LineJoin=[System.Drawing.Drawing2D.LineJoin]::Round
        return $p
    }

    $round=New-RoundedPath (20*$s) (20*$s) (472*$s) (472*$s) (108*$s)
    $rect=[System.Drawing.RectangleF]::new((20*$s),(20*$s),(472*$s),(472*$s))
    $bg=[System.Drawing.Drawing2D.LinearGradientBrush]::new($rect,[System.Drawing.ColorTranslator]::FromHtml('#123D63'),[System.Drawing.ColorTranslator]::FromHtml('#071A2E'),52.0)
    $outer=NPen '#59D8FF' 14; $g.FillPath($bg,$round); $g.DrawPath($outer,$round)
    $shield=[System.Drawing.PointF[]]@((P 256 82),(P 394 130),(P 374 311),(P 364 350),(P 326 389),(P 256 430),(P 186 389),(P 148 350),(P 138 311),(P 118 130))
    $shieldFill=[System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml('#071C2E'))
    $shieldPen=NPen '#2CC6F5' 12; $g.FillPolygon($shieldFill,$shield); $g.DrawPolygon($shieldPen,$shield)

    $lock=NPen '#FF5D61' 8; $arm=NPen '#DDF8FF' 7
    $rotor=[System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml('#42D3FF'))
    $rotorPen=NPen '#F4FCFF' 3.5
    $bodyFill=[System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml('#F4FCFF'))
    $bodyPen=NPen '#42D3FF' 3
    $cockpit=[System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml('#123D63'))

    function Draw-Drone([float]$cx,[float]$cy) {
        $l=$cx-34; $r=$cx+34; $t=$cy-28; $bot=$cy+28; $c=15
        $g.DrawLine($lock,(P $l $t),(P ($l+$c) $t)); $g.DrawLine($lock,(P $l $t),(P $l ($t+$c)))
        $g.DrawLine($lock,(P ($r-$c) $t),(P $r $t)); $g.DrawLine($lock,(P $r $t),(P $r ($t+$c)))
        $g.DrawLine($lock,(P $l ($bot-$c)),(P $l $bot)); $g.DrawLine($lock,(P $l $bot),(P ($l+$c) $bot))
        $g.DrawLine($lock,(P $r ($bot-$c)),(P $r $bot)); $g.DrawLine($lock,(P ($r-$c) $bot),(P $r $bot))
        $g.DrawLine($arm,(P ($cx-18) ($cy-12)),(P ($cx+18) ($cy+12)))
        $g.DrawLine($arm,(P ($cx+18) ($cy-12)),(P ($cx-18) ($cy+12)))
        foreach($q in @(@(($cx-18),($cy-12)),@(($cx+18),($cy-12)),@(($cx-18),($cy+12)),@(($cx+18),($cy+12)))) {
            $g.FillEllipse($rotor,($q[0]-7)*$s,($q[1]-7)*$s,14*$s,14*$s)
            $g.DrawEllipse($rotorPen,($q[0]-7)*$s,($q[1]-7)*$s,14*$s,14*$s)
        }
        $body=New-RoundedPath (($cx-10)*$s) (($cy-9)*$s) (20*$s) (18*$s) (6*$s)
        $g.FillPath($bodyFill,$body); $g.DrawPath($bodyPen,$body)
        $g.FillEllipse($cockpit,($cx-4)*$s,($cy-4)*$s,8*$s,8*$s); $body.Dispose()
    }
    foreach($d in @(@(196,158),@(316,158),@(174,244),@(338,244),@(208,330),@(304,330))) { Draw-Drone $d[0] $d[1] }
    foreach($o in @($round,$bg,$outer,$shieldFill,$shieldPen,$lock,$arm,$rotor,$rotorPen,$bodyFill,$bodyPen,$cockpit)) { $o.Dispose() }
    $g.Dispose(); return $b
}

New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$preview=New-IconBitmap 512; $png=Join-Path $OutputDirectory 'anti-drone-system.png'
$preview.Save($png,[System.Drawing.Imaging.ImageFormat]::Png); $preview.Dispose()
$entries=@(); foreach($n in @(256,64,48,32,24,16)) {
    $bmp=New-IconBitmap $n; $m=[System.IO.MemoryStream]::new()
    $bmp.Save($m,[System.Drawing.Imaging.ImageFormat]::Png); $entries+=,@($n,$m.ToArray())
    $m.Dispose(); $bmp.Dispose()
}
$ico=Join-Path $OutputDirectory 'anti-drone-system.ico'; $f=[System.IO.File]::Create($ico); $w=[System.IO.BinaryWriter]::new($f)
$w.Write([uint16]0); $w.Write([uint16]1); $w.Write([uint16]$entries.Count); $offset=6+16*$entries.Count
foreach($e in $entries) {
    $n=[int]$e[0]; $data=[byte[]]$e[1]; $dim=[byte]$(if($n -eq 256){0}else{$n})
    $w.Write($dim); $w.Write($dim); $w.Write([byte]0); $w.Write([byte]0); $w.Write([uint16]1); $w.Write([uint16]32)
    $w.Write([uint32]$data.Length); $w.Write([uint32]$offset); $offset+=$data.Length
}
foreach($e in $entries){$w.Write([byte[]]$e[1])}; $w.Dispose(); $f.Dispose()
Write-Output "PNG: $png"; Write-Output "ICO: $ico"
