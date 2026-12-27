$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot

Add-Type -AssemblyName PresentationCore,WindowsBase
function Get-IconBrush([string]$hex) {
  return [Windows.Media.BrushConverter]::new().ConvertFromString($hex)
}
function Write-IconPng($visual,$w,$h,$path) {
 $img=[Windows.Media.Imaging.RenderTargetBitmap]::new($w,$h,96,96,[Windows.Media.PixelFormats]::Pbgra32)
 $img.Render($visual)
 $writer=[Windows.Media.Imaging.PngBitmapEncoder]::new()
 $writer.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($img))
 $stream=[IO.File]::Create($path)
 try {$writer.Save($stream)} finally {$stream.Dispose()}
}
$dir=(Get-Location).Path
$sheet=[Windows.Media.DrawingVisual]::new()
$sdc=$sheet.RenderOpen()
$sdc.DrawRectangle((Get-IconBrush '#eef1f6'),$null,[Windows.Rect]::new(0,0,1075,244))
$sdc.DrawRectangle((Get-IconBrush '#18212b'),$null,[Windows.Rect]::new(0,181,1075,63))
$ix=0
foreach ($n in 'ReviewMe','ResearchNote','LitDesk','HydroSpeak','InterviewMate','JobFinder') {
 [xml]$svg=Get-Content "$n.svg" -Raw
 $base=[Windows.Media.DrawingVisual]::new()
 $dc=$base.RenderOpen()
 $stops=$svg.svg.defs.linearGradient.stop
 $color=[Windows.Media.LinearGradientBrush]::new([Windows.Media.ColorConverter]::ConvertFromString($stops[0].'stop-color'),[Windows.Media.ColorConverter]::ConvertFromString($stops[1].'stop-color'),68.0)
 $dc.DrawRoundedRectangle($color,$null,[Windows.Rect]::new(5,5,150,150),39,39)
 $dc.DrawRoundedRectangle($null,[Windows.Media.Pen]::new((Get-IconBrush '#39ffffff'),3),[Windows.Rect]::new(7,7,146,146),37,37)
 foreach ($el in $svg.svg.ChildNodes) {
  if ($el.LocalName -notin @('path','circle')) {continue}
  $fill=$null
  if($el.fill -and $el.fill -ne 'none'){$fill=Get-IconBrush $el.fill}
  $pen=$null
  if($el.stroke){
    $pen=[Windows.Media.Pen]::new((Get-IconBrush $el.stroke),[double]$el.'stroke-width')
    $pen.StartLineCap=$pen.EndLineCap='Round'
    $pen.LineJoin='Round'
  }
  if($el.LocalName -eq 'circle') {
   $dc.DrawEllipse($fill,$pen,[Windows.Point]::new($el.cx,$el.cy),$el.r,$el.r)
  }else{$dc.DrawGeometry($fill,$pen,[Windows.Media.Geometry]::Parse($el.d))}
 }
 $dc.Close()
 foreach ($sz in 16,20,24,32,40,48,64,96,128,256) {
  $vis=[Windows.Media.DrawingVisual]::new()
  $ctx=$vis.RenderOpen()
  $ctx.PushTransform([Windows.Media.ScaleTransform]::new($sz/160.0,$sz/160.0))
  $ctx.DrawDrawing($base.Drawing)
  $ctx.Pop()
  $ctx.Close()
  Write-IconPng $vis $sz $sz "$dir\$n-$sz.png"
 }
 foreach($scale in 1.0,0.2) {
  $off=if ($scale -eq 1.0){20}else{84}
  $y=if ($scale -eq 1.0){12}else{192}
  $sdc.PushTransform([Windows.Media.TranslateTransform]::new(($off+$ix*175),$y))
  $sdc.PushTransform([Windows.Media.ScaleTransform]::new($scale,$scale))
  $sdc.DrawDrawing($base.Drawing)
  $sdc.Pop()
  $sdc.Pop()
 }
 $sizes=16,20,24,32,40,48,64,96,128,256
 $buffer=[IO.MemoryStream]::new()
 $bw=[IO.BinaryWriter]::new($buffer)
 try {
  $bw.Write([uint16]0)
  $bw.Write([uint16]1)
  $bw.Write([uint16]$sizes.Count)
  $offset=6+16*$sizes.Count
  foreach($sz in $sizes) {
   $png=[IO.File]::ReadAllBytes("$dir\$n-$sz.png")
   $bw.Write([byte]($sz%256))
   $bw.Write([byte]($sz%256))
   $bw.Write([uint16]0)
   $bw.Write([uint16]1)
   $bw.Write([uint16]32)
   $bw.Write([uint32]$png.Length)
   $bw.Write([uint32]$offset)
   $offset+=$png.Length
  }
  foreach($sz in $sizes) { $bw.Write([IO.File]::ReadAllBytes("$dir\$n-$sz.png")) }
  $bw.Flush()
  [IO.File]::WriteAllBytes("$dir\$n.ico",$buffer.ToArray())
 } finally { $bw.Dispose(); $buffer.Dispose() }
 $ix++
}
$sdc.Close()
Write-IconPng $sheet 1075 244 "$dir\preview.png"