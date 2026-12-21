using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using Forms = System.Windows.Forms;

public partial class UsagePanel : Window
{
    readonly Tray tray;
    bool editing;
    internal UsagePanel(Tray source)
    {
        tray=source;
        InitializeComponent();
        SizeChanged += (_,_)=>Fit();
        Closing += (_,e)=> { if(!Dispatcher.HasShutdownStarted && IsVisible) { e.Cancel=true; Hide(); } };
        KeyDown += (_,e)=>{ if(e.Key==Key.Escape) { if(moving>=0) CancelMove(); else Hide(); } };
        Deactivated += (_,_)=>{ if(!editing) Hide(); };
    }
    internal void Open(bool settings)
    {
        editing=settings;
        Render();
        Show();
        Activate();
        Fit();
    }
    void Fit()
    {
        if(!IsVisible) return;
        if(!IsMeasureValid) UpdateLayout();
        var area=SystemParameters.WorkArea;
        Left=area.Right-ActualWidth-12;
        Top=Math.Max(area.Top,area.Bottom-ActualHeight-12);
    }
    void Drag(object sender,MouseButtonEventArgs e) { if(e.LeftButton==MouseButtonState.Pressed) DragMove(); }
    void ClosePanel(object sender,RoutedEventArgs e)=>Hide();
    void Toggle(object sender,RoutedEventArgs e) { editing=!editing; Render(); Fit(); }
    void Refresh(object sender,RoutedEventArgs e)=>tray.Refresh();
    void Reset(object sender,RoutedEventArgs e)=>Apply(new());
    void Apply(Options next)=>tray.Apply(next);
    void LayoutChoice(object sender,RoutedEventArgs e)
    {
        var choice=(RadioButton)sender;
        var value=(string)choice.Content;
        var o=tray.Settings;
        Apply(choice.GroupName=="Mode" ? o with {Mode=value} : o with {Vertical=value=="Vertical"});
    }
    void SizeKey(object sender,KeyEventArgs e)
    {
        if(e.Key==Key.Enter) { CommitSize(); PixelSize.SelectAll(); e.Handled=true; }
        if(e.Key==Key.Escape) { PixelSize.Text=tray.Settings.Size.ToString(); e.Handled=true; }
    }
    void SaveSize(object sender,KeyboardFocusChangedEventArgs e)=>CommitSize();
    internal void CommitSize()
    {
        if(int.TryParse(PixelSize.Text,out int size) && Options.ValidSize(size) && size!=tray.Settings.Size)
            Apply(tray.Settings with {Size=size});
        PixelSize.Text=tray.Settings.Size.ToString();
    }
    void Change(object sender,RoutedEventArgs e)
    {
        var o=tray.Settings;
        Apply(((Button)sender).Name switch {
            nameof(Backdrop)=>o with {Transparent=!o.Transparent},
            nameof(Pin)=>o with {Pinned=!o.Pinned},
            nameof(Pass)=>o with {PassThrough=!o.PassThrough},
            _=>o with {Hidden=!o.Hidden}
        });
    }
    void Choose(object sender,RoutedEventArgs e)
    {
        var o=tray.Settings;
        bool outer=sender==Outer;
        using var picker=new Forms.ColorDialog { FullOpen=true,
            Color=System.Drawing.ColorTranslator.FromHtml(outer?o.Session:o.Weekly) };
        if(picker.ShowDialog()!=Forms.DialogResult.OK) return;
        var hex=$"#{picker.Color.R:X2}{picker.Color.G:X2}{picker.Color.B:X2}";
        Apply(outer ? o with {Session=hex} : o with {Weekly=hex});
    }
    static TextBlock Label(string text,double size=13,string color="#A9BBD3") =>
        new(){Text=text,FontSize=size,Foreground=Rings.Paint(color),TextTrimming=TextTrimming.CharacterEllipsis,
            Margin=new Thickness(0,1,0,1),VerticalAlignment=VerticalAlignment.Center};

    static StackPanel Swatch(string name,string color)
    {
        var box=new StackPanel{Orientation=Orientation.Horizontal};
        box.Children.Add(new Border{Width=14,Height=14,Background=Rings.Paint(color),CornerRadius=new CornerRadius(7),
            BorderBrush=Brushes.Gray,BorderThickness=new Thickness(1),Margin=new Thickness(0,0,7,0)});
        box.Children.Add(Label(name+"  "+color,13,"#E0ECFD"));
        return box;
    }

    internal void Render()
    {
        var o=tray.Settings;
        if(!PixelSize.IsKeyboardFocused) PixelSize.Text=o.Size.ToString();
        foreach(var child in LayoutChoices.Children)
            if(child is RadioButton choice)
                choice.IsChecked=(string)choice.Content==(choice.GroupName=="Mode"?o.Mode:o.Vertical?"Vertical":"Horizontal");
        Backdrop.Content=o.Transparent?"Transparent":"Dark background";
        Pin.Content="Always on top · "+(o.Pinned?"On":"Off");
        Pass.Content="Click-through · "+(o.PassThrough?"On":"Off");
        VisibleButton.Content=o.Hidden?"Show widget":"Hide widget";
        Edit.Content=editing?"Done":"Settings";
        ColorsPanel.Visibility=editing?Visibility.Visible:Visibility.Collapsed;
        Outer.Content=Swatch("Session",o.Session);
        Inner.Content=Swatch("Weekly",o.Weekly);
        Status.Text=tray.Busy?"Checking usage…":$"Next refresh  {tray.Next:t}";
        RefreshButton.IsEnabled=!tray.Busy;
        if(moving>=0) return;
        Rows.Children.Clear();
        for(int i=0;i<o.Order.Length;i++) AddRow(i);
    }
    int moving=-1;
    Point origin;
    internal void BeginMove(int index,Point point)
    {
        origin=point;
        moving=index;
        var card=(Border)Rows.Children[index];
        Panel.SetZIndex(card,1);
        card.Background=Rings.Paint("#304864");
    }
    int Target(Point point)
    {
        if(!new Rect(Rows.RenderSize).Contains(point)) return moving;
        return Math.Clamp((int)(point.Y/Rows.ActualHeight*Rows.Children.Count),0,Rows.Children.Count-1);
    }
    internal void PreviewMove(Point point)
    {
        if(moving<0) return;
        int target=Target(point);
        double step=Rows.ActualHeight/Rows.Children.Count;
        for(int i=0;i<Rows.Children.Count;i++) {
            double offset=i==moving ? Math.Clamp(point.Y-origin.Y,-moving*step,(Rows.Children.Count-1-moving)*step)
                : i>moving && i<=target ? -step : i<moving && i>=target ? step : 0;
            Rows.Children[i].RenderTransform=new TranslateTransform(0,offset);
        }
    }
    void CancelMove()
    {
        if(moving<0) return;
        var card=Rows.Children[moving];
        moving=-1;
        if(card.IsMouseCaptured) card.ReleaseMouseCapture();
        Render();
    }
    internal void EndMove(Point point)
    {
        if(moving<0) return;
        int from=moving, to=Target(point);
        CancelMove();
        if(from==to) return;
        var order=new System.Collections.Generic.List<string>(tray.Settings.Order);
        var item=order[from];
        order.RemoveAt(from);
        order.Insert(to,item);
        Apply(tray.Settings with {Order=order.ToArray()});
    }
    void AddRow(int index)
    {
        var o=tray.Settings;
        var a=tray.Agents[o.Order[index]];
        var data=a.Data;
        var row=new DockPanel();
        var card=new Border{Background=Rings.Paint("#1B273B"),CornerRadius=new CornerRadius(12),
            Padding=new Thickness(12,10,12,10),Margin=new Thickness(0,9,0,0),Child=row};
        Rows.Children.Add(card);
        var image=new Image{Source=Rings.Draw(a.Id,data,o),Width=54,Height=54,Margin=new Thickness(0,0,13,0)};
        row.Children.Add(image);
        if(editing) {
            var grip=new System.Windows.Controls.Primitives.UniformGrid{
                Columns=2,Rows=3,Width=16,Height=24,VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(12,0,4,0)};
            for(int i=0;i<6;i++) grip.Children.Add(new System.Windows.Shapes.Ellipse{
                Width=4,Height=4,Fill=Rings.Paint("#A9BBD3")});
            DockPanel.SetDock(grip,Dock.Right);
            row.Children.Add(grip);
            card.Cursor=Cursors.SizeNS;
            card.MouseLeftButtonDown+=(_,e)=>{
                if(card.CaptureMouse()) BeginMove(index,e.GetPosition(Rows));
            };
            card.MouseMove+=(_,e)=>{
                if(card.IsMouseCaptured) PreviewMove(e.GetPosition(Rows));
            };
            card.MouseLeftButtonUp+=(_,e)=>{
                if(card.IsMouseCaptured) EndMove(e.GetPosition(Rows));
            };
            card.LostMouseCapture+=(_,_)=>CancelMove();
        }
        var details=new StackPanel{VerticalAlignment=VerticalAlignment.Center};
        row.Children.Add(details);
        var title=Label(a.Id,15,"#F1F6FF");
        title.FontWeight=FontWeights.SemiBold;
        details.Children.Add(title);
        details.Children.Add(Label(a.Caption));
        if(data==null || editing) return;
        void Line(string name,Quota? quota,string color,bool unlimited=false)
        {
            var line=new DockPanel{Margin=new Thickness(0,3,0,0)};
            line.Children.Add(Label("●  ",12,color));
            var value=Label(name+"  "+(unlimited?"No limit":quota==null?"N/A":$"{quota.Used:0.#}% used"),12,"#E4EDF9");
            value.Width=125;
            line.Children.Add(value);
            line.Children.Add(Label(quota?.Reset==null ? "" : "Resets "+quota.Time,12));
            details.Children.Add(line);
        }
        Line("5h",data.Session,o.Session,data.Unlimited);
        Line("Week",data.Week,o.Weekly);
        if(a.Error!=null) details.Children.Add(Label($"Stale since {a.Last:t} · {a.Error}",12,"#FDC28D"));
    }
}
