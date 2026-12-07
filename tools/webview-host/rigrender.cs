// 桌宠「分件动画」：把 pet.data.json 里的部件表按预览页同一套规则逐帧合成。
//
// 与 rig/preview.html 的对应关系（保证手感一致）：
//   呼吸/摆动/头/眨眼/口型/表情过渡/姿态过渡 的算法与常量都来自 pet.data.json 的 timing/pivots。
//   合成在 1536×1536 的离屏画布上做（和预览的 canvas 一致），再整体缩放到窗口里 —— 这样
//   部件的旋转/压扁只需要在画布坐标里算，不用关心窗口缩放。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;

/// <summary>一帧的输入（由宿主算好：呼吸相位、眨眼、口型……）。</summary>
sealed class RigViz
{
    public double Breath;      // 0..1
    public double Sway;        // 度（绕脚底）
    public double HeadTilt;    // 度（绕颈）
    public double HeadY;       // px
    public double HairLag;     // 度
    public double EyeX, EyeY;  // px
    public double Blink;       // 0..1
    public double MouthK;      // 0..1（说话时）
    public bool Talking;
    public double Squash = 1;  // 纵向倍率（1 = 正常）
    // 走位（窗口在滑行时）：相位驱动摆腿/摆臂/起伏/前倾（和预览页同一套）
    public bool Walking;
    public double WalkPhase;   // 弧度
    public double WalkDir = 1; // +1 往右 / -1 往左
    // 朝向：1 = 原样（朝左），-1 = 镜像（朝右）；转身过程会在 1 → 0 → -1 之间扫
    public double Facing = 1;
    public double TurnDip;     // 转身时顺势下沉的像素
}

/// <summary>轻量二阶阻尼钟摆（帧率无关）：给后发/呆毛/衣摆提供自然惯性。</summary>
sealed class RigPendulum
{
    public double Angle;      // 当前摆角（度）
    public double Velocity;   // 角速度
    public double Stiffness = 38.0;
    public double Damping = 6.5;
    public double Gain = 1.0; // 摆动幅度权重（呆毛/挂件 1.0，后发 0.75，衣摆 0.4）
    public double MaxAngle = 18.0;

    public void Step(double dt, double impulse)
    {
        if (dt <= 0 || dt > 0.1) { dt = 0.016; }
        double acc = -Stiffness * Angle - Damping * Velocity + impulse * Gain;
        Velocity += acc * dt;
        Angle += Velocity * dt;
        if (Angle > MaxAngle) { Angle = MaxAngle; Velocity *= -0.3; }
        else if (Angle < -MaxAngle) { Angle = -MaxAngle; Velocity *= -0.3; }
    }
}

sealed class RigAnimator
{
    readonly RigData _d;
    readonly Action<string> _log;
    readonly Bitmap _canvas;
    readonly Dictionary<string, Image> _imgs = new Dictionary<string, Image>(StringComparer.Ordinal);
    // 镜像用的部件副本（朝右走时整张图镜像：位置和图像都翻，不用 Graphics.ScaleTransform，
    // 否则每帧都走 GDI+ 的缩放路径，实测掉到 30fps）
    readonly Dictionary<string, Bitmap> _mirrored = new Dictionary<string, Bitmap>(StringComparer.Ordinal);
    readonly Dictionary<string, List<RigItem>> _lists = new Dictionary<string, List<RigItem>>(StringComparer.Ordinal);

    readonly List<RigItem> _baseList;
    readonly List<RigItem> _sitList;   // 可能是 null
    readonly Rectangle _rawBox;        // 紧凑外接框（角色本体视觉宽高基准）
    readonly Rectangle _box;           // 带安全透明留白的离屏画布框（防拉伸/钟摆裁切）
    readonly double _headCenterXFrac;         // 角色头部/躯干视觉中心占 _box.Width 的比例（原朝向）
    readonly double _headCenterXFracMirrored; // 镜像朝右时头部视觉中心占 _box.Width 的比例
    readonly RigItem _talkMouth;
    readonly RigItem _sitTalk;   // 坐姿自己的说话嘴（数据里有才有）
    readonly RigPivot _pivStand, _pivSit;

    const string SitPoseId = "sit";

    public string ExprId = "";
    public bool Sitting;          // 已经稳定落到的姿态
    public bool PoseTargetSit;    // 目标姿态（过渡期间就先改这个，避免每帧重启过渡）

    List<RigItem> _cur;

    // 表情过渡（淡化）
    bool _xf;
    List<RigItem> _xfFrom, _xfTo;
    double _xfT, _xfDur = 0.16;

    // 表情过渡（眨眼遮罩）
    bool _mask;
    int _maskPhase;          // 0 闭眼 / 1 睁眼
    double _maskT;
    List<RigItem> _maskPending;

    // 姿态过渡（连续 sitK 高度过渡 + 极短 ≤0.06s 混合窗口 + 枢轴插值，消除全程鬼影）
    bool _pxf;
    List<RigItem> _pxfFrom, _pxfTo;
    double _pxfT, _pxfDur = 0.28;
    bool _poseSitTo;
    double _sitK;                 // 0 = 站，1 = 坐
    double _poseOffsetY;          // 过渡期蓄力/升降偏移（画布 px）
    double _poseSquash = 1.0;     // 过渡期蓄力压扁
    bool _poseSwapped;
    bool _poseLanded;

    // 二阶弹性压扁弹簧（落地/坐下/站起/戳一下/小蹦 Q 弹回弹）
    double _squashPos = 1.0;
    double _squashVel;

    // 二阶阻尼钟摆物理：后发 / 呆毛与发饰 / 衣摆
    readonly RigPendulum _pendHair = new RigPendulum { Stiffness = 38.0, Damping = 6.5, Gain = 0.75, MaxAngle = 18.0 };
    readonly RigPendulum _pendAccent = new RigPendulum { Stiffness = 44.0, Damping = 5.8, Gain = 1.0, MaxAngle = 20.0 };
    readonly RigPendulum _pendHem = new RigPendulum { Stiffness = 32.0, Damping = 7.2, Gain = 0.4, MaxAngle = 10.0 };
    double _breezeTime;
    double _pendingImpulse;

    public RigAnimator(RigData data, Action<string> log)
    {
        _d = data;
        _log = log ?? delegate { };
        _baseList = PetRig.BuildList(data, null);
        // 取景按"所有姿态的并集"：坐姿比站姿宽得多，只按 base 会把她裁掉
        _rawBox = PetRig.UnionBox(data);
        // 顶部增加 16% 高度、左右各增加 8% 宽度的透明安全留白，底部紧贴脚底不变，
        // 避免小蹦纵向拉伸、站起回弹或头发钟摆大幅甩动时被画布边界平切裁边
        int padTop = (int)Math.Round(_rawBox.Height * 0.16);
        int padSide = (int)Math.Round(_rawBox.Width * 0.08);
        _box = new Rectangle(
            _rawBox.X - padSide,
            _rawBox.Y - padTop,
            _rawBox.Width + padSide * 2,
            _rawBox.Height + padTop);
        // 画布按带留白的 box 创建：合成和贴图仍比 1536² 省内存，坐标靠一次平移回到画布空间
        _canvas = new Bitmap(Math.Max(1, _box.Width), Math.Max(1, _box.Height), PixelFormat.Format32bppPArgb);
        // 计算核心视觉锚点（head / face / torso / body）水平中心占 _box 的比例，
        // 避免右侧丝带/发辫把包围盒中心拉偏导致悬停按钮与输入框视觉偏右
        RigItem anchor = FindVisualAnchor(_baseList);
        if (anchor != null && _box.Width > 0)
        {
            double rawCx = anchor.X + anchor.W * 0.5;
            _headCenterXFrac = ClampFrac((rawCx - _box.X) / _box.Width);
            double mirroredCx = _d.CanvasW > 0 ? (_d.CanvasW - rawCx) : (_box.X + _box.Right - rawCx);
            _headCenterXFracMirrored = ClampFrac((mirroredCx - _box.X) / _box.Width);
        }
        else
        {
            _headCenterXFrac = 0.5;
            _headCenterXFracMirrored = 0.5;
        }
        _pivStand = PetRig.PivotOf(data, "stand");
        _pivSit = PetRig.PivotOf(data, "sit");

        RigPose sit = PetRig.FindPose(data, SitPoseId);
        if (sit != null && sit.Parts.Count > 0)
        {
            _sitList = PetRig.BuildListFromParts(sit.Parts);
        }
        if (sit != null && sit.Talk != null && !string.IsNullOrEmpty(sit.Talk.File))
        {
            _sitTalk = new RigItem
            {
                Name = sit.Talk.Name, Slot = "mouth", File = sit.Talk.File,
                X = sit.Talk.X, Y = sit.Talk.Y, W = sit.Talk.W, H = sit.Talk.H,
            };
        }

        // 说话嘴：从 talk.part 找它在部件缓存里的路径（file 由 JSON 给，见 PetRig.TalkPart）
        _talkMouth = PetRig.TalkPart(data);

        _cur = _baseList;
        if (_talkMouth != null) { _log("rig: 说话嘴 " + _talkMouth.File); }
        _log(string.Format("rig animator ready: raw {0}x{1}, padded box {2}x{3} @ {4},{5}，坐姿 {6}",
            _rawBox.Width, _rawBox.Height, _box.Width, _box.Height, _box.X, _box.Y, _sitList == null ? "无" : _sitList.Count + " 部件"));
    }

    public Rectangle RawBox { get { return _rawBox; } }
    public Rectangle Box { get { return _box; } }
    /// <summary>返回当前朝向下角色头部视觉中心占 _box.Width 的水平比例。</summary>
    public double VisualCenterXFrac(double facing)
    {
        if (facing <= -0.999) { return _headCenterXFracMirrored; }
        if (facing >= 0.999) { return _headCenterXFrac; }
        double t = Math.Max(0.0, Math.Min(1.0, (1.0 - facing) * 0.5));
        return _headCenterXFrac + (_headCenterXFracMirrored - _headCenterXFrac) * t;
    }

    static double ClampFrac(double v) { return Math.Max(0.25, Math.Min(0.75, v)); }

    static RigItem FindVisualAnchor(List<RigItem> list)
    {
        if (list == null) { return null; }
        string[] order = { "head", "face", "torso", "body" };
        for (int p = 0; p < order.Length; p++)
        {
            string want = order[p];
            for (int i = 0; i < list.Count; i++)
            {
                RigItem it = list[i];
                string slot = string.IsNullOrEmpty(it.Slot) ? it.Name : it.Slot;
                if (string.Equals(slot, want, StringComparison.OrdinalIgnoreCase))
                {
                    return it;
                }
            }
        }
        return null;
    }
    public bool MaskActive { get { return _mask; } }
    /// <summary>坐姿能不能说话：只有数据里给了 poses[].talk 素材才行（现在没有）。</summary>
    public bool CanTalkWhileSitting { get { return _d.SitTalk && _sitTalk != null; } }
    public bool HasExpression(string id) { return !string.IsNullOrEmpty(id) && PetRig.FindExpr(_d, id) != null; }
    public void AddImpulse(double impulse) { _pendingImpulse = Math.Max(-420.0, Math.Min(420.0, _pendingImpulse + impulse)); }
    /// <summary>向纵向弹性弹簧注入瞬时速度脉冲（负值向下压扁再回弹，正值向上轻拉伸）。</summary>
    public void KickSquash(double velocityImpulse)
    {
        _squashVel = Math.Max(-8.0, Math.Min(8.0, _squashVel + velocityImpulse));
    }

    /// <summary>遮罩期间强制闭眼的程度（0..1）；宿主取 max(自然眨眼, 这个)。</summary>
    public double ForcedBlink
    {
        get
        {
            if (!_mask) { return 0; }
            double t = _maskT;
            if (_maskPhase == 0) { return Ease(Math.Min(1, t / Math.Max(0.001, _d.MaskClose))); }
            return 1 - Ease(Math.Min(1, t / Math.Max(0.001, _d.MaskOpen)));
        }
    }

    static double Ease(double k) { return 1 - Math.Pow(1 - Math.Min(1, Math.Max(0, k)), 3); }

    // —— 表情 ——

    List<RigItem> ListFor(string id)
    {
        if (string.IsNullOrEmpty(id)) { return null; }
        List<RigItem> cached;
        if (_lists.TryGetValue(id, out cached)) { return cached; }
        RigExpr e = PetRig.FindExpr(_d, id);
        if (e == null) { return null; }
        List<RigItem> list = PetRig.BuildList(_d, e);
        _lists[id] = list;
        return list;
    }

    bool BigDelta(string id)
    {
        RigExpr e = PetRig.FindExpr(_d, id);
        if (e == null) { return false; }
        foreach (RigDelta d in e.Deltas)
        {
            if (d.Hide) { return true; }
            if (d.Replaces == "face") { return true; }
            if (!string.IsNullOrEmpty(d.Replaces)
                && (d.Replaces.StartsWith("eyewhite", StringComparison.Ordinal)
                    || d.Replaces.StartsWith("irides", StringComparison.Ordinal))) { return true; }
        }
        return false;
    }

    /// <summary>当前该画的列表：坐着就整套坐姿（A 方案锁表情），站着才叠表情。</summary>
    void Rebuild()
    {
        if (PoseTargetSit) { _cur = _sitList ?? _baseList; return; }
        _cur = string.IsNullOrEmpty(ExprId) ? _baseList : (ListFor(ExprId) ?? _baseList);
    }

    public void SetExpression(string id, bool instant)
    {
        if (string.IsNullOrEmpty(id)) { id = ""; }
        List<RigItem> to = string.IsNullOrEmpty(id) ? _baseList : ListFor(id);
        if (to == null) { _log("rig: 没有这个表情 " + id); return; }
        if (!instant && id == ExprId && !_xf && !_mask) { return; }

        List<RigItem> from = _cur;
        string fromId = ExprId;
        ExprId = id;
        _xf = false;
        _mask = false;

        bool neutralSwap = (string.IsNullOrEmpty(fromId) && BigDelta(id))
                        || (string.IsNullOrEmpty(id) && BigDelta(fromId));
        if (!instant && neutralSwap)
        {
            _mask = true;
            _maskPhase = 0;
            _maskT = 0;
            _maskPending = to;
            _log("rig: 表情->" + (id == "" ? "中性" : id) + "（遮罩）");
            return;
        }
        if (instant || !neutralSwap)
        {
            if (instant) { Rebuild(); return; }
            _xf = true;
            _xfFrom = from;
            _xfTo = to;
            _xfT = 0;
            _xfDur = (fromId != "" && id != "") ? 0.20 : 0.16;
            _log("rig: 表情->" + (id == "" ? "中性" : id) + "（淡化 " + _xfDur.ToString("0.00") + "s）");
        }
    }

    // —— 姿态 ——

    public void SetPose(bool sit, bool instant)
    {
        List<RigItem> to = sit ? (_sitList ?? _baseList) : _baseList;
        if (!instant && sit == PoseTargetSit) { return; }
        PoseTargetSit = sit;
        if (_xf || _mask) { _xf = false; _mask = false; _cur = ExprId == "" ? _baseList : (ListFor(ExprId) ?? _baseList); }

        if (instant)
        {
            Sitting = sit;
            PoseTargetSit = sit;
            _pxf = false;
            _sitK = sit ? 1.0 : 0.0;
            _poseOffsetY = 0.0;
            _poseSquash = 1.0;
            _poseSwapped = true;
            _poseLanded = true;
            Rebuild();
            return;
        }
        _pxf = true;
        _pxfFrom = _cur;
        _pxfTo = to;
        _pxfT = 0;
        _pxfDur = Math.Max(0.24, _d.PoseDur);
        _poseSitTo = sit;
        _poseOffsetY = 0.0;
        _poseSquash = 1.0;
        _poseSwapped = false;
        _poseLanded = false;
        _log("rig: 姿态->" + (sit ? "坐" : "站") + "（弹性过渡 " + _pxfDur.ToString("0.00") + "s）");
    }

    public void Tick(double dtSeconds, double accelImpulse = 0.0)
    {
        double dt = (dtSeconds > 0 && dtSeconds <= 0.1) ? dtSeconds : 0.016;
        _breezeTime += dt;
        // 待机微风：极低幅度慢速正弦扰动，静止时头发也不完全僵死
        double breeze = Math.Sin(_breezeTime * 1.3) * 14.0 + Math.Sin(_breezeTime * 2.9) * 6.0;
        double totalImpulse = Math.Max(-420.0, Math.Min(420.0, accelImpulse + _pendingImpulse + breeze));
        _pendingImpulse = 0.0;
        _pendHair.Step(dt, totalImpulse);
        _pendAccent.Step(dt, totalImpulse);
        _pendHem.Step(dt, totalImpulse);

        // 二阶弹性压扁弹簧：围绕 1.0 欠阻尼回弹
        double sqAcc = -180.0 * (_squashPos - 1.0) - 14.5 * _squashVel;
        _squashVel += sqAcc * dt;
        _squashPos += _squashVel * dt;
        if (_squashPos < 0.78) { _squashPos = 0.78; _squashVel = Math.Max(0.0, _squashVel); }
        else if (_squashPos > 1.16) { _squashPos = 1.16; _squashVel = Math.Min(0.0, _squashVel); }

        if (_mask)
        {
            _maskT += dtSeconds;
            if (_maskPhase == 0)
            {
                if (_maskT >= _d.MaskClose)
                {
                    _cur = _maskPending;
                    bool shut = EyesShut(ExprId);
                    if (shut)
                    {
                        _mask = false;
                        _log("rig: 遮罩完成（目标闭眼）");
                    }
                    else
                    {
                        _maskPhase = 1;
                        _maskT = 0;
                    }
                }
            }
            else if (_maskT >= _d.MaskOpen)
            {
                _mask = false;
            }
        }
        if (_xf)
        {
            _xfT += dtSeconds;
            if (_xfT >= _xfDur) { _xf = false; _cur = _xfTo; }
        }
        if (_pxf)
        {
            _pxfT += dt;
            double p = Math.Min(1.0, _pxfT / _pxfDur);
            if (_poseSitTo)
            {
                // 坐下：先轻提蓄力 → 平滑下沉 → 落座压扁弹跳（0.88 → 1.0）+ 头发/衣摆向下冲量
                if (p < 0.22)
                {
                    double u = p / 0.22;
                    double lift = Math.Sin(u * Math.PI);
                    _sitK = 0.0;
                    _poseOffsetY = -18.0 * lift;
                    _poseSquash = 1.0 + 0.03 * lift;
                }
                else
                {
                    double u = (p - 0.22) / 0.78;
                    double e = u * u * (3.0 - 2.0 * u);
                    _sitK = e;
                    _poseSquash = 1.0;
                    if (p < 0.45)
                    {
                        double k = (p - 0.22) / 0.23;
                        _poseOffsetY = 58.0 * k;
                    }
                    else
                    {
                        double k = (p - 0.45) / 0.55;
                        double settle = 1.0 - Math.Pow(1.0 - k, 2);
                        _poseOffsetY = -48.0 * (1.0 - settle);
                    }
                    if (!_poseLanded && p >= 0.86)
                    {
                        _poseLanded = true;
                        _squashPos = 0.88;
                        KickSquash(-1.6);
                        AddImpulse(95.0);
                    }
                }
            }
            else
            {
                // 站起：先压扁蓄力（0.86）→ 快速抬升（easeOutBack 回弹），中段 p≈0.45 切换部件
                if (p < 0.30)
                {
                    double u = p / 0.30;
                    double crouch = Math.Sin(u * Math.PI * 0.5);
                    _sitK = 1.0;
                    _poseSquash = 1.0 - 0.14 * crouch;
                    _poseOffsetY = 12.0 * crouch;
                }
                else
                {
                    double u = (p - 0.30) / 0.70;
                    const double c1 = 1.35;
                    const double c3 = c1 + 1.0;
                    double eb = 1.0 + c3 * Math.Pow(u - 1.0, 3) + c1 * Math.Pow(u - 1.0, 2);
                    _sitK = Math.Max(0.0, Math.Min(1.0, 1.0 - eb));
                    _poseSquash = 1.0;
                    if (p < 0.45)
                    {
                        double k = (p - 0.30) / 0.15;
                        _poseOffsetY = 12.0 - 58.0 * k;
                    }
                    else
                    {
                        if (!_poseSwapped)
                        {
                            _poseSwapped = true;
                            KickSquash(2.1);
                            AddImpulse(-85.0);
                        }
                        _poseOffsetY = 46.0 * (1.0 - eb);
                    }
                }
            }
            if (p >= 1.0)
            {
                _pxf = false;
                _sitK = _poseSitTo ? 1.0 : 0.0;
                _poseOffsetY = 0.0;
                _poseSquash = 1.0;
                Sitting = _poseSitTo;
                _cur = _pxfTo;
                _log("rig: 姿态稳定 -> " + (Sitting ? "坐" : "站"));
            }
        }
        else
        {
            _sitK = Sitting ? 1.0 : 0.0;
            _poseOffsetY = 0.0;
            _poseSquash = 1.0;
        }
    }

    bool EyesShut(string id)
    {
        RigExpr e = PetRig.FindExpr(_d, id);
        if (e == null) { return false; }
        foreach (RigDelta d in e.Deltas)
        {
            if (d.Hide && (d.Name == "eyewhite-r" || d.Name == "eyewhite-l")) { return true; }
        }
        return false;
    }

    // —— 合成 ——

    static readonly string[] HeadParts =
    {
        "face", "eyebrow-r", "eyebrow-l", "eyewhite-r", "eyewhite-l",
        "irides-r", "irides-l", "heart_shape-r", "heart_shape-l",
        "eyelash-r", "eyelash-l", "mouth", "ears",
        "fronthair", "hat", "headwear", "nose", "ears-r", "ears-l",
    };

    static bool IsEye(string slot)
    {
        return slot == "eyewhite-r" || slot == "eyewhite-l"
            || slot == "irides-r" || slot == "irides-l"
            || slot == "heart_shape-r" || slot == "heart_shape-l";
    }

    static bool IsLash(string slot) { return slot == "eyelash-r" || slot == "eyelash-l"; }
    static bool IsMouth(string slot) { return slot == "mouth"; }

    static bool IsAccentSlot(string slot)
    {
        return slot == "ahoge" || slot == "ribbon" || slot == "hairpin"
            || slot == "hair_acc" || slot == "accessory" || slot == "pendant" || slot == "headwear";
    }

    static bool IsHemSlot(string slot)
    {
        return slot == "skirt" || slot == "cape" || slot == "cloak" || slot == "coat" || slot == "dress";
    }

    static bool InList(string[] list, string value)
    {
        for (int i = 0; i < list.Length; i++) { if (list[i] == value) { return true; } }
        return false;
    }

    static double Lerp(double a, double b, double t) { return a + (b - a) * t; }

    RigPivot InterpolatedPivot(double k)
    {
        if (k <= 0.0001) { return _pivStand; }
        if (k >= 0.9999) { return _pivSit; }
        return new RigPivot
        {
            FeetX = Lerp(_pivStand.FeetX, _pivSit.FeetX, k),
            FeetY = Lerp(_pivStand.FeetY, _pivSit.FeetY, k),
            HipX = Lerp(_pivStand.HipX, _pivSit.HipX, k),
            HipY = Lerp(_pivStand.HipY, _pivSit.HipY, k),
            NeckX = Lerp(_pivStand.NeckX, _pivSit.NeckX, k),
            NeckY = Lerp(_pivStand.NeckY, _pivSit.NeckY, k),
            ShoulderLX = Lerp(_pivStand.ShoulderLX, _pivSit.ShoulderLX, k),
            ShoulderLY = Lerp(_pivStand.ShoulderLY, _pivSit.ShoulderLY, k),
            ShoulderRX = Lerp(_pivStand.ShoulderRX, _pivSit.ShoulderRX, k),
            ShoulderRY = Lerp(_pivStand.ShoulderRY, _pivSit.ShoulderRY, k),
        };
    }

    /// <summary>把当前一帧画进内部画布（1536²），返回画布；调用方用 Box 取景。</summary>
    public Bitmap ComposeFrame(RigViz viz)
    {
        List<KeyValuePair<RigItem, double>> items;
        if (_xf) { items = MergeFade(_xfFrom, _xfTo, Ease(Math.Min(1, _xfT / _xfDur))); }
        else if (_pxf)
        {
            // 仅在中段 p≈0.45 保留 ≤0.06s 极短混合窗口，其余时间只画单套部件，彻底消除鬼影
            double p = Math.Min(1.0, _pxfT / Math.Max(0.05, _pxfDur));
            double halfWin = Math.Min(0.03 / Math.Max(0.05, _pxfDur), 0.12);
            double lo = 0.45 - halfWin;
            double hi = 0.45 + halfWin;
            if (p <= lo)
            {
                items = new List<KeyValuePair<RigItem, double>>();
                foreach (RigItem it in _pxfFrom) { items.Add(new KeyValuePair<RigItem, double>(it, 1)); }
            }
            else if (p >= hi)
            {
                items = new List<KeyValuePair<RigItem, double>>();
                foreach (RigItem it in _pxfTo) { items.Add(new KeyValuePair<RigItem, double>(it, 1)); }
            }
            else
            {
                double blend = (p - lo) / Math.Max(0.001, hi - lo);
                items = MergeFade(_pxfFrom, _pxfTo, blend);
            }
        }
        else { items = new List<KeyValuePair<RigItem, double>>(); foreach (RigItem it in _cur) { items.Add(new KeyValuePair<RigItem, double>(it, 1)); } }

        double sitK = Math.Max(0.0, Math.Min(1.0, _sitK));
        bool sittingPivot = sitK >= 0.5;
        RigPivot piv = InterpolatedPivot(sitK);
        RigItem talkItem = (sittingPivot && _sitTalk != null) ? _sitTalk : _talkMouth;
        double vizSquash = viz.Squash > 0.01 ? viz.Squash : 1.0;
        double squash = vizSquash * _squashPos * _poseSquash;
        // 闭眼表情（如「开心」）本身就是弯弯的闭眼睫毛：禁止再叠加自然眨眼，否则睫毛会往下掉到脸上穿帮
        double effectiveBlink = (!sittingPivot && !_mask && EyesShut(ExprId)) ? 0.0 : Math.Max(0.0, Math.Min(1.0, viz.Blink));

        // 朝右走 = 整张图镜像。为了不掉帧，不用 Graphics.ScaleTransform（每帧走 GDI+ 慢路径），
        // 而是把"位置翻 + 部件图用镜像副本"直接算好。翻转只在 facing 精确为 -1 时启用；
        // 转身过程（-1 < facing < 1）仍走外层的缩放变换，反正只有 240ms。
        bool mirror = viz.Facing <= -0.999;
        double mirrorW = _d.CanvasW;
        double eyeX = mirror ? -viz.EyeX : viz.EyeX;
        double hipX = mirror ? mirrorW - piv.HipX : piv.HipX;
        double neckX = mirror ? mirrorW - piv.NeckX : piv.NeckX;
        double shLX = mirror ? mirrorW - piv.ShoulderLX : piv.ShoulderLX;
        double shRX = mirror ? mirrorW - piv.ShoulderRX : piv.ShoulderRX;

        using (var g = Graphics.FromImage(_canvas))
        {
            g.Clear(Color.Transparent);
            g.CompositingMode = CompositingMode.SourceOver;
            // 1098×1501 离屏画布本身已是 ~4× 超采样：内部 21 层部件必须走快速整数路径，
            // 否则 HighQualityBicubic + CompositingQuality.HighQuality 会把单帧拖到 160ms+（5fps）。
            g.CompositingQuality = CompositingQuality.HighSpeed;
            g.InterpolationMode = InterpolationMode.NearestNeighbor;
            g.PixelOffsetMode = PixelOffsetMode.Half;
            g.SmoothingMode = SmoothingMode.None;

            // 画布是 box 大小：先把画布坐标平移到 box 坐标，之后所有枢轴/部件都不变
            g.TranslateTransform(-_box.X, -_box.Y);

            // 先把阴影挑出来：它画在"身体变换之外"，而且要比原图淡（预览里是 blur+0.34 alpha）
            var shadows = new List<KeyValuePair<RigItem, double>>();
            var body = new List<KeyValuePair<RigItem, double>>();
            foreach (KeyValuePair<RigItem, double> pair in items)
            {
                string slot0 = string.IsNullOrEmpty(pair.Key.Slot) ? pair.Key.Name : pair.Key.Slot;
                if (slot0 == "shadow") { shadows.Add(pair); } else { body.Add(pair); }
            }

            foreach (KeyValuePair<RigItem, double> pair in shadows)
            {
                RigItem sh = pair.Key;
                Image shImg = ImageFor(sh.File);
                if (shImg == null) { continue; }
                int shx = mirror ? (int)(mirrorW - sh.X - sh.W) : sh.X;
                DrawAlpha(g, shImg, new Rectangle(shx, sh.Y, sh.W, sh.H), _d.ShadowAlpha * pair.Value);
            }

            // 全局：绕脚底摆动 + 呼吸位移 + 过渡压扁
            RotateAbout(g, viz.Sway, piv.FeetX, piv.FeetY);
            if (viz.Walking)
            {
                // 走位：朝移动方向"轻"倾（1.2° 看着像整个人歪了，收到 0.4°）+ 一步一次起伏
                RotateAbout(g, -viz.WalkDir * 0.4, piv.FeetX, piv.FeetY);
                g.TranslateTransform(0, (float)(-Math.Abs(Math.Cos(viz.WalkPhase)) * 5));
            }
            g.TranslateTransform(0, (float)(-viz.Breath * 4 + _poseOffsetY));
            if (Math.Abs(squash - 1) > 0.0005)
            {
                // 体积微守恒压扁：纵向压扁时横向轻微撑开，弹性更有生命力
                double sx = 1.0 + (1.0 - squash) * 0.35;
                g.TranslateTransform((float)piv.FeetX, (float)piv.FeetY);
                g.ScaleTransform((float)sx, (float)squash);
                g.TranslateTransform((float)-piv.FeetX, (float)-piv.FeetY);
            }

            foreach (KeyValuePair<RigItem, double> pair in body)
            {
                RigItem item = pair.Key;
                double alpha = pair.Value;
                string slot = string.IsNullOrEmpty(item.Slot) ? item.Name : item.Slot;

                GraphicsState st = g.Save();
                bool talkMouth = false;
                double talkK = 0;

                if (InList(HeadParts, slot))
                {
                    RotateAbout(g, viz.HeadTilt, neckX, piv.NeckY);
                    g.TranslateTransform(0, (float)viz.HeadY);
                }
                if (slot == "back_hair")
                {
                    RotateAbout(g, viz.HairLag + _pendHair.Angle, neckX, piv.NeckY);
                }
                else if (IsAccentSlot(slot))
                {
                    double acx = mirror ? mirrorW - item.X - item.W / 2.0 : item.X + item.W / 2.0;
                    RotateAbout(g, _pendAccent.Angle, acx, item.Y);
                }
                else if (slot == "hat")
                {
                    double hcx = mirror ? mirrorW - item.X - item.W / 2.0 : item.X + item.W / 2.0;
                    RotateAbout(g, _pendAccent.Angle * 0.25, hcx, item.Y + item.H * 0.6);
                }
                else if (IsHemSlot(slot))
                {
                    double scx = mirror ? mirrorW - item.X - item.W / 2.0 : item.X + item.W / 2.0;
                    RotateAbout(g, _pendHem.Angle, scx, item.Y);
                }
                else if (slot == "topwear")
                {
                    RotateAbout(g, _pendHem.Angle * 0.35, neckX, piv.NeckY);
                }
                if (IsEye(slot))
                {
                    double sq = 1.0 - effectiveBlink * 1.08;
                    if (sq <= 0.04)
                    {
                        // 完全闭眼时直接跳过眼白/瞳孔/高光，避免 0.001 压扁残留 1px 亮线或噪点穿帮
                        g.Restore(st);
                        continue;
                    }
                    double bottom = item.Y + item.H;
                    double cx = mirror ? mirrorW - item.X - item.W / 2.0 : item.X + item.W / 2.0;
                    g.TranslateTransform((float)eyeX, (float)viz.EyeY);
                    g.TranslateTransform((float)cx, (float)bottom);
                    g.ScaleTransform(1, (float)sq);
                    g.TranslateTransform((float)-cx, (float)-bottom);
                }
                if (IsLash(slot))
                {
                    // 按当前睫毛高度自适应下落幅度（坐姿眼睛更小，不能写死 68px），并略微压平弧度贴合闭眼线
                    double drop = Math.Min(_d.LashDrop, item.H * 0.72) * effectiveBlink;
                    double lcx = mirror ? mirrorW - item.X - item.W / 2.0 : item.X + item.W / 2.0;
                    double lbot = item.Y + item.H;
                    g.TranslateTransform((float)(eyeX * 0.3), (float)(viz.EyeY * 0.3 + drop));
                    if (effectiveBlink > 0.01)
                    {
                        double lashSy = 1.0 - 0.42 * effectiveBlink;
                        g.TranslateTransform((float)lcx, (float)lbot);
                        g.ScaleTransform(1, (float)lashSy);
                        g.TranslateTransform((float)-lcx, (float)-lbot);
                    }
                }
                if (IsMouth(slot))
                {
                    if (viz.Talking && talkItem != null && item.Name == "mouth")
                    {
                        // 说话：换成专门的说话嘴，纵向随张合度缩放；
                        // 锚点 = 当前嘴部件顶部 + 数据里的偏移（站姿算出来就是原来的 650）
                        talkMouth = true;
                        talkK = Math.Max(0, Math.Min(1, viz.MouthK));
                        double sy = _d.TalkSy0 + (_d.TalkSy1 - _d.TalkSy0) * talkK;
                        double tcx = mirror
                            ? mirrorW - talkItem.X - talkItem.W / 2.0
                            : talkItem.X + talkItem.W / 2.0;
                        double anchorY = item.Y + _d.TalkAnchorOffsetY;
                        g.TranslateTransform((float)tcx, (float)anchorY);
                        g.ScaleTransform((float)_d.TalkSx, (float)sy);
                        g.TranslateTransform((float)-tcx, (float)-anchorY);
                    }
                }

                if (viz.Walking)
                {
                    // 摆腿/摆臂：绕髋/肩转，幅度与相位跟预览页一致（腿 ±20°、手臂反向 ±12°）
                    double swing = Math.Sin(viz.WalkPhase);
                    if (slot == "leg-l") { RotateAbout(g, swing * 20, hipX, piv.HipY); }
                    else if (slot == "leg-r") { RotateAbout(g, -swing * 20, hipX, piv.HipY); }
                    else if (slot == "handwear-l") { RotateAbout(g, -swing * 12, shLX, piv.ShoulderLY); }
                    else if (slot == "handwear-r") { RotateAbout(g, swing * 12, shRX, piv.ShoulderRY); }
                }

                string file = talkMouth ? talkItem.File : item.File;
                int x = talkMouth ? talkItem.X : item.X;
                int y = talkMouth ? talkItem.Y : item.Y;
                int w = talkMouth ? talkItem.W : item.W;
                int h = talkMouth ? talkItem.H : item.H;
                if (mirror) { x = (int)(mirrorW - x - w); }

                Image img = mirror ? (Image)MirroredFor(file) : ImageFor(file);
                if (img != null)
                {
                    var dest = new Rectangle(x, y, w, h);
                    if (alpha >= 0.999)
                    {
                        // 1:1 直接贴（不走插值），这是每帧 21 次调用的主力路径
                        g.DrawImageUnscaled(img, x, y);
                    }
                    else if (alpha > 0.002)
                    {
                        using (var ia = new ImageAttributes())
                        {
                            var cm = new ColorMatrix();
                            cm.Matrix33 = (float)alpha;
                            ia.SetColorMatrix(cm, ColorMatrixFlag.Default, ColorAdjustType.Bitmap);
                            g.DrawImage(img, dest, 0, 0, img.Width, img.Height, GraphicsUnit.Pixel, ia);
                        }
                    }
                }
                g.Restore(st);
            }
        }
        return _canvas;
    }

    public void Draw(Graphics g, Rectangle dest, RigViz viz)
    {
        Bitmap frame = ComposeFrame(viz);
        double facing = viz.Facing;
        if (Math.Abs(facing) < 0.02) { return; }   // 转到侧面几乎看不见（和预览一致）
        bool mirrored = facing <= -0.999;          // 已经由 ComposeFrame 按镜像坐标合成
        GraphicsState st = g.Save();
        // 每帧绘制严禁使用 HighQualityBicubic / CompositingQuality.HighQuality（纯 CPU 软渲染会暴涨到 160ms+）；
        // 1098×1501 离屏画布缩到目标窗口用 Bilinear + HighSpeed 兼顾顺滑与 60fps。
        g.CompositingQuality = CompositingQuality.HighSpeed;
        g.InterpolationMode = InterpolationMode.Bilinear;
        g.PixelOffsetMode = PixelOffsetMode.Half;
        g.SmoothingMode = SmoothingMode.None;
        if (Math.Abs(viz.TurnDip) > 0.01) { g.TranslateTransform(0, (float)viz.TurnDip); }
        if (!mirrored && Math.Abs(facing - 1) > 0.001)
        {
            // 只在转身过程（1 → -1 之间）用缩放变换：240ms，代价可以接受
            float cx = dest.X + dest.Width / 2f;
            g.TranslateTransform(cx, 0);
            g.ScaleTransform((float)facing, 1);
            g.TranslateTransform(-cx, 0);
        }
        g.DrawImage(frame, dest);
        g.Restore(st);
    }

    Image ImageFor(string file)
    {
        if (string.IsNullOrEmpty(file)) { return null; }
        Image img;
        if (_imgs.TryGetValue(file, out img)) { return img; }
        string path = PetRig.PartPath(_d, file);
        try
        {
            // 统一转成 32bppPArgb：合成画布也是 PArgb，混用格式时 GDI+ 每帧都要转换，
            // 21 个部件叠起来就是几毫秒（走路时更明显）
            using (var raw = Image.FromFile(path))
            {
                var bmp = new Bitmap(raw.Width, raw.Height, PixelFormat.Format32bppPArgb);
                using (var g = Graphics.FromImage(bmp))
                {
                    g.CompositingMode = CompositingMode.SourceCopy;
                    g.DrawImageUnscaled(raw, 0, 0);
                }
                img = bmp;
            }
        }
        catch
        {
            _log("rig: 读不出 " + file);
            img = null;
        }
        _imgs[file] = img;
        return img;
    }

    /// <summary>部件图的水平镜像副本（懒加载、只做一次）。</summary>
    Bitmap MirroredFor(string file)
    {
        if (string.IsNullOrEmpty(file)) { return null; }
        Bitmap bmp;
        if (_mirrored.TryGetValue(file, out bmp)) { return bmp; }
        Image src = ImageFor(file);
        if (src == null) { return null; }
        try
        {
            bmp = new Bitmap(src.Width, src.Height, PixelFormat.Format32bppPArgb);
            using (var g = Graphics.FromImage(bmp))
            {
                g.CompositingMode = CompositingMode.SourceCopy;
                g.TranslateTransform(src.Width, 0);
                g.ScaleTransform(-1, 1);
                g.DrawImageUnscaled(src, 0, 0);
            }
        }
        catch
        {
            _log("rig: 镜像失败 " + file);
            bmp = null;
        }
        _mirrored[file] = bmp;
        return bmp;
    }

    static void RotateAbout(Graphics g, double deg, double px, double py)
    {
        if (Math.Abs(deg) < 0.0001) { return; }
        g.TranslateTransform((float)px, (float)py);
        g.RotateTransform((float)deg);
        g.TranslateTransform((float)-px, (float)-py);
    }

    /// <summary>按 alpha 画一张图（阴影/淡化都走它）。</summary>
    static void DrawAlpha(Graphics g, Image img, Rectangle dest, double alpha)
    {
        if (alpha <= 0.002) { return; }
        if (alpha >= 0.999) { g.DrawImageUnscaled(img, dest.X, dest.Y); return; }
        using (var ia = new ImageAttributes())
        {
            var cm = new ColorMatrix();
            cm.Matrix33 = (float)Math.Min(1, alpha);
            ia.SetColorMatrix(cm, ColorMatrixFlag.Default, ColorAdjustType.Bitmap);
            g.DrawImage(img, dest, 0, 0, img.Width, img.Height, GraphicsUnit.Pixel, ia);
        }
    }

    /// <summary>按 slot 队列配对做交叉淡化；同槽位可能有多项（如 topwear-上/下）。</summary>
    static List<KeyValuePair<RigItem, double>> MergeFade(List<RigItem> from, List<RigItem> to, double t)
    {
        var pools = new Dictionary<string, Queue<RigItem>>(StringComparer.Ordinal);
        foreach (RigItem p in from)
        {
            string key = string.IsNullOrEmpty(p.Slot) ? p.Name : p.Slot;
            Queue<RigItem> q;
            if (!pools.TryGetValue(key, out q)) { q = new Queue<RigItem>(); pools[key] = q; }
            q.Enqueue(p);
        }
        var outList = new List<KeyValuePair<RigItem, double>>();
        foreach (RigItem b in to)
        {
            string key = string.IsNullOrEmpty(b.Slot) ? b.Name : b.Slot;
            RigItem a = null;
            Queue<RigItem> q;
            if (pools.TryGetValue(key, out q) && q.Count > 0) { a = q.Dequeue(); }
            if (a != null && a.File == b.File && a.X == b.X && a.Y == b.Y)
            {
                outList.Add(new KeyValuePair<RigItem, double>(b, 1));
                continue;
            }
            if (a != null) { outList.Add(new KeyValuePair<RigItem, double>(a, 1 - t)); }
            outList.Add(new KeyValuePair<RigItem, double>(b, t));
        }
        foreach (Queue<RigItem> q in pools.Values)
        {
            while (q.Count > 0) { outList.Add(new KeyValuePair<RigItem, double>(q.Dequeue(), 1 - t)); }
        }
        return outList;
    }
}
