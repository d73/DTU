using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Runtime.InteropServices;
using Drawing = System.Drawing;

static class Rings
{
    static readonly BitmapSource Claude = LoadLogo("Claude");
    static readonly BitmapSource Codex = LoadLogo("Codex");
    static readonly BitmapSource Gemini = LoadLogo("Gemini");

    static BitmapSource LoadLogo(string name)
    {
        var logo = new BitmapImage();
        logo.BeginInit();
        logo.UriSource = new Uri($"pack://application:,,,/Logos/{name}.png");
        logo.DecodePixelWidth = 128;
        logo.CacheOption = BitmapCacheOption.OnLoad;
        logo.EndInit();
        logo.Freeze();
        return logo;
    }

    public static BitmapSource Decode(byte[] bytes)
    {
        using var stream = new System.IO.MemoryStream(bytes);
        var image = new BitmapImage();
        image.BeginInit();
        image.StreamSource = stream;
        image.CacheOption = BitmapCacheOption.OnLoad;
        image.DecodePixelWidth = 128;
        image.EndInit();
        image.Freeze();
        return image;
    }

    static BitmapSource? Custom(string id, Options options)
    {
        if (!options.Icons.TryGetValue(id, out var encoded)) return null;
        try { return Decode(Convert.FromBase64String(encoded)); }
        catch (Exception) { return null; }
    }

    public static SolidColorBrush Paint(string hex) => new((Color)ColorConverter.ConvertFromString(hex));

    public static BitmapSource Draw(string id, Reading? reading, Options options, bool small=false, bool lightSurface=false)
    {
        var visual = new DrawingVisual();
        using (var dc = visual.RenderOpen())
        {
            var center = new Point(32,32);
            RenderOptions.SetBitmapScalingMode(visual, BitmapScalingMode.HighQuality);
            void Ring(double radius, double width, string color, double? left)
            {
                dc.DrawEllipse(null,new Pen(Paint("#394961"),width),center,radius,radius);
                var pen = new Pen(Paint(color),width);
                if (left == null) {
                    pen.Brush = Paint("#8291A8");
                    pen.DashStyle = new DashStyle(new double[]{0.65,1.1},0);
                    dc.DrawEllipse(null,pen,center,radius,radius);
                } else if (left >= 100) dc.DrawEllipse(null,pen,center,radius,radius);
                else if (left > 0) {
                    double angle = left.Value * Math.PI / 50;
                    var path = new StreamGeometry();
                    using (var g = path.Open()) {
                        g.BeginFigure(new Point(32,32-radius),false,false);
                        g.ArcTo(new Point(32+radius*Math.Sin(angle),32-radius*Math.Cos(angle)),
                            new Size(radius,radius),0,left>50,SweepDirection.Clockwise,true,false);
                    }
                    dc.DrawGeometry(null,pen,path);
                }
            }
            double? Value(Quota? q) => options.ShowUsed ? q?.Used : q?.Left;
            Ring(29,small?5:4,options.Session,reading?.Unlimited == true ? 100 : Value(reading?.Session));
            Ring(21.8,6,options.Weekly,Value(reading?.Week));
            var custom = Custom(id, options);
            var logo = custom ?? (id switch { "Claude" => Claude, "Codex" => Codex, _ => Gemini });
            double width = Math.Min(32,32.0 * logo.PixelWidth / logo.PixelHeight);
            double height = width * logo.PixelHeight / logo.PixelWidth;
            var bounds = new Rect(32 - width / 2, 32 - height / 2, width, height);
            if (custom == null && id == "Codex" && !lightSurface) {
                // Keep the original knot's alpha, including the cutouts, and tint it white.
                dc.PushOpacityMask(new ImageBrush(logo));
                dc.DrawRectangle(Brushes.White, null, bounds);
                dc.Pop();
            } else dc.DrawImage(logo, bounds);
        }
        var image = new RenderTargetBitmap(64,64,96,96,PixelFormats.Pbgra32);
        image.Render(visual);
        return image;
    }

    [DllImport("user32.dll")]
    static extern bool DestroyIcon(IntPtr handle);
    public static Drawing.Icon Icon(BitmapSource source)
    {
        using var bitmap = new Drawing.Bitmap(64,64,Drawing.Imaging.PixelFormat.Format32bppPArgb);
        var data = bitmap.LockBits(new Drawing.Rectangle(0,0,64,64), Drawing.Imaging.ImageLockMode.WriteOnly, bitmap.PixelFormat);
        try { source.CopyPixels(Int32Rect.Empty,data.Scan0,64*data.Stride,data.Stride); }
        finally { bitmap.UnlockBits(data); }
        var handle = bitmap.GetHicon();
        try { return (Drawing.Icon)Drawing.Icon.FromHandle(handle).Clone(); }
        finally { DestroyIcon(handle); }
    }
}
