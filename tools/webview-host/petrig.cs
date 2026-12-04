// 桌宠「分件渲染」的数据层（第一阶段：读 pet.data.json + 把 base 部件合成一张静态图）。
//
// 为什么单独一个文件：宿主最终要变成"数据驱动"——C# 里只留通用引擎（读表 → 逐部件贴图 →
// 跑状态机），表情/姿态/说话全都是数据。这样以后加表情不用重编 exe。
// 本文件目前只做两件事：
//   1. PetRig.Load()    解析 .preview\pet.data.json（base / exprs / poses / talk / pivots / timing）
//   2. PetRig.ComposeBase()  把 base 部件按坐标合成一张位图（供 PetWindow 当静态形象用）
// 表情差分、姿态替换、眨眼遮罩、说话换嘴在后续步骤接入。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Web.Script.Serialization;

sealed class RigPart
{
    public string Name;
    public string Slot;
    public string File;
    public int X, Y, W, H;
}

/// <summary>表情差分的一条：replace/overlay/hide 三选一（与 pet.data.json 的 deltas 一一对应）。</summary>
sealed class RigDelta
{
    public string Name;
    public string File;
    public string Replaces;
    public string Overlays;
    public bool Hide;
    public int X, Y, W, H;
}

sealed class RigExpr
{
    public string Id;
    public readonly List<RigDelta> Deltas = new List<RigDelta>();
}

/// <summary>姿态（目前只有 sit）：整套部件表 + 用哪套枢轴。</summary>
sealed class RigPose
{
    public string Id;
    public string Pivot = "stand";
    public readonly List<RigPart> Parts = new List<RigPart>();
    /// <summary>这个姿态自己的说话嘴（没有就退回站姿那张）。</summary>
    public RigPart Talk;
}

/// <summary>枢轴点（画布坐标）。</summary>
sealed class RigPivot
{
    public double FeetX = 737, FeetY = 1405;
    public double HipX = 728, HipY = 1032;
    public double NeckX = 734, NeckY = 660;
    public double ShoulderLX = 844, ShoulderLY = 742;
    public double ShoulderRX = 644, ShoulderRY = 733;
}

/// <summary>绘制列表里的一项（base 部件 / 替换件 / 叠加件）。</summary>
sealed class RigItem
{
    public string Name;
    public string Slot;
    public string File;
    public int X, Y, W, H;
}

sealed class RigData
{
    public string SourcePath;
    public string Dir;
    public int CanvasW = 1536, CanvasH = 1536;
    public readonly List<RigPart> Base = new List<RigPart>();
    public readonly List<RigExpr> Exprs = new List<RigExpr>();
    public readonly List<RigPose> Poses = new List<RigPose>();
    public readonly Dictionary<string, RigPivot> Pivots = new Dictionary<string, RigPivot>(StringComparer.Ordinal);
    public bool HasTalk;
    /// <summary>说话嘴的部件（pet.data.json 的 talk.part）。</summary>
    public RigPart TalkPart;
    /// <summary>
    /// 说话嘴的纵向锚点，相对"当前 mouth 部件顶部"的偏移。
    /// 以前写死成站姿的 650；按部件相对算之后，换姿态/换取景都不用再改常数。
    /// </summary>
    public double TalkAnchorOffsetY = 16;
    /// <summary>坐姿能不能说话：需要 poses[].talk 素材（现在没有，所以是 false）。</summary>
    public bool SitTalk;
    // 主要时序（宿主状态机用；缺失时用这里的默认值）
    public double XfDefault = 0.16, MaskClose = 0.08, MaskOpen = 0.09, PoseDur = 0.28;
    public double PoseSquash = 0.03;
    public int LashDrop = 68, TalkRateMs = 90;
    /// <summary>脚底阴影的不透明度（pet.data.json 的 timing.shadowAlpha）。</summary>
    public double ShadowAlpha = 0.34;
    public double TalkSx = 1.0, TalkSy0 = 0.15, TalkSy1 = 1.0, TalkAnchorY = 650;
}

static class PetRig
{
    static object Get(Dictionary<string, object> d, string key)
    {
        object v;
        return d != null && d.TryGetValue(key, out v) ? v : null;
    }

    static double Num(object o, double fallback)
    {
        if (o == null) { return fallback; }
        try { return Convert.ToDouble(o, CultureInfo.InvariantCulture); }
        catch { return fallback; }
    }

    static int Int(object o, int fallback)
    {
        return (int)Math.Round(Num(o, fallback));
    }

    static string Str(object o)
    {
        return o == null ? "" : Convert.ToString(o, CultureInfo.InvariantCulture);
    }

    static Dictionary<string, object> Dict(object o)
    {
        return o as Dictionary<string, object>;
    }

    /// <summary>读 pet.data.json；解析不了就抛，让调用方决定退回旧形象。</summary>
    public static RigData Load(string jsonPath, Action<string> log)
    {
        string text = File.ReadAllText(jsonPath);
        object rootObj = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 }.Deserialize<object>(text);
        var root = Dict(rootObj);
        if (root == null) { throw new InvalidDataException("pet.data.json 根节点不是对象"); }

        var data = new RigData();
        data.SourcePath = jsonPath;
        data.Dir = Path.GetDirectoryName(Path.GetFullPath(jsonPath));

        object[] canvas = Get(root, "canvas") as object[];
        if (canvas != null && canvas.Length >= 2)
        {
            data.CanvasW = Int(canvas[0], data.CanvasW);
            data.CanvasH = Int(canvas[1], data.CanvasH);
        }

        object[] baseArr = Get(root, "base") as object[];
        if (baseArr != null)
        {
            foreach (object item in baseArr)
            {
                var p = Dict(item);
                if (p == null) { continue; }
                data.Base.Add(new RigPart
                {
                    Name = Str(Get(p, "name")),
                    Slot = Str(Get(p, "slot")),
                    File = Str(Get(p, "file")),
                    X = Int(Get(p, "x"), 0),
                    Y = Int(Get(p, "y"), 0),
                    W = Int(Get(p, "w"), 0),
                    H = Int(Get(p, "h"), 0),
                });
            }
        }

        object[] exprs = Get(root, "exprs") as object[];
        if (exprs != null)
        {
            foreach (object item in exprs)
            {
                var e = Dict(item);
                if (e == null) { continue; }
                var expr = new RigExpr { Id = Str(Get(e, "id")) };
                object[] deltas = Get(e, "deltas") as object[];
                if (deltas != null)
                {
                    foreach (object deltaObj in deltas)
                    {
                        var d = Dict(deltaObj);
                        if (d == null) { continue; }
                        expr.Deltas.Add(new RigDelta
                        {
                            Name = Str(Get(d, "name")),
                            File = Str(Get(d, "file")),
                            Replaces = Str(Get(d, "replaces")),
                            Overlays = Str(Get(d, "overlays")),
                            Hide = Get(d, "hide") is bool ? (bool)Get(d, "hide") : false,
                            X = Int(Get(d, "x"), 0),
                            Y = Int(Get(d, "y"), 0),
                            W = Int(Get(d, "w"), 0),
                            H = Int(Get(d, "h"), 0),
                        });
                    }
                }
                data.Exprs.Add(expr);
            }
        }

        object[] poses = Get(root, "poses") as object[];
        if (poses != null)
        {
            foreach (object item in poses)
            {
                var e = Dict(item);
                if (e == null) { continue; }
                var pose = new RigPose { Id = Str(Get(e, "id")), Pivot = Str(Get(e, "pivot")) };
                if (string.IsNullOrEmpty(pose.Pivot)) { pose.Pivot = "stand"; }
                object[] parts = Get(e, "parts") as object[];
                if (parts != null)
                {
                    foreach (object partObj in parts)
                    {
                        var p = Dict(partObj);
                        if (p == null) { continue; }
                        pose.Parts.Add(new RigPart
                        {
                            Name = Str(Get(p, "name")),
                            Slot = Str(Get(p, "slot")),
                            File = Str(Get(p, "file")),
                            X = Int(Get(p, "x"), 0),
                            Y = Int(Get(p, "y"), 0),
                            W = Int(Get(p, "w"), 0),
                            H = Int(Get(p, "h"), 0),
                        });
                    }
                }
                var poseTalk = Dict(Get(e, "talk"));
                if (poseTalk != null)
                {
                    pose.Talk = new RigPart
                    {
                        Name = Str(Get(poseTalk, "name")),
                        File = Str(Get(poseTalk, "file")),
                        X = Int(Get(poseTalk, "x"), 0),
                        Y = Int(Get(poseTalk, "y"), 0),
                        W = Int(Get(poseTalk, "w"), 0),
                        H = Int(Get(poseTalk, "h"), 0),
                    };
                    data.SitTalk = true;
                }
                data.Poses.Add(pose);
            }
        }

        // 说话嘴锚点：不再是绝对常量，改成"当前 mouth 部件顶部 + 偏移"。
        // 站姿 mouth 在 y=634、anchorY=650 → 偏移 16，视觉和以前一致。
        foreach (RigPart p in data.Base)
        {
            string slot = string.IsNullOrEmpty(p.Slot) ? p.Name : p.Slot;
            if (slot == "mouth")
            {
                data.TalkAnchorOffsetY = data.TalkAnchorY - p.Y;
                break;
            }
        }

        var pivots = Dict(Get(root, "pivots"));
        if (pivots != null)
        {
            foreach (string key in new[] { "stand", "sit" })
            {
                var p = Dict(Get(pivots, key));
                if (p == null) { continue; }
                var pivot = new RigPivot();
                ReadPoint(Get(p, "feet"), ref pivot.FeetX, ref pivot.FeetY);
                ReadPoint(Get(p, "hip"), ref pivot.HipX, ref pivot.HipY);
                ReadPoint(Get(p, "neck"), ref pivot.NeckX, ref pivot.NeckY);
                ReadPoint(Get(p, "shoulderL"), ref pivot.ShoulderLX, ref pivot.ShoulderLY);
                ReadPoint(Get(p, "shoulderR"), ref pivot.ShoulderRX, ref pivot.ShoulderRY);
                data.Pivots[key] = pivot;
            }
        }

        var talk = Dict(Get(root, "talk"));
        data.HasTalk = talk != null && Dict(Get(talk, "part")) != null;
        if (talk != null)
        {
            var tp = Dict(Get(talk, "part"));
            if (tp != null)
            {
                data.TalkPart = new RigPart
                {
                    Name = Str(Get(tp, "name")),
                    File = Str(Get(tp, "file")),
                    X = Int(Get(tp, "x"), 0),
                    Y = Int(Get(tp, "y"), 0),
                    W = Int(Get(tp, "w"), 0),
                    H = Int(Get(tp, "h"), 0),
                };
            }
            data.TalkSx = Num(Get(talk, "sx"), data.TalkSx);
            data.TalkSy0 = Num(Get(talk, "sy0"), data.TalkSy0);
            data.TalkSy1 = Num(Get(talk, "sy1"), data.TalkSy1);
            data.TalkAnchorY = Num(Get(talk, "anchorY"), data.TalkAnchorY);
        }

        var timing = Dict(Get(root, "timing"));
        if (timing != null)
        {
            data.XfDefault = Num(Get(timing, "xfDefault"), data.XfDefault);
            data.MaskClose = Num(Get(timing, "maskClose"), data.MaskClose);
            data.MaskOpen = Num(Get(timing, "maskOpen"), data.MaskOpen);
            data.PoseDur = Num(Get(timing, "poseDur"), data.PoseDur);
            data.PoseSquash = Num(Get(timing, "poseSquash"), data.PoseSquash);
            data.LashDrop = Int(Get(timing, "lashDrop"), data.LashDrop);
            data.TalkRateMs = Int(Get(timing, "talkRateMs"), data.TalkRateMs);
            data.ShadowAlpha = Num(Get(timing, "shadowAlpha"), data.ShadowAlpha);
        }

        var ids = new List<string>();
        foreach (RigExpr e in data.Exprs) { ids.Add(e.Id); }
        var poseIds = new List<string>();
        foreach (RigPose p in data.Poses) { poseIds.Add(p.Id + "/" + p.Pivot); }
        log(string.Format(
            "rig loaded from {0}: canvas {1}x{2}, base {3} parts, exprs [{4}], poses [{5}], talk {6}",
            jsonPath, data.CanvasW, data.CanvasH, data.Base.Count,
            string.Join("/", ids.ToArray()),
            string.Join("/", poseIds.ToArray()),
            data.HasTalk ? "yes" : "no"));
        return data;
    }

    static void ReadPoint(object value, ref double x, ref double y)
    {
        object[] arr = value as object[];
        if (arr == null || arr.Length < 2) { return; }
        x = Num(arr[0], x);
        y = Num(arr[1], y);
    }

    public static RigExpr FindExpr(RigData data, string id)
    {
        foreach (RigExpr e in data.Exprs)
        {
            if (string.Equals(e.Id, id, StringComparison.Ordinal)) { return e; }
        }
        return null;
    }

    public static RigPose FindPose(RigData data, string id)
    {
        foreach (RigPose p in data.Poses)
        {
            if (string.Equals(p.Id, id, StringComparison.Ordinal)) { return p; }
        }
        return null;
    }

    /// <summary>说话嘴（当绘制项用）。没有就返回 null。</summary>
    public static RigItem TalkPart(RigData data)
    {
        RigPart p = data.TalkPart;
        if (p == null || string.IsNullOrEmpty(p.File)) { return null; }
        return new RigItem
        {
            Name = p.Name, Slot = "mouth", File = p.File,
            X = p.X, Y = p.Y, W = p.W, H = p.H,
        };
    }

    public static RigPivot PivotOf(RigData data, string key)
    {
        RigPivot p;
        if (data.Pivots.TryGetValue(key, out p)) { return p; }
        if (data.Pivots.TryGetValue("stand", out p)) { return p; }
        return new RigPivot();
    }

    public static string PartPath(RigData data, RigPart part)
    {
        return PartPath(data, part.File);
    }

    public static string PartPath(RigData data, string file)
    {
        return Path.Combine(data.Dir, file.Replace('/', Path.DirectorySeparatorChar));
    }

    /// <summary>base 部件的包围盒（保证不同表情的取景一致）。</summary>
    public static Rectangle BaseBox(RigData data)
    {
        int minX = int.MaxValue, minY = int.MaxValue, maxX = int.MinValue, maxY = int.MinValue;
        foreach (RigPart p in data.Base)
        {
            if (p.X < minX) { minX = p.X; }
            if (p.Y < minY) { minY = p.Y; }
            if (p.X + p.W > maxX) { maxX = p.X + p.W; }
            if (p.Y + p.H > maxY) { maxY = p.Y + p.H; }
        }
        if (minX == int.MaxValue) { return new Rectangle(0, 0, data.CanvasW, data.CanvasH); }
        return Clamp(new Rectangle(minX, minY, maxX - minX, maxY - minY), data);
    }

    /// <summary>
    /// 所有部件（base + 各姿态 + 各表情差分）的并集。
    /// 坐姿比站姿宽得多（腿叉开），窗口必须按并集取景，否则坐下时身体会被窗口裁掉。
    /// </summary>
    public static Rectangle UnionBox(RigData data)
    {
        int minX = int.MaxValue, minY = int.MaxValue, maxX = int.MinValue, maxY = int.MinValue;
        Action<int, int, int, int> add = delegate(int x, int y, int w, int h)
        {
            if (w <= 0 || h <= 0) { return; }
            if (x < minX) { minX = x; }
            if (y < minY) { minY = y; }
            if (x + w > maxX) { maxX = x + w; }
            if (y + h > maxY) { maxY = y + h; }
        };
        foreach (RigPart p in data.Base) { add(p.X, p.Y, p.W, p.H); }
        foreach (RigPose pose in data.Poses)
        {
            foreach (RigPart p in pose.Parts) { add(p.X, p.Y, p.W, p.H); }
        }
        foreach (RigExpr e in data.Exprs)
        {
            foreach (RigDelta d in e.Deltas) { add(d.X, d.Y, d.W, d.H); }
        }
        if (minX == int.MaxValue) { return new Rectangle(0, 0, data.CanvasW, data.CanvasH); }
        return Clamp(new Rectangle(minX, minY, maxX - minX, maxY - minY), data);
    }

    static Rectangle Clamp(Rectangle box, RigData data)
    {
        int x0 = Math.Max(0, Math.Min(box.X, data.CanvasW - 1));
        int y0 = Math.Max(0, Math.Min(box.Y, data.CanvasH - 1));
        int x1 = Math.Max(x0 + 1, Math.Min(box.Right, data.CanvasW));
        int y1 = Math.Max(y0 + 1, Math.Min(box.Bottom, data.CanvasH));
        return new Rectangle(x0, y0, x1 - x0, y1 - y0);
    }

    /// <summary>把一组部件做成绘制列表（姿态的整套部件也走这里）。</summary>
    public static List<RigItem> BuildListFromParts(IEnumerable<RigPart> parts)
    {
        var list = new List<RigItem>();
        foreach (RigPart p in parts)
        {
            list.Add(new RigItem
            {
                Name = p.Name,
                Slot = string.IsNullOrEmpty(p.Slot) ? p.Name : p.Slot,
                File = p.File, X = p.X, Y = p.Y, W = p.W, H = p.H,
            });
        }
        return list;
    }

    /// <summary>按 z 序建绘制列表：base → 替换（就地/追加）→ 叠加（目标之后/追加）→ 去掉 hide 的部件。</summary>
    public static List<RigItem> BuildList(RigData data, RigExpr expr)
    {
        var list = BuildListFromParts(data.Base);
        if (expr == null) { return list; }

        foreach (RigDelta d in expr.Deltas)
        {
            if (d.Hide || string.IsNullOrEmpty(d.Replaces)) { continue; }
            var item = new RigItem
            {
                Name = d.Name, Slot = d.Replaces, File = d.File,
                X = d.X, Y = d.Y, W = d.W, H = d.H,
            };
            int i = list.FindIndex(x => x.Name == d.Replaces);
            if (i >= 0) { list[i] = item; } else { list.Add(item); }
        }
        foreach (RigDelta d in expr.Deltas)
        {
            if (d.Hide || string.IsNullOrEmpty(d.Overlays)) { continue; }
            var item = new RigItem
            {
                Name = d.Name, Slot = "ov:" + d.Overlays + ":" + d.Name, File = d.File,
                X = d.X, Y = d.Y, W = d.W, H = d.H,
            };
            int i = list.FindIndex(x => x.Name == d.Overlays);
            if (i >= 0) { list.Insert(i + 1, item); } else { list.Add(item); }
        }
        foreach (RigDelta d in expr.Deltas)
        {
            if (!d.Hide) { continue; }
            string name = d.Name;
            list.RemoveAll(x => x.Name == name);
        }
        return list;
    }

    /// <summary>
    /// 把列表合成位图。box 给了就按它裁（不同表情取景一致），否则按实际绘制的范围裁；
    /// expr 为 null 表示 base（中性）。
    /// </summary>
    public static Bitmap Compose(RigData data, RigExpr expr, Rectangle? box, Action<string> log)
    {
        var canvas = new Bitmap(data.CanvasW, data.CanvasH, PixelFormat.Format32bppPArgb);
        try
        {
            List<RigItem> list = BuildList(data, expr);
            int drawn = 0;
            int minX = int.MaxValue, minY = int.MaxValue, maxX = int.MinValue, maxY = int.MinValue;
            using (var g = Graphics.FromImage(canvas))
            {
                g.Clear(Color.Transparent);
                g.CompositingMode = CompositingMode.SourceOver;
                g.CompositingQuality = CompositingQuality.HighQuality;
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.PixelOffsetMode = PixelOffsetMode.Half;
                foreach (RigItem item in list)
                {
                    string path = PartPath(data, item.File);
                    if (!File.Exists(path))
                    {
                        log("rig: 缺部件文件 " + item.File);
                        continue;
                    }
                    using (var img = Image.FromFile(path))
                    {
                        // 1:1，不缩放（部件尺寸就是它自己的 bbox）
                        g.DrawImage(img, new Rectangle(item.X, item.Y, item.W, item.H));
                    }
                    drawn++;
                    if (item.X < minX) { minX = item.X; }
                    if (item.Y < minY) { minY = item.Y; }
                    if (item.X + item.W > maxX) { maxX = item.X + item.W; }
                    if (item.Y + item.H > maxY) { maxY = item.Y + item.H; }
                }
            }

            Rectangle crop;
            if (box.HasValue) { crop = Clamp(box.Value, data); }
            else if (drawn > 0) { crop = Clamp(new Rectangle(minX, minY, maxX - minX, maxY - minY), data); }
            else
            {
                log("rig: 没有可画的部件");
                Bitmap empty = canvas;
                canvas = null;
                return empty;
            }

            Bitmap result = canvas.Clone(crop, PixelFormat.Format32bppPArgb);
            log(string.Format("rig composed {0}: {1} 部件 → {2}x{3} @ {4},{5}",
                expr == null ? "(base)" : "(" + expr.Id + ")", drawn,
                result.Width, result.Height, crop.X, crop.Y));
            return result;
        }
        finally
        {
            if (canvas != null) { canvas.Dispose(); }
        }
    }

    /// <summary>base 静态图：按"所有姿态的并集"裁，坐姿才不会被裁掉。</summary>
    public static Bitmap ComposeBase(RigData data, bool crop, Action<string> log)
    {
        return Compose(data, null, crop ? UnionBox(data) : (Rectangle?)null, log);
    }
}
