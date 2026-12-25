using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;

sealed class Widget : Window
{
    readonly Tray tray;
    readonly Border frame=new();
    readonly StackPanel items=new();
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr hwnd,int index);
    [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr hwnd,int index,int value);

    internal Widget(Tray source)
    {
        tray=source;
        Title="AI usage widget";
        WindowStyle=WindowStyle.None;
        ResizeMode=ResizeMode.NoResize;
        AllowsTransparency=true;
        Background=Brushes.Transparent;
        ShowInTaskbar=false;
        ShowActivated=false;
        SizeToContent=SizeToContent.WidthAndHeight;
        Content=frame;
        frame.Child=items;
        Cursor=Cursors.SizeAll;
        MouseLeftButtonDown+=(_,e)=>{
            if(e.ClickCount==2) { tray.Open(false); return; }
            var start=new Point(Left,Top);
            if(e.LeftButton==MouseButtonState.Pressed) DragMove();
            if(start!=new Point(Left,Top)) tray.Apply(tray.Settings with {X=Left,Y=Top});
        };
        var popup=new System.Windows.Controls.Primitives.Popup {
            AllowsTransparency=true, StaysOpen=false, Placement=System.Windows.Controls.Primitives.PlacementMode.MousePoint
        };
        var actions=new StackPanel();
        var surface=new Border { Background=Rings.Paint("#101827"), CornerRadius=new CornerRadius(12),
            Padding=new Thickness(5), Child=actions };
        popup.Child=surface;
        Button ActionButton(string label, Action action)
        {
            var button=new Button {Content=label,Style=tray.ButtonStyle,Margin=new Thickness(2),MinWidth=140};
            button.Click+=(_,_)=>{ popup.IsOpen=false; action(); };
            actions.Children.Add(button);
            return button;
        }
        ActionButton("Hide widget",()=>tray.Apply(tray.Settings with {Hidden=true}));
        var refresh=ActionButton("Refresh",tray.Refresh);
        ActionButton("Settings",()=>tray.Open(true));
        popup.Opened+=(_,_)=>refresh.IsEnabled=!tray.Busy;
        MouseRightButtonUp+=(_,_)=>popup.IsOpen=true;
        PreviewKeyDown+=(_,e)=>{
            if(e.Key==Key.System && e.SystemKey==Key.F4) {
                e.Handled=true;
                tray.Apply(tray.Settings with {Hidden=true});
            }
        };
    }

    static TextBlock Text(string text, double size, string color="#EFF6FF") =>
        new(){Text=text,FontSize=size,Foreground=Rings.Paint(color),Margin=new Thickness(0,1,0,1),
            TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=245};

    internal void Render()
    {
        var o=tray.Settings;
        if(o.Hidden) { Hide(); return; }
        items.Children.Clear();
        items.Orientation=o.Vertical?Orientation.Vertical:Orientation.Horizontal;
        bool light=o.Light && !o.Transparent;
        frame.Background=o.Transparent?Brushes.Transparent:Rings.Paint(light?"#F1F5F9":"#EB101827");
        frame.BorderBrush=o.Transparent?Brushes.Transparent:Rings.Paint("#53657E");
        frame.BorderThickness=new Thickness(1);
        frame.Padding=new Thickness(5);
        frame.CornerRadius=new CornerRadius(o.Mode=="Compact"?o.Size/2+12:22);
        foreach(var id in o.Order) {
            var a=tray.Agents[id];
            var row=new StackPanel{Orientation=Orientation.Horizontal};
            var cell=new Border{Child=row,Margin=new Thickness(6),CornerRadius=new CornerRadius(o.Size/2+3),
                Background=o.Mode=="Compact"||o.Transparent?Brushes.Transparent:Rings.Paint(light?"#FFFFFF":"#213049")};
            var image=new Image{Source=Rings.Draw(id,a.Data,o,lightSurface:light),Width=o.Size,Height=o.Size};
            RenderOptions.SetBitmapScalingMode(image,BitmapScalingMode.HighQuality);
            row.Children.Add(image);
            if(o.Mode!="Compact") {
                var labels=new StackPanel{VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(9,3,15,3)};
                var title=Text(a.Data?.Model??id,15);
                title.FontWeight=FontWeights.SemiBold;
                labels.Children.Add(title);
                if(o.Mode=="Expanded") {
                    var data=a.Data;
                    labels.Children.Add(Text(data==null?a.Caption:a.EffortLabel,12,"#B7C9E4"));
                    string session=data?.Unlimited==true?"No limit":Percent(data?.Session);
                    labels.Children.Add(Text($"5h {session}   ·   Week {Percent(data?.Week)} left",12));
                }
                if(light) foreach(TextBlock label in labels.Children) label.Foreground=Rings.Paint("#172338");
                if(o.Transparent) {
                    foreach(TextBlock label in labels.Children)
                        label.Effect=new System.Windows.Media.Effects.DropShadowEffect{ShadowDepth=1,BlurRadius=4};
                }
                row.Children.Add(labels);
            }
            var tip=new StackPanel();
            var heading=Text(id+"  ·  "+(a.Data?.Model??"Usage"),15);
            heading.FontWeight=FontWeights.SemiBold;
            tip.Children.Add(heading);
            tip.Children.Add(Text(a.Data==null?a.Caption:a.EffortLabel,13,"#BACAE0"));
            void QuotaLine(string name,Quota? q,string color,bool unlimited=false)
            {
                var line=new StackPanel{Orientation=Orientation.Horizontal,Margin=new Thickness(0,6,0,0)};
                line.Children.Add(Text("●  ",13,color));
                line.Children.Add(Text(name+"   "+(unlimited?"No limit":q==null?"Unavailable":$"{q.Used:0.#}% used   ·   {Percent(q)} left"),13));
                tip.Children.Add(line);
                if(q?.Reset!=null) tip.Children.Add(Text("      Resets "+q.Time,12,"#BACAE0"));
            }
            if(a.Data!=null) {
                QuotaLine("5h",a.Data.Session,o.Session,a.Data.Unlimited);
                QuotaLine("Weekly",a.Data.Week,o.Weekly);
                if(a.Error!=null) tip.Children.Add(Text($"Stale since {a.Last:t} · {a.Error}",12,"#FFC679"));
            }
            var footer=Text(tray.Busy?"Checking usage…":$"Next refresh   {tray.Next:t}",12,"#BACAE0");
            footer.Margin=new Thickness(0,9,0,0);
            tip.Children.Add(footer);
            cell.ToolTip=new ToolTip{Content=tip,Background=Rings.Paint("#101827"),BorderBrush=Rings.Paint("#53657E"),Padding=new Thickness(14,10,14,10)};
            ToolTipService.SetInitialShowDelay(cell,160);
            ToolTipService.SetShowDuration(cell,60000);
            items.Children.Add(cell);
        }
        Topmost=o.Pinned;
        frame.Measure(new Size(double.PositiveInfinity,double.PositiveInfinity));
        var size=frame.DesiredSize;
        var area=SystemParameters.WorkArea;
        double x=o.X??area.Right-size.Width-24, y=o.Y??area.Top+24;
        if(!new Rect(SystemParameters.VirtualScreenLeft,SystemParameters.VirtualScreenTop,
            SystemParameters.VirtualScreenWidth,SystemParameters.VirtualScreenHeight).Contains(new Point(x+24,y+24))) {
            x=area.Left+24; y=area.Top+24;
        }
        if(area.Contains(new Point(x+12,y+12))) {
            x=Math.Clamp(x,area.Left,Math.Max(area.Left,area.Right-size.Width));
            y=Math.Clamp(y,area.Top,Math.Max(area.Top,area.Bottom-size.Height));
        }
        Left=x; Top=y;
        if(!IsVisible) Show();
        var handle=new WindowInteropHelper(this).Handle;
        const int exStyle=-20, transparent=0x20;
        int style=GetWindowLong(handle,exStyle);
        SetWindowLong(handle,exStyle,o.PassThrough?style|transparent:style&~transparent);
    }
    static string Percent(Quota? q)=>q==null?"—":$"{q.Left:0.#}%";
}
