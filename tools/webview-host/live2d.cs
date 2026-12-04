// 桌宠的 Live2D 渲染器（第一刀：待机 = 呼吸 + 眨眼 + 头/眼跟鼠标；
// 第二刀：表情 exp3 + 口型 ParamMouthOpenY）。
//
// 每帧的顺序是**定死的**，别调换（见 BeginFrame 的注释）：
//   ① BeginFrame()  先写表情参数（从模型默认值按 Blend 算）
//   ② Set()         再写呼吸 / 眨眼 / 角度 / 眼球 —— 表情占用的参数自动让路
//   ③ SetMouth()    口型是显式命令，连表情也要让路（说话优先）
//   ④ Tick()        更新 + 光栅化
// 如果先写 ② 再写 ①，或者让 ② 直接覆盖，表情会被每帧驱动抹掉（调皮的笑眼、
// 哭的半闭眼、晕晕的眯眼全是靠 Add 到 EyeOpen 上实现的，眨眼一帧就没了）。
//
// 为什么是纯 C# 自己画：桌宠窗是 WS_EX_LAYERED + UpdateLayeredWindow，逐像素 alpha 和
// "点空白穿透"是它白给的；WebView2/Electron 都塞不进这个窗口（详见 HANDOFF §12）。
// 而官方 Cubism Core 就是个 C API 的 DLL（Live2DCubismCore.dll），P/Invoke 就能用。
//
// 2026-10-29 踩过的坑，别再来一遍：
//   1. moc3 缓冲区必须 **64 字节对齐**，否则 csmReviveMocInPlace 直接崩；
//   2. 5.x 没有 csmCreateModel 了，顺序是 revive → getSizeof → initializeInPlace；
//   3. **UV 的 V 轴朝上**（OpenGL 约定），贴图要在加载时上下翻转，否则位置对、内容全错。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

class Live2DPet : IDisposable
{
    // —— Cubism Core ——
    [StructLayout(LayoutKind.Sequential)] struct V2 { public float X, Y; }

    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern uint csmGetVersion();
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmReviveMocInPlace(IntPtr moc3, uint size);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern uint csmGetSizeofModel(IntPtr moc);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmInitializeModelInPlace(IntPtr moc, IntPtr buffer, uint size);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void csmUpdateModel(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void csmResetDrawableDynamicFlags(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableDynamicFlags(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableMultiplyColors(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableScreenColors(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void csmReadCanvasInfo(IntPtr model, out V2 sizePx, out V2 originPx, out float ppu);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl, EntryPoint = "csmGetDrawableCount")]
    static extern int csmGetDrawableCount(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableVertexCounts(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableVertexPositions(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableVertexUvs(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableIndexCounts(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableIndices(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableTextureIndices(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableOpacities(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableRenderOrders(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableMaskCounts(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableMasks(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern int csmGetPartCount(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetPartOpacities(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetPartParentPartIndices(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetPartIds(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetDrawableParentPartIndices(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern int csmGetParameterCount(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetParameterIds(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetParameterValues(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetParameterDefaultValues(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetParameterMinimumValues(IntPtr model);
    [DllImport("Live2DCubismCore.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern IntPtr csmGetParameterMaximumValues(IntPtr model);

    class Texture
    {
        public int W, H;
        public byte[] Px;   // 预乘 BGRA，**已经上下翻转**（UV 的 V 轴朝上）
        public Texture Mip; // 兼容旧字段（= Mips[1]，没有就 null）
        public bool Fast;   // 这层和输出几乎是 1:1，用最近邻就够了
        // —— mip 链（2026-10-31 加）——
        // 官方 Cubism WebGL 用的是 LINEAR_MIPMAP_LINEAR；我们之前只有一级双线性，
        // 4096 贴图缩到 ~680px（6 倍）等于每个像素只采 4 个 texel，细节直接糊成一片。
        public Texture[] Mips;   // Mips[0] = 自己；之后每层长宽减半，直到 <= canvas 附近
        public int Levels;       // Mips 的有效层数
        public bool UseMips;     // 这层要不要走 mip（贴图比画布大 4 倍以上才划算，实测见 §10.23）
    }

    class Shape
    {
        public int Vn, Tex;
        public float[] U, V;      // UV 固定，只读一次
        public short[] Idx;       // 索引固定
        public int[] MaskIds;     // 蒙版 drawable
        public float Opacity;     // drawable × part 链（part 一般不动，每帧再算一次也不贵）
        public bool Hidden;       // 被 pet.json 的 hideDrawables 点名（仍可当蒙版源用）
        // —— 每帧复用的缓冲（别在 30/60fps 循环里 new 数组：93 个 drawable × 2 条数组/帧
        //    会变成每秒上万个短命对象，GC 一抖就是掉帧）——
        public float[] Raw;       // 从 Core 拷出来的原始 x,y（2*Vn）
        public float[] Px, Py;    // 屏幕坐标
        public float[] Mx, My;    // 蒙版用的半分辨率坐标
    }

    // —— 表情（exp3）——
    // 12 个 exp3 全是 "Add"（Haru 那套里还有 Multiply），三种 Blend 都按 Cubism 的规则实现。
    // 每条 = 一个参数 + 目标值 + 叠加方式；解析时就把"等于没改"的条目扔掉
    // （比如 脸红 里的 ParamEyeLOpen Add 0.0：留着它会让眨眼白白停掉）。
    const int BLEND_ADD = 0, BLEND_MULTIPLY = 1, BLEND_OVERWRITE = 2;
    const double EXPR_FADE_MS = 200.0;   // 换表情的交叉淡入淡出
    // 蒙版缓冲的边长。官方 CubismRenderer 默认就是 256（CubismClippingManager._clippingMaskBufferSize），
    // 且由 GPU 双线性采样 —— 小洞会被插值糊掉。我们用 256 也是有意的：
    // 分辨率再高反而会把模型里那些"细蒙版没盖到的小缝"原样保留下来（鼻梁那块黑就是这么来的）。
    const int MASK_SIZE = 256;

    class ExprMod
    {
        public int Index;
        public float Value;
        public int Blend;
    }

    class Expression
    {
        public string Name;
        public ExprMod[] Mods;
    }

    IntPtr _model, _pValues, _pIds;
    int _paramCount;
    Dictionary<string, int> _paramIndex;
    string[] _paramNames;
    float[] _def, _min, _max;               // 参数三件套（表情的基准 / 夹紧范围）
    Dictionary<string, Expression> _expressions;
    Expression _exprFrom, _exprTo;          // 正在交叉淡出的两张表情（To = 目标）
    double _exprAt;                         // 本次切换的起点（ms）；< 0 = 还没起算
    bool[] _owned;                          // 本帧被表情占用的参数 → 每帧驱动让路
    int _suppressed;                        // 本帧被压掉的驱动写入次数（日志用）
    string _ownedSummary = "";
    string _exprMiss = "";
    string _mouthId = "ParamMouthOpenY";
    int _drawableCount;
    Shape[] _shapes;
    List<int> _order;
    Texture[] _textures;
    bool _hasMasks;

    public int Width { get; private set; }
    public int Height { get; private set; }
    public byte[] Frame { get; private set; }
    public bool Ready { get; private set; }
    public string LastError { get; private set; }
    public int CoreVersion { get; private set; }
    // —— 每帧耗时拆账（csmUpdateModel 与光栅化分开算，调性能时全靠它）——
    public double UpdateMs { get; private set; }
    public double RasterMs { get; private set; }
    public int LastDrawables { get; private set; }
    public int LastMaskDraws { get; private set; }
    /// <summary>因为"蒙版源全是不可见图层"而跳过的蒙版个数（自检用）。</summary>
    public int LastMaskSkipped { get; private set; }
    /// <summary>这一帧直接复用了缓存蒙版的个数（自检用）。</summary>
    public int LastMaskCached { get; private set; }
    // 蒙版缓存：drawable → 蒙版缓冲副本 / 签名
    Dictionary<int, byte[]> _maskCache = new Dictionary<int, byte[]>();
    Dictionary<int, int> _maskCacheSig = new Dictionary<int, int>();
    long _maskCacheBytes;
    const long MASK_CACHE_LIMIT = 24L * 1024 * 1024;   // 缓存上限，超了就不再往里塞

    // ── 条带并行光栅化（2026-10-31）────────────────────────────────────
    // 瓶颈是**逐像素的内存延迟**，不是算术：458 层、每层 4 次纹素采样，单线程只能到
    // ~50ns/px（720×1478 一帧 ~120ms）。30fps 需要 33ms，单线程怎么调都到不了。
    //
    // 但光栅化天然可以按行切：画家顺序只在"同一行内"有意义。把画布切成水平条带，
    // 每条带独立按同样的顺序画全部 drawable，**输出逐像素完全一致**（行区间精确划分、
    // 互不重叠、同一行的相对顺序不变）。
    //
    // 蒙版缓冲按条带各留一份：蒙版采样只读自己那一行（maskRow = (y>>1)*_maskW），
    // 所以每条带只清/写自己的蒙版行 —— 蒙版总开销不随条带数放大。
    //
    // 曾试过（2026-10-31，都回滚了）：把采样改成整数定点 + unsafe 读纹素，反而慢
    // 4~10%（说明瓶颈不是 float→int，是缓存/带宽），所以内层逻辑保持原样。
    struct DrawRec
    {
        public int D;            // drawable 序号
        public float Op;         // 已乘 part 链的透明度
        public bool HasMask;
        public float MinY, MaxY; // 屏幕 y 包围盒（条带快速剔除）
        public int MulR, MulG, MulB;
    }

    sealed class Band
    {
        public int Y0, Y1;       // 画布行 [Y0, Y1)
        public int M0, M1;       // 蒙版行 [M0, M1)
        public byte[] Mask;
        public long Pixels;
        public int MaskDraws;
        // 每条带**自己的**蒙版源坐标缓冲：蒙版源在条带里现算（见 RasterBand 的注释），
        // 如果共写 Shape.Mx/My，多个条带就会同时写同一份数组 —— 虽然写的是同一个值，
        // 但那是竞态，将来谁改了缩放就炸。这里按条带隔离，杜绝。
        public float[][] Cx, Cy;
        public float[] Raw;
    }

    DrawRec[] _drawBuf;
    int _drawCount;
    bool[] _maskBuilt;
    IntPtr _vposFrame;
    readonly Dictionary<string, string> _redirect = new Dictionary<string, string>(StringComparer.Ordinal);
    Band[] _bands;
    Band _serialBand;
    int _bandCount = 1;
    /// <summary>光栅化条带数；0 = 自动，1 = 单线程（自检工具强制串行做逐像素比对）。</summary>
    public static int BandCount = 0;
    /// <summary>画布四周留白比例（0.08 = 每边留 8%）。模型 canvas 只是静止姿势的包围盒，
    /// 动作/物理摆起来尾巴会越界被裁；留白后模型会相应缩小一点。</summary>
    public static float CanvasPad = 0.08f;

    public long LastPixels { get; private set; }   // 真正混合过的像素数（算 ns/px 用）

    // 画布映射
    float _originX, _originY, _ppu, _scale;
    byte[] _maskBuf;
    byte[] _visFlags;        // core 给的 dynamic flags（每个 drawable 一个字节，bit0 = 是否可见）
    float[] _opacities;      // **每帧**从 core 读的 drawable 透明度（load 时那份只是初始值，会过期）
    float[] _mulColors;      // 每帧的 drawable 乘色（RGBA ×4/drawable）；example_model_full 有 22 层非默认
    int _maskW, _maskH;      // 蒙版缓冲尺寸（固定 256×256，和官方 CubismRenderer 一致）
    float _maskSX, _maskSY;  // 画布坐标 → 蒙版坐标

    /// <summary>加载模型；失败不抛（桌宠退回静态图），错误写 LastError。</summary>
    public bool Load(string modelDir, int outWidth, int maxHeight, Action<string> log)
    {
        Action<string> L = log ?? delegate { };
        try
        {
            // 读 model3.json 找 Moc 与 Textures（不再写死 c_0120）：换模型只换目录
            string mocPath = null;
            string[] texPaths = null;
            string manifestJson = "";
            string[] manifests = Directory.GetFiles(modelDir, "*.model3.json");
            if (manifests.Length > 0)
            {
                string json = File.ReadAllText(manifests[0], Encoding.UTF8);
                manifestJson = json;
                string rel = ReadJsonString(json, "Moc");
                if (!string.IsNullOrEmpty(rel)) { mocPath = CombineRel(modelDir, rel); }
                string[] texRel = ReadJsonStringArray(json, "Textures");
                if (texRel.Length > 0)
                {
                    texPaths = new string[texRel.Length];
                    for (int i = 0; i < texRel.Length; i++) { texPaths[i] = CombineRel(modelDir, texRel[i]); }
                }
            }
            if (mocPath == null || !File.Exists(mocPath))
            {
                string[] mocs = Directory.GetFiles(modelDir, "*.moc3");
                if (mocs.Length == 0) { LastError = "没有 moc3：" + modelDir; return false; }
                mocPath = mocs[0];
            }
            if (texPaths == null || texPaths.Length == 0)
            {
                string[] pngs = Directory.GetFiles(modelDir, "texture_*.png", SearchOption.AllDirectories);
                Array.Sort(pngs, StringComparer.Ordinal);
                if (pngs.Length == 0) { LastError = "没有贴图：" + modelDir; return false; }
                texPaths = pngs;
            }
            L("live2d model " + Path.GetFileName(mocPath) + " + " + texPaths.Length + " 张贴图");

            CoreVersion = (int)csmGetVersion();
            byte[] moc = File.ReadAllBytes(mocPath);
            IntPtr raw = Marshal.AllocHGlobal(moc.Length + 64);
            IntPtr mocBuf = new IntPtr((raw.ToInt64() + 63) / 64 * 64);
            Marshal.Copy(moc, 0, mocBuf, moc.Length);
            IntPtr m = csmReviveMocInPlace(mocBuf, (uint)moc.Length);
            if (m == IntPtr.Zero) { LastError = "csmReviveMocInPlace 失败"; return false; }
            uint size = csmGetSizeofModel(m);
            IntPtr mb = Marshal.AllocHGlobal((int)size + 64);
            _model = csmInitializeModelInPlace(m, new IntPtr((mb.ToInt64() + 63) / 64 * 64), size);
            if (_model == IntPtr.Zero) { LastError = "csmInitializeModelInPlace 失败"; return false; }
            L("live2d core " + (CoreVersion >> 16) + "." + (CoreVersion & 0xFFFF) + "  model ok");

            V2 canvas, origin; float ppu;
            csmReadCanvasInfo(_model, out canvas, out origin, out ppu);
            Width = outWidth;
            Height = (int)Math.Round(outWidth * canvas.Y / canvas.X);
            // 高瘦的模型（比如 1:1.875 的全身像）按宽算会顶出屏幕：按可用高度反算宽度
            if (maxHeight > 0 && Height > maxHeight)
            {
                Height = maxHeight;
                Width = (int)Math.Round(maxHeight * canvas.X / canvas.Y);
            }
            // 画布四周留白（CanvasPad）：模型自带的 canvas 是"静止姿势"的包围盒，
            // 动作/物理一摆（尾巴、头发）就会越过边界被裁掉 —— 桌宠窗口看起来"太小"。
            // 做法：把模型按 1/(1+2p) 缩小并整体往右下挪 p*canvas，四周就多出 p 的余量。
            float pad = CanvasPad;
            if (pad < 0f) { pad = 0f; } else if (pad > 0.25f) { pad = 0.25f; }
            _originX = origin.X + pad * canvas.X;
            _originY = origin.Y + pad * canvas.Y;
            _ppu = ppu;
            _scale = (float)Width / (canvas.X * (1f + 2f * pad));
            Frame = new byte[Width * Height * 4];
            // 半分辨率 + **向上取整**（以前写 Width/2：351 宽时 x>>1 会摸到 175 = 越界/错行，老 bug）
            // 试过 1/4 分辨率：快 19%，但蒙版边缘糊 4px，尾巴/头发边会缺一块，画质不能接受。
            _maskW = Math.Max(1, (Width + 1) / 2);
            _maskH = Math.Max(1, (Height + 1) / 2);
            _maskBuf = new byte[_maskW * _maskH];
            _maskSX = (float)_maskW / Width;
            _maskSY = (float)_maskH / Height;
            L("live2d canvas " + canvas.X + "x" + canvas.Y + " -> " + Width + "x" + Height);

            // 参数表
            _paramCount = csmGetParameterCount(_model);
            _pIds = csmGetParameterIds(_model);
            _pValues = csmGetParameterValues(_model);
            _paramIndex = new Dictionary<string, int>(StringComparer.Ordinal);
            _paramNames = new string[_paramCount];
            for (int i = 0; i < _paramCount; i++)
            {
                string id = Marshal.PtrToStringAnsi(Marshal.ReadIntPtr(_pIds, i * IntPtr.Size));
                _paramNames[i] = id ?? "";
                if (!string.IsNullOrEmpty(id)) { _paramIndex[id] = i; }
            }
            // 默认/上下限各拷一份：表情每帧从默认值起算，结果再夹回范围
            _def = ReadFloatArray(csmGetParameterDefaultValues(_model), _paramCount);
            _min = ReadFloatArray(csmGetParameterMinimumValues(_model), _paramCount);
            _max = ReadFloatArray(csmGetParameterMaximumValues(_model), _paramCount);
            _owned = new bool[_paramCount];
            // 2026-10-30：以前这里把**所有**非 Param* 参数压到最小值（注释写的是"关掉 example_model
            // 作者存进去的菜板/桌子"）。实测那句注释是错的 —— example_model 上只有 pointX/pointY/pointY2
            // （视线/头部朝向）会动，道具一个都没有；而全身骨骼模型的那几十个参数（LeanInput /
            // HipAngle* / Shoulder* / AngleXbs* / Divider*…）也被一起压了，头发和尾巴直接离位。
            // 现在默认**一个都不动**，要关某个道具由模型自己在 pet.json 里写 "hideParameters": [...]。
            // 自检工具可以用 ResetNonParamProps 把老行为打开做对照。
            if (ResetNonParamProps)
            {
                for (int i = 0; i < _paramCount; i++)
                {
                    string id = _paramNames[i];
                    if (id != null && id.Length > 0 && !id.StartsWith("Param"))
                    {
                        SetRaw(i, _min[i]);
                    }
                }
            }

            // 表情：model3.json 的 Expressions 里登记过的 12 个 exp3（换模型自动跟着换）
            LoadExpressions(modelDir, manifestJson, L);

            // 贴图（顺序照 model3.json 的 Textures）
            for (int i = 0; i < texPaths.Length; i++)
            {
                if (!File.Exists(texPaths[i])) { LastError = "缺贴图：" + texPaths[i]; return false; }
            }
            _textures = new Texture[texPaths.Length];
            for (int i = 0; i < texPaths.Length; i++)
            {
                _textures[i] = LoadTexture(texPaths[i]);
                // mip 链：4096 贴图缩到 ~680px 是 6 倍缩小，只采 4 个 texel 必然糊。
                // 建到"边长 <= 2×画布宽"为止（再小也采不到），比整条链省内存。
                // 只有"贴图远大于画布"时 mip 才划算：example_model 2048/580=2.9x 反而更慢，
                // 高清版 4096/351=11.7x 才是 mip 的主场（实测 −28%）。
                if (MipEnabled && _textures[i].W >= Width * 4) { BuildMips(_textures[i], Width); _textures[i].UseMips = true; }
                if (_textures[i].Levels > 1) { _textures[i].Mip = _textures[i].Mips[1]; }
            }
            long texels = 0;
            for (int i = 0; i < _textures.Length; i++)
            {
                texels += (long)_textures[i].W * _textures[i].H;
            }
            double megapixels = texels / 1e6;
            L("live2d textures " + _textures.Length + "  (" + string.Join(", ", Array.ConvertAll(_textures, t => t.W + "x" + t.H)) + ")"
                + "  " + megapixels.ToString("0.0") + " MP ≈ " + (texels * 4 / 1048576) + " MB");
            if (megapixels > 20.0)
            {
                // 桌宠是 CPU 软件光栅化，贴图大小直接决定每帧耗时：2048 那套 9.5ms/帧，
                // 这张 155MP 的实测 40~135ms/帧 —— 能跑，但会掉到 ~20fps
                L("警告：贴图合计 " + megapixels.ToString("0.0") + " MP 偏大，这个尺寸下软件光栅会很慢，"
                    + "建议换 2048 或更小的贴图版本");
            }
            L("live2d textures " + _textures.Length + "  (" + string.Join(", ", Array.ConvertAll(_textures, t => t.W + "x" + t.H)) + ")");
            // 按输出尺寸挑 mip：460px 画 2048 贴图 = 每个像素跨 4 个纹素，cache 全浪费，
            // 换成 512 那层后是 1:1 左右（观感不降反升，缩小本来就是这么做的）
            _texUse = new Texture[_textures.Length];
            for (int i = 0; i < _textures.Length; i++)
            {
                _texUse[i] = PickMip(_textures[i], Width);
            }
            L("live2d 采样 原图 + 双线性：" + TextureInfo());

            // drawable 元数据 + 固定几何（UV/索引）
            _drawableCount = csmGetDrawableCount(_model);
            IntPtr vcounts = csmGetDrawableVertexCounts(_model);
            IntPtr uvs = csmGetDrawableVertexUvs(_model);
            IntPtr icounts = csmGetDrawableIndexCounts(_model);
            IntPtr indices = csmGetDrawableIndices(_model);
            IntPtr texIdx = csmGetDrawableTextureIndices(_model);
            IntPtr ops = csmGetDrawableOpacities(_model);
            IntPtr orders = csmGetDrawableRenderOrders(_model);
            IntPtr maskCounts = csmGetDrawableMaskCounts(_model);
            IntPtr masks = csmGetDrawableMasks(_model);

            _shapes = new Shape[_drawableCount];
            _order = new List<int>();
            int masked = 0;
            for (int d = 0; d < _drawableCount; d++)
            {
                int vn = Marshal.ReadInt32(vcounts, d * 4);
                int inx = Marshal.ReadInt32(icounts, d * 4);
                float op = Marshal.PtrToStructure<float>(IntPtr.Add(ops, d * 4));
                // 只在"没有几何"时跳过。**不能再按初始透明度筛**：蒙版源画师通常就是不可见的，
                // 丢掉它 → 引用它的 drawable 拿不到蒙版 → 完全不裁剪（胸口露肤色就是这么来的）。
                // 透明度在渲染时判断，跳过一个不可见图层比丢掉蒙版便宜得多。
                if (vn <= 0 || inx <= 0) { continue; }

                var sh = new Shape();
                sh.Vn = vn;
                sh.Tex = Marshal.ReadInt32(texIdx, d * 4);
                sh.Opacity = op;
                sh.U = new float[vn];
                sh.V = new float[vn];
                sh.Raw = new float[vn * 2];
                sh.Px = new float[vn];
                sh.Py = new float[vn];
                sh.Mx = new float[vn];
                sh.My = new float[vn];
                IntPtr pUv = Marshal.ReadIntPtr(uvs, d * IntPtr.Size);
                for (int k = 0; k < vn; k++)
                {
                    sh.U[k] = Marshal.PtrToStructure<float>(IntPtr.Add(pUv, k * 8));
                    sh.V[k] = Marshal.PtrToStructure<float>(IntPtr.Add(pUv, k * 8 + 4));
                }
                sh.Idx = new short[inx];
                IntPtr pIdx = Marshal.ReadIntPtr(indices, d * IntPtr.Size);
                for (int k = 0; k < inx; k++) { sh.Idx[k] = Marshal.ReadInt16(IntPtr.Add(pIdx, k * 2)); }

                int mc = Marshal.ReadInt32(maskCounts, d * 4);
                if (mc > 0)
                {
                    IntPtr pMask = Marshal.ReadIntPtr(masks, d * IntPtr.Size);
                    sh.MaskIds = new int[mc];
                    for (int k = 0; k < mc; k++) { sh.MaskIds[k] = Marshal.ReadInt32(pMask, k * 4); }
                    masked++;
                    _hasMasks = true;
                }
                _shapes[d] = sh;
                _order.Add(d);
            }
            // 留一份 render order 快照：排查"谁盖住谁"时用（RenderOrderOf）
            _renderOrder = new int[_drawableCount];
            for (int d = 0; d < _drawableCount; d++) { _renderOrder[d] = Marshal.ReadInt32(orders, d * 4); }
            SortDrawOrder();          // 用统一比较器（含动态加权后的稳定排序）
            LoadPartNames(modelDir);  // cdi3 的部件名 → 支持按名字抬图层（DrawablesInParts）
            L("live2d drawables " + _order.Count + " / " + _drawableCount + "（带蒙版 " + masked + "）");

            _partOpacity = new float[csmGetPartCount(_model)];
            _partParents = csmGetPartParentPartIndices(_model);
            _drawableParents = csmGetDrawableParentPartIndices(_model);
            _partOpsPtr = csmGetPartOpacities(_model);

            Ready = true;
            LastError = "";
            return true;
        }
        catch (Exception ex)
        {
            LastError = ex.GetType().Name + ": " + ex.Message;
            return false;
        }
    }

    float[] _partOpacity;
    IntPtr _partParents, _drawableParents, _partOpsPtr;
    Texture[] _texUse;   // 按输出尺寸选好的 mip 层

    /// <summary>
    /// 决定每个贴图用哪一层、怎么采样。
    ///
    /// **默认用原图 + 双线性 = 和第一刀那版一模一样的像素**（用户实测：任何形式的缩图
    /// 都会让线稿边缘发虚，1024 那层也不例外）。速度靠光栅化去省，不靠降纹理质量。
    /// 缩图（mip）只在自检里用 DebugMip 打开做对照。
    /// </summary>
    static Texture PickMip(Texture t, int outWidth)
    {
        Texture best = t;
        if (DebugMip == 2 && t.Mip != null) { best = t.Mip; }
        // 默认原图；露出的纹素比输出像素还少的极端情况（小贴图放大）也还是双线性
        best.Fast = DebugFast >= 0 ? (DebugFast == 1) : false;
        return best;
    }

    /// <summary>自检用：0 = 自动；1 = 用原图；2 = 用半分辨率；3 = 用四分之一。</summary>
    public static int DebugMip = 0;
    /// <summary>自检用：-1 = 自动；0 = 强制双线性；1 = 强制最近邻。</summary>
    public static int DebugFast = -1;
    /// <summary>自检用：load 时是否把非 Param* 参数压到最小值（老行为，默认关）。</summary>
    public static bool ResetNonParamProps = false;
    /// <summary>自检用：只画这一个 drawable（-1 = 全都画），用来认"这块是谁画的"。</summary>
    public static int DebugOnlyDrawable = -1;
    /// <summary>自检用：统计每个 drawable 往这个矩形里写了多少像素（-1 = 关）。</summary>
    public static int DebugTraceX1 = -1, DebugTraceY1 = -1, DebugTraceX2 = -1, DebugTraceY2 = -1;
    /// <summary>自检用：DebugTrace 区域的写入计数，下标 = drawable。</summary>
    public int[] TraceHits;
    /// <summary>自检用：每画完一个 drawable，记录探针像素的颜色（0xRRGGBB，-1 = 没记录）。</summary>
    public int[] TraceColor;
    int _traceCurrent = -1;
    /// <summary>自检用：忽略所有蒙版（判断"洞"是网格本身的还是蒙版裁出来的）。</summary>
    public static bool DebugNoMasks = false;
    /// <summary>
    /// 是否用 mip 链 + 三线性采样。**默认关**（2026-10-31 实测：开了之后画面更平、
    /// 而且每帧从 8ms 涨到 18ms —— 双输）。官方 WebGL 有 GPU 才划算。
    /// 想对比可以在自检里把它设 true。
    /// </summary>
    public static bool MipEnabled = false;   // 高清版开 mip 会多占 ~200MB 直接 OOM（见 §10.23）

    /// <summary>
    /// 建 mip 链：每层 2×2 平均（预乘空间里平均才正确）。
    /// 一直建到"边长 ≤ 2×画布宽"就停 —— 再小的层在 680px 画布上永远采不到，
    /// 白占内存（4096² 的整条链要多 1/3，5 张贴图就是 100MB+）。
    /// </summary>
    static void BuildMips(Texture t, int canvasWidth)
    {
        int stopBelow = Math.Max(64, canvasWidth * 2);
        var list = new System.Collections.Generic.List<Texture>();
        list.Add(t);
        Texture cur = t;
        while (cur.W > stopBelow && cur.H > stopBelow && list.Count < 6)
        {
            cur = Half(cur);
            list.Add(cur);
        }
        t.Mips = list.ToArray();
        t.Levels = list.Count;
    }

    /// <summary>2×2 平均出半分辨率（预乘空间里平均才正确），再套一层。</summary>
    static Texture Half(Texture src)
    {
        int w = Math.Max(1, src.W / 2), h = Math.Max(1, src.H / 2);
        var dst = new Texture { W = w, H = h, Px = new byte[w * h * 4] };
        for (int y = 0; y < h; y++)
        {
            int sy0 = y * 2, sy1 = Math.Min(src.H - 1, sy0 + 1);
            for (int x = 0; x < w; x++)
            {
                int sx0 = x * 2, sx1 = Math.Min(src.W - 1, sx0 + 1);
                int o00 = (sy0 * src.W + sx0) * 4, o10 = (sy0 * src.W + sx1) * 4;
                int o01 = (sy1 * src.W + sx0) * 4, o11 = (sy1 * src.W + sx1) * 4;
                int o = (y * w + x) * 4;
                for (int c = 0; c < 4; c++)
                {
                    dst.Px[o + c] = (byte)((src.Px[o00 + c] + src.Px[o10 + c]
                                          + src.Px[o01 + c] + src.Px[o11 + c] + 2) >> 2);
                }
            }
        }
        return dst;
    }

    static Texture LoadTexture(string path)
    {
        using (var bmp = new Bitmap(path))
        {
            int w = bmp.Width, h = bmp.Height;
            var t = new Texture { W = w, H = h, Px = new byte[w * h * 4] };
            var data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly,
                PixelFormat.Format32bppArgb);
            try
            {
                var row = new byte[data.Stride];
                for (int y = 0; y < h; y++)
                {
                    // UV 的 V 轴朝上：这里直接把图上下翻转，后面就不用逐像素算 1-v
                    int srcY = h - 1 - y;
                    Marshal.Copy(IntPtr.Add(data.Scan0, srcY * data.Stride), row, 0, data.Stride);
                    for (int x = 0; x < w; x++)
                    {
                        byte b = row[x * 4 + 0], g = row[x * 4 + 1], r = row[x * 4 + 2], a = row[x * 4 + 3];
                        int o = (y * w + x) * 4;
                        t.Px[o + 0] = (byte)(b * a / 255);   // 预乘
                        t.Px[o + 1] = (byte)(g * a / 255);
                        t.Px[o + 2] = (byte)(r * a / 255);
                        t.Px[o + 3] = a;
                    }
                }
            }
            finally { bmp.UnlockBits(data); }
            return t;
        }
    }

    void SetRaw(int index, float value)
    {
        Marshal.StructureToPtr(value, IntPtr.Add(_pValues, index * 4), false);
    }

    float GetRaw(int index)
    {
        return Marshal.PtrToStructure<float>(IntPtr.Add(_pValues, index * 4));
    }

    void SetRawClamped(int index, float value)
    {
        if (value < _min[index]) { value = _min[index]; }
        else if (value > _max[index]) { value = _max[index]; }
        SetRaw(index, value);
    }

    static float[] ReadFloatArray(IntPtr ptr, int count)
    {
        var arr = new float[count];
        for (int i = 0; i < count; i++) { arr[i] = Marshal.PtrToStructure<float>(IntPtr.Add(ptr, i * 4)); }
        return arr;
    }

    /// <summary>
    /// 把对 <paramref name="id"/> 的写改投到 <paramref name="target"/>。
    /// 用在"物理输出参数"上：VTube 导出的模型里 ParamAngleX 是物理算出来的，
    /// 我们直接写它会在 PreUpdate 里被打回去；真正的源头是非 Param 前缀的采集参数 AngleX。
    /// </summary>
    public void SetParamRedirect(string id, string target)
    {
        if (string.IsNullOrEmpty(id) || string.IsNullOrEmpty(target)) { return; }
        _redirect[id] = target;
    }

    /// <summary>看看某个参数当前被改投到哪儿了（自检/日志用）。</summary>
    public string RedirectOf(string id)
    {
        string src;
        return (id != null && _redirect.TryGetValue(id, out src)) ? src : null;
    }

    /// <summary>按 id 设参数；没有这个参数就静默忽略。</summary>
    public void Set(string id, float value)
    {
        if (!Ready) { return; }
        if (_redirect.Count > 0 && id != null)
        {
            // 物理输出参数（VTube 导出的模型把 ParamAngleX/Y/Z 当物理输出）：写它会被
            // PreUpdate 立刻覆盖回去，所以要改写到真正的源头 AngleX/AngleY/AngleZ。
            string src;
            if (_redirect.TryGetValue(id, out src)) { id = src; }
        }
        int i;
        if (!_paramIndex.TryGetValue(id, out i)) { return; }
        if (_owned != null && _owned[i])
        {
            // 表情占着这个参数（调皮的笑眼 / 哭的半闭眼 / 晕晕的眯眼都靠 Add 到 EyeOpen）：
            // 每帧驱动在这里让路，否则眨眼一帧就把表情抹平了。
            _suppressed++;
            return;
        }
        SetRaw(i, value);
    }

    /// <summary>
    /// 口型：显式命令驱动，连表情也要让路 —— 说话时嘴必须动。
    /// 值按 Cubism 惯例夹在 0..1（model3.json 的 LipSync 组就指向 ParamMouthOpenY）。
    /// </summary>
    public void SetMouth(float value)
    {
        if (!Ready) { return; }
        int i;
        if (!_paramIndex.TryGetValue(_mouthId, out i)) { return; }
        if (value < 0f) { value = 0f; } else if (value > 1f) { value = 1f; }
        SetRaw(i, value);
    }

    public bool HasMouth
    {
        get { return Ready && _paramIndex.ContainsKey(_mouthId); }
    }

    /// <summary>读一个参数当前值（自检用：验证表情/口型真的落到参数上了）。</summary>
    public float Peek(string id)
    {
        int i;
        if (!Ready || !_paramIndex.TryGetValue(id, out i)) { return float.NaN; }
        return GetRaw(i);
    }

    /// <summary>模型里的全部参数名（自检/诊断用，顺序和 Peek 无关）。</summary>
    public string[] ParameterNames
    {
        get { return _paramNames == null ? new string[0] : (string[])_paramNames.Clone(); }
    }

    /// <summary>参数的下限（自检用：找"哪个开关能关掉道具"）。</summary>
    public float PeekMin(string id)
    {
        int i;
        if (!Ready || !_paramIndex.TryGetValue(id, out i)) { return float.NaN; }
        return _min[i];
    }

    // ── 物理用的一组底层访问（physics.cs 每帧要按下标读写参数） ──
    public int ParamCount { get { return Ready ? _paramCount : 0; } }
    public int ParamIndexOf(string id)
    {
        int i;
        if (!Ready || string.IsNullOrEmpty(id) || !_paramIndex.TryGetValue(id, out i)) { return -1; }
        return i;
    }
    public float GetParamAt(int i)
    {
        if (!Ready || i < 0 || i >= _paramCount) { return 0f; }
        return GetRaw(i);
    }
    public void SetParamAt(int i, float v)
    {
        if (!Ready || i < 0 || i >= _paramCount) { return; }
        SetRawClamped(i, v);
    }
    public float ParamMinAt(int i) { return Ready && i >= 0 && i < _paramCount ? _min[i] : 0f; }
    public float ParamMaxAt(int i) { return Ready && i >= 0 && i < _paramCount ? _max[i] : 0f; }
    public float ParamDefaultAt(int i) { return Ready && i >= 0 && i < _paramCount ? _def[i] : 0f; }

    /// <summary>
    /// 每帧在 csmUpdateModel **之前**跑的一步（物理用）。null = 没接。
    /// 物理必须在这里跑：它写参数 → core 求值 → 我们才拿到变形后的顶点。
    /// </summary>
    public Action<double> PreUpdate;
    double _lastFrameDt = 1.0 / 30.0;
    /// <summary>BeginFrame 时把真实帧间隔记下来（物理按它推进）。</summary>
    public void SetFrameDelta(double seconds)
    {
        if (seconds > 0.0 && seconds < 0.5) { _lastFrameDt = seconds; }
    }

    /// <summary>底层 csm 模型句柄（自检工具直接读 core 的活数据用）。</summary>
    public IntPtr ModelHandle { get { return _model; } }

    /// <summary>
    /// 把指定下标的 drawable 藏起来（给"模型里自带一块静态标记网格、又没有参数能关"的情况用）。
    /// 名单来自 pet.json 的 `hideDrawables`。**藏掉的 drawable 仍然可以当蒙版源**，
    /// 所以只影响它自己不被画出来。
    /// </summary>
    public int HideDrawables(IEnumerable<int> ids)
    {
        if (!Ready || ids == null || _shapes == null) { return 0; }
        int n = 0;
        foreach (int d in ids)
        {
            if (d < 0 || d >= _shapes.Length || _shapes[d] == null) { continue; }
            _shapes[d].Hidden = true;
            n++;
        }
        return n;
    }

    /// <summary>自检用：把 HideDrawables 藏起来的放回去。</summary>
    public void ShowDrawables(IEnumerable<int> ids)
    {
        if (!Ready || ids == null || _shapes == null) { return; }
        foreach (int d in ids)
        {
            if (d < 0 || d >= _shapes.Length || _shapes[d] == null) { continue; }
            _shapes[d].Hidden = false;
        }
    }

    /// <summary>
    /// 自检：这一帧有哪些 drawable 盖住了画布上的 (x,y)（按绘制顺序，最后一行在最上面）。
    /// 用来查"脸上那一坨黑的是谁画的"。
    /// </summary>
    public string[] HitTest(int x, int y)
    {
        var lines = new List<string>();
        if (!Ready || _order == null || _pValues == IntPtr.Zero) { return lines.ToArray(); }
        foreach (int d in _order)
        {
            Shape sh = _shapes[d];
            if (sh == null || sh.Px == null) { continue; }
            float op = _opacities[d] * PartOpacity(Marshal.ReadInt32(IntPtr.Add(_drawableParents, d * 4)));
            if (op <= 0.003f) { continue; }
            float minX = float.MaxValue, maxX = float.MinValue;
            float minY = float.MaxValue, maxY = float.MinValue;
            for (int k = 0; k < sh.Vn; k++)
            {
                if (sh.Px[k] < minX) { minX = sh.Px[k]; }
                if (sh.Px[k] > maxX) { maxX = sh.Px[k]; }
                if (sh.Py[k] < minY) { minY = sh.Py[k]; }
                if (sh.Py[k] > maxY) { maxY = sh.Py[k]; }
            }
            if (x < minX || x > maxX || y < minY || y > maxY) { continue; }
            var masks = new StringBuilder();
            if (sh.MaskIds != null)
            {
                for (int k = 0; k < sh.MaskIds.Length; k++)
                {
                    if (k > 0) { masks.Append(','); }
                    masks.Append(sh.MaskIds[k]);
                }
            }
            lines.Add("#" + d + "  tex=" + sh.Tex + "  op=" + op.ToString("0.00")
                + "  masks=[" + masks + "]  bbox=x" + ((int)minX) + ".." + ((int)maxX)
                + " y" + ((int)minY) + ".." + ((int)maxY) + "  vn=" + sh.Vn);
        }
        return lines.ToArray();
    }

    /// <summary>
    /// 把指定参数压到下限（用来关掉模型作者存进去的道具/桌布之类）。
    /// 名单来自模型目录的 pet.json（`"hideParameters": [...]`），**不再全量压** ——
    /// 全量压会把全身骨骼模型的 LeanInput / HipAngle* 一起拽走，头发尾巴直接离位。
    /// 返回真正压下去的个数。
    /// </summary>
    public int HideParameters(IEnumerable<string> ids)
    {
        if (!Ready || ids == null) { return 0; }
        int n = 0;
        foreach (string id in ids)
        {
            int i;
            if (string.IsNullOrEmpty(id) || !_paramIndex.TryGetValue(id.Trim(), out i)) { continue; }
            SetRaw(i, _min[i]);
            n++;
        }
        return n;
    }

    /// <summary>实际用的贴图尺寸（挑完 mip 之后），末尾带 ! 的表示走最近邻。日志/自检用。</summary>
    public string TextureInfo()
    {
        if (_texUse == null) { return "(none)"; }
        var sb = new StringBuilder();
        for (int i = 0; i < _texUse.Length; i++)
        {
            if (i > 0) { sb.Append(", "); }
            sb.Append(_texUse[i].W).Append('x').Append(_texUse[i].H);
            if (_texUse[i].Fast) { sb.Append('!'); }
        }
        return sb.ToString();
    }

    // —— 表情 ——

    /// <summary>登记过的表情名（model3.json 的 Name 和 exp3 文件名都算），调试/自检用。</summary>
    public string[] ExpressionNames
    {
        get
        {
            if (_expressions == null) { return new string[0]; }
            var list = new List<string>(_expressions.Keys);
            list.Sort(StringComparer.Ordinal);
            return list.ToArray();
        }
    }

    /// <summary>当前目标表情名；空串 = 没戴。</summary>
    public string ExpressionName
    {
        get { return _exprTo == null ? "" : _exprTo.Name; }
    }

    /// <summary>当前表情 + 它占了哪几个参数（"调皮 (3 个参数：...)"），换表情时写一次，给日志用。</summary>
    public string OwnedSummary { get { return _ownedSummary; } }

    /// <summary>最近一次 SetExpression 用了模型里没有的名字；空串 = 没出错。</summary>
    public string LastExpressionMiss { get { return _exprMiss; } }

    /// <summary>本帧被表情压掉的驱动写入次数（>0 说明"让路"真的发生了）。</summary>
    public int SuppressedWrites { get { return _suppressed; } }

    /// <summary>戴/摘表情。名字 = model3.json 的 Name 或 exp3 文件名（不带 .exp3.json）；空 = 摘。</summary>
    public void SetExpression(string name)
    {
        if (!Ready) { return; }
        string key = (name ?? "").Trim();
        Expression next = null;
        _exprMiss = "";
        if (key.Length > 0 && _expressions != null && !_expressions.TryGetValue(key, out next))
        {
            next = null;
            _exprMiss = key;
        }
        if (ReferenceEquals(next, _exprTo)) { return; }
        _exprFrom = _exprTo;
        _exprTo = next;
        _exprAt = -1.0;          // 下一帧按真实时间起算（帧率变了也不会跳）
        if (_exprFrom == null) { _exprFrom = next; _exprTo = next; }   // 第一次戴：不用交叉
        _ownedSummary = DescribeExpression(next);
    }

    string DescribeExpression(Expression e)
    {
        if (e == null) { return "(none)"; }
        var sb = new StringBuilder();
        sb.Append(e.Name).Append(" (").Append(e.Mods.Length).Append(" 个参数：");
        for (int i = 0; i < e.Mods.Length; i++)
        {
            if (i > 0) { sb.Append(' '); }
            sb.Append(_paramNames[e.Mods[i].Index]);
        }
        sb.Append(')');
        return sb.ToString();
    }

    /// <summary>
    /// 每帧第一步：把表情（含切换时的交叉淡入淡出）写进参数。
    /// **必须在呼吸/眨眼/角度之前调用** —— 见文件头的顺序说明。
    /// </summary>
    public void BeginFrame(double ms)
    {
        if (!Ready) { return; }
        _suppressed = 0;
        Array.Clear(_owned, 0, _owned.Length);
        if (_exprFrom == null && _exprTo == null) { return; }

        if (_exprAt < 0.0) { _exprAt = ms; }
        float w = (float)((ms - _exprAt) / EXPR_FADE_MS);
        if (w < 0f) { w = 0f; } else if (w > 1f) { w = 1f; }
        if (w >= 1f) { _exprFrom = null; }   // 淡完了，旧的那张就不用再算

        // 先从模型默认值起算：Add/Multiply 都需要一个确定的基准，
        // 不然淡入淡出的每一帧都会在上一次的结果上接着叠。
        MarkAndReset(_exprFrom, w < 1f ? 1f - w : 0f);
        MarkAndReset(_exprTo, _exprFrom == null ? 1f : w);

        ApplyExpression(_exprFrom, _exprFrom == null ? 0f : 1f - w);
        ApplyExpression(_exprTo, _exprFrom == null ? 1f : w);
    }

    /// <summary>把这张表情改到的参数回默认值，并标记"本帧别让驱动写"。</summary>
    void MarkAndReset(Expression e, float weight)
    {
        if (e == null || weight <= 0f) { return; }
        for (int i = 0; i < e.Mods.Length; i++)
        {
            int idx = e.Mods[i].Index;
            SetRawClamped(idx, _def[idx]);
            _owned[idx] = true;
        }
    }

    void ApplyExpression(Expression e, float weight)
    {
        if (e == null || weight <= 0f) { return; }
        for (int i = 0; i < e.Mods.Length; i++)
        {
            ExprMod m = e.Mods[i];
            float cur = GetRaw(m.Index);
            float target;
            switch (m.Blend)
            {
                case BLEND_MULTIPLY: target = cur * m.Value; break;
                case BLEND_OVERWRITE: target = m.Value; break;
                default: target = cur + m.Value; break;
            }
            if (weight < 0.999f) { target = cur + (target - cur) * weight; }
            SetRawClamped(m.Index, target);
        }
    }

    float PartOpacity(int part)
    {
        float v = 1f;
        int guard = 0;
        int n = _partOpacity.Length;
        while (part >= 0 && part < n && guard++ < 64)
        {
            v *= _partOpacity[part];
            part = Marshal.ReadInt32(IntPtr.Add(_partParents, part * 4));
        }
        return v;
    }

    /// <summary>算一帧：先把参数设好（调用方用 Set），再 Update + 光栅化。</summary>
    public void Tick()
    {
        if (!Ready) { return; }
        // 物理：必须在 csmUpdateModel **之前**写参数，core 求值时才会带上头发的形变
        if (PreUpdate != null) { PreUpdate(_lastFrameDt); }
        // part 透明度（每帧读一次，很便宜）
        for (int i = 0; i < _partOpacity.Length; i++)
        {
            _partOpacity[i] = Marshal.PtrToStructure<float>(IntPtr.Add(_partOpsPtr, i * 4));
        }
        csmResetDrawableDynamicFlags(_model);
        long t0 = Stopwatch.GetTimestamp();
        csmUpdateModel(_model);
        long t1 = Stopwatch.GetTimestamp();

        // core 的可见性标记：255 个不可见的图层**不该画**（以前只按透明度筛，于是多画了一层）
        if (_visFlags == null || _visFlags.Length < _drawableCount) { _visFlags = new byte[_drawableCount]; }
        Marshal.Copy(csmGetDrawableDynamicFlags(_model), _visFlags, 0, _drawableCount);
        // drawable 透明度是"活"的：参数一变它就变（黑脸 key1=1 会让 #641 从 0 变 0.871）。
        // 以前只在 Load 读一次，于是所有靠透明度切换的图层（表情、道具、眼皮变体）全都不灵 ——
        // 这也解释了那 23 个 exp3"戴上去没反应"。
        if (_opacities == null || _opacities.Length < _drawableCount) { _opacities = new float[_drawableCount]; }
        Marshal.Copy(csmGetDrawableOpacities(_model), _opacities, 0, _drawableCount);
        // 每个 drawable 的乘色（Cubism 5 的 multiplyColors）：example_model_full 有 22 层不是 (1,1,1,1)，
        // 不乘就是画错颜色（鲸语那个项目正是为这个给官方渲染器打了补丁）。
        if (_mulColors == null || _mulColors.Length < _drawableCount * 4) { _mulColors = new float[_drawableCount * 4]; }
        Marshal.Copy(csmGetDrawableMultiplyColors(_model), _mulColors, 0, _drawableCount * 4);

        Array.Clear(Frame, 0, Frame.Length);
        IntPtr vpos = csmGetDrawableVertexPositions(_model);
        _vposFrame = vpos;
        LastDrawables = 0;
        LastMaskDraws = 0;
        LastMaskSkipped = 0;
        LastMaskCached = 0;
        LastPixels = 0;

        // ── ① 预处理（单线程）────────────────────────────────────────────
        // 这一帧画谁、屏幕坐标、蒙版源、乘色，全部先算好塞进 _drawBuf。
        // 光栅化阶段只读这张表，可以安全地按条带并行。
        if (_drawBuf == null || _drawBuf.Length < _drawableCount || _maskBuilt == null || _maskBuilt.Length < _drawableCount)
        {
            _drawBuf = new DrawRec[_drawableCount];
            _maskBuilt = new bool[_drawableCount];
        }
        Array.Clear(_maskBuilt, 0, _maskBuilt.Length);
        _drawCount = 0;
        int maskDraws = 0;

        foreach (int d in _order)
        {
            Shape sh = _shapes[d];
            if (sh == null) { continue; }
            if (sh.Hidden) { continue; }                                // pet.json 点名的静态标记网格
            if ((_visFlags[d] & 1) == 0) { continue; }                   // core 说这层不可见（表情/服装的备用图层）
            if (DebugOnlyDrawable >= 0 && d != DebugOnlyDrawable) { continue; }
            if (sh.Tex < 0 || sh.Tex >= _textures.Length) { continue; }

            // 先判可见性再算坐标：example_model 有 269 个 drawable、其中 176 个常驻不可见，
            // 每个都跑一遍 BuildScreen 是白费（蒙版源虽然保留在 _shapes 里，但它们只当蒙版用）。
            float op = _opacities[d] * PartOpacity(Marshal.ReadInt32(IntPtr.Add(_drawableParents, d * 4)));
            if (op <= 0.003f) { continue; }

            BuildScreen(sh, d, vpos, _scale, sh.Px, sh.Py);

            bool hasMask = false;
            if (!DebugNoMasks && sh.MaskIds != null && _hasMasks)
            {
                hasMask = true;   // 与旧版一致：只要声明了蒙版就走蒙版路径（哪怕源全被跳过 →
                                  // 全零蒙版 = 整层不画），不能因为"没有有效源"就改成不裁
                // 蒙版每帧重画。**试过缓存**（按 core 的 dynamic flags 判"蒙版源变了没有"）：
                // 实测画面差异 89k 像素 —— 那套 flag 并不能可靠反映顶点变化，缓存会拿到过期蒙版，
                // 已回滚。要做必须自己算蒙版源的顶点 bbox 变化，见 §10.23。
                // 但蒙版源的**屏幕坐标**一帧只算一次（同一个源常被好几层共用，原来会重复算）。
                for (int mi = 0; mi < sh.MaskIds.Length; mi++)
                {
                    int mid = sh.MaskIds[mi];
                    if (mid < 0 || mid >= _drawableCount) { continue; }
                    Shape msh = _shapes[mid];
                    if (msh == null || msh.Tex < 0 || msh.Tex >= _textures.Length) { continue; }
                    if (!_maskBuilt[mid]) { _maskBuilt[mid] = true; }
                    maskDraws++;
                }
            }

            float minY = float.MaxValue, maxY = float.MinValue;
            for (int i = 0; i < sh.Vn; i++)
            {
                float yy = sh.Py[i];
                if (yy < minY) { minY = yy; }
                if (yy > maxY) { maxY = yy; }
            }

            int mulR = (int)(_mulColors[d * 4 + 0] * 256f);
            int mulG = (int)(_mulColors[d * 4 + 1] * 256f);
            int mulB = (int)(_mulColors[d * 4 + 2] * 256f);
            if (mulR > 256) { mulR = 256; } else if (mulR < 0) { mulR = 0; }
            if (mulG > 256) { mulG = 256; } else if (mulG < 0) { mulG = 0; }
            if (mulB > 256) { mulB = 256; } else if (mulB < 0) { mulB = 0; }

            DrawRec rec;
            rec.D = d;
            rec.Op = op;
            rec.HasMask = hasMask;
            rec.MinY = minY;
            rec.MaxY = maxY;
            rec.MulR = mulR;
            rec.MulG = mulG;
            rec.MulB = mulB;
            _drawBuf[_drawCount++] = rec;
        }
        LastDrawables = _drawCount;
        LastMaskDraws = maskDraws;

        // ── ② 光栅化：条带并行（调试追踪时强制串行，避免计数器打架）──
        EnsureBands();
        bool serial = _bandCount <= 1 || TraceHits != null || TraceColor != null;
        if (serial)
        {
            if (_serialBand == null || _serialBand.Mask.Length != _maskW * _maskH) { _serialBand = MakeBand(0, Height, _maskBuf); }
            Band sb = _serialBand;
            sb.Y0 = 0; sb.Y1 = Height; sb.M0 = 0; sb.M1 = _maskH;
            sb.Pixels = 0; sb.MaskDraws = 0;
            RasterBand(sb);
        }
        else
        {
            for (int k = 0; k < _bandCount; k++) { _bands[k].Pixels = 0; _bands[k].MaskDraws = 0; }
            int errs = 0;
            string firstErr = null;
            bool timedOut = false;
            using (CountdownEvent done = new CountdownEvent(_bandCount))
            {
                for (int k = 0; k < _bandCount; k++)
                {
                    Band b = _bands[k];
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        try { RasterBand(b); }
                        catch (Exception ex)
                        {
                            // 条带里抛异常**绝对不能让它冒到线程池外面**：
                            // .NET 2.0+ 的线程池未捕获异常会直接结束进程（桌宠会静默消失）。
                            Interlocked.Increment(ref errs);
                            if (firstErr == null) { firstErr = ex.GetType().Name + ": " + ex.Message; }
                        }
                        finally { done.Signal(); }
                    });
                }
                // 超时兜底：线程池被别的东西占满时，UI 线程绝不能永远卡在 Wait 上。
                if (!done.Wait(3000))
                {
                    timedOut = true;
                    for (int k = 0; k < _bandCount; k++) { _bands[k].Pixels = 0; _bands[k].MaskDraws = 0; }
                }
            }
            if (timedOut) { FallBackToSerial("条带并行超时（3s）"); }
            else if (errs > 0) { FallBackToSerial("条带里抛异常 " + errs + " 次，首条：" + firstErr); }
        }
        long pxTotal = 0;
        if (serial) { pxTotal = _serialBand.Pixels; }
        else { for (int k = 0; k < _bandCount; k++) { pxTotal += _bands[k].Pixels; } }
        LastPixels = pxTotal;

        long t2 = Stopwatch.GetTimestamp();
        UpdateMs = (t1 - t0) * 1000.0 / Stopwatch.Frequency;
        RasterMs = (t2 - t1) * 1000.0 / Stopwatch.Frequency;
    }

    /// <summary>并行出过事（异常/超时）时的兜底：退回串行，并把这个错误留给日志。</summary>
    void FallBackToSerial(string why)
    {
        if (LastBandError == null) { LastBandError = why; }
        BandCount = 1;      // 之后一直串行，别再冒一次险
    }

    /// <summary>条带并行出过的第一个错误（petwindow 的 5 秒日志会打出来）。</summary>
    public string LastBandError { get; private set; }

    int[] _renderOrder;
    /// <summary>某个 drawable 的 render order（排查"谁盖住谁"用；模型没加载返回 int.MinValue）。</summary>
    public int RenderOrderOf(int d)
    {
        return (_renderOrder != null && d >= 0 && d < _renderOrder.Length) ? _renderOrder[d] : int.MinValue;
    }

    // ── 按部件名的动态图层顺序（2026-11-01）──────────────────────────────
    // 模型里前臂（部件「手臂→」，order 79~104）画在胸口（「胸」/「胸衣」323~347）之前，
    // 所以抬手时前臂被上半身挡住。只能在"抬手时"把前臂层临时抬到胸口之后 ——
    // 常驻抬高会把自然下垂时"手在身后"的遮挡也改掉，那是作者要的效果。
    string[] _partOfDrawable;      // drawable → 部件名（cdi3.json 的 Name）
    int[] _boost;                  // 每个 drawable 临时加的 order
    int[] _boostedNow;             // 上一次实际生效的集合（没变就不重排）

    /// <summary>按部件名（子串匹配）找 drawable 索引。</summary>
    public int[] DrawablesInParts(string namePart)
    {
        if (_partOfDrawable == null || string.IsNullOrEmpty(namePart)) { return new int[0]; }
        var list = new List<int>();
        for (int d = 0; d < _partOfDrawable.Length; d++)
        {
            string nm = _partOfDrawable[d];
            if (nm != null && nm.IndexOf(namePart, StringComparison.Ordinal) >= 0) { list.Add(d); }
        }
        return list.ToArray();
    }

    /// <summary>把这些 drawable 的绘制顺序临时加 delta（ds 为空 = 取消）。集合没变就不重排。</summary>
    public void SetOrderBoost(int[] ds, int delta)
    {
        if (_renderOrder == null) { return; }
        if (_boost == null) { _boost = new int[_drawableCount]; }
        int n = ds != null ? ds.Length : 0;
        bool same = (_boostedNow != null && _boostedNow.Length == n);
        if (same)
        {
            for (int i = 0; i < n; i++) { if (_boostedNow[i] != ds[i]) { same = false; break; } }
        }
        if (same) { return; }
        Array.Clear(_boost, 0, _boost.Length);
        if (n > 0 && delta != 0)
        {
            for (int i = 0; i < n; i++)
            {
                int d = ds[i];
                if (d >= 0 && d < _boost.Length) { _boost[d] = delta; }
            }
            _boostedNow = (int[])ds.Clone();
        }
        else { _boostedNow = new int[0]; }
        SortDrawOrder();
    }

    void SortDrawOrder()
    {
        _order.Sort(delegate(int a, int b)
        {
            int oa = _renderOrder[a] + (_boost != null ? _boost[a] : 0);
            int ob = _renderOrder[b] + (_boost != null ? _boost[b] : 0);
            if (oa != ob) { return oa.CompareTo(ob); }
            // 同序号按 drawable 顺序（= moc 导出顺序）稳定排序：List.Sort 不稳定，
            // 并列时相对顺序随实现而变，实测会造成"手/裙子里外颠倒"。
            return a.CompareTo(b);
        });
    }

    /// <summary>读 cdi3.json 的部件名，建立 drawable → 部件名 的映射。</summary>
    void LoadPartNames(string modelDir)
    {
        try
        {
            string[] cdiz = Directory.GetFiles(modelDir, "*.cdi3.json");
            if (cdiz.Length == 0) { return; }
            string json = File.ReadAllText(cdiz[0], Encoding.UTF8);
            string body = JsonArrayBody(json, "Parts");
            var idToName = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (string o in JsonObjects(body))
            {
                string id = ObjString(o, "Id");
                string nm = ObjString(o, "Name");
                if (!string.IsNullOrEmpty(id) && !string.IsNullOrEmpty(nm)) { idToName[id] = nm; }
            }
            if (idToName.Count == 0) { return; }
            int pc = csmGetPartCount(_model);
            IntPtr pids = csmGetPartIds(_model);
            IntPtr parents = csmGetDrawableParentPartIndices(_model);
            _partOfDrawable = new string[_drawableCount];
            for (int d = 0; d < _drawableCount; d++)
            {
                int pi = Marshal.ReadInt32(parents, d * 4);
                if (pi < 0 || pi >= pc) { continue; }
                string id = Marshal.PtrToStringAnsi(Marshal.ReadIntPtr(pids, pi * IntPtr.Size));
                string nm;
                if (id != null && idToName.TryGetValue(id, out nm)) { _partOfDrawable[d] = nm; }
            }
        }
        catch { }
    }

    /// <summary>按当前画布尺寸准备条带（每个条带一份蒙版缓冲 + 一份蒙版源坐标缓冲）。</summary>
    void EnsureBands()
    {
        int want = BandCount > 0
            ? BandCount
            : Math.Min(Math.Min(Environment.ProcessorCount, 16), Math.Max(1, Height / 40));
        if (want > Height) { want = Height; }
        if (want < 1) { want = 1; }
        if (_bands != null && _bandCount == want) { return; }
        _bandCount = want;
        _bands = new Band[want];
        for (int k = 0; k < want; k++)
        {
            int y0 = (int)((long)Height * k / want);
            int y1 = (int)((long)Height * (k + 1) / want);
            _bands[k] = MakeBand(y0, y1, null);
        }
    }

    /// <summary>建一个条带（画布行 [y0,y1)）；maskBuf 传 null 就新分配。</summary>
    Band MakeBand(int y0, int y1, byte[] maskBuf)
    {
        int m0 = y0 >> 1;
        int m1 = ((y1 - 1) >> 1) + 1;
        if (m0 < 0) { m0 = 0; }
        if (m1 > _maskH) { m1 = _maskH; }
        int maxVn = 1;
        for (int i = 0; i < _drawableCount; i++) { Shape s2 = _shapes[i]; if (s2 != null && s2.Vn > maxVn) { maxVn = s2.Vn; } }
        return new Band
        {
            Y0 = y0, Y1 = y1, M0 = m0, M1 = m1,
            Mask = maskBuf != null ? maskBuf : new byte[_maskW * _maskH],
            Cx = new float[_drawableCount][],
            Cy = new float[_drawableCount][],
            Raw = new float[maxVn * 2]
        };
    }

    /// <summary>
    /// 蒙版源的屏幕坐标（0.5 倍），写进**本条带自己**的数组。
    /// 不能复用 Shape.Mx/My：条带是并发的，会同时写同一份数组。
    /// </summary>
    void BuildMaskScreen(Band band, Shape msh, int mid)
    {
        int n = msh.Vn;
        if (band.Raw.Length < n * 2) { band.Raw = new float[n * 2]; }
        IntPtr pPos = Marshal.ReadIntPtr(_vposFrame, mid * IntPtr.Size);
        Marshal.Copy(pPos, band.Raw, 0, n * 2);
        float[] px = band.Cx[mid];
        if (px == null || px.Length != n) { px = band.Cx[mid] = new float[n]; band.Cy[mid] = new float[n]; }
        float[] py = band.Cy[mid];
        float s = _scale * 0.5f;
        float ox = _originX * s, oy = _originY * s, kx = _ppu * s, ky = _ppu * s;
        for (int k = 0; k < n; k++)
        {
            px[k] = ox + band.Raw[k * 2] * kx;
            py[k] = oy - band.Raw[k * 2 + 1] * ky;
        }
    }

    /// <summary>
    /// 画一个水平条带：按顺序过一遍 _drawBuf，只落在本条带的行。
    /// 顺序、像素中心规则、混合公式都和串行版逐字相同 —— 只是 y 区间被裁到条带内。
    /// </summary>
    void RasterBand(Band band)
    {
        for (int i = 0; i < _drawCount; i++)
        {
            DrawRec rec = _drawBuf[i];
            if (rec.MaxY < band.Y0 || rec.MinY >= band.Y1) { continue; }
            Shape sh = _shapes[rec.D];
            if (sh == null) { continue; }

            byte[] mask = null;
            if (rec.HasMask)
            {
                int rows = band.M1 - band.M0;
                if (rows > 0) { Array.Clear(band.Mask, band.M0 * _maskW, rows * _maskW); }
                for (int mi = 0; mi < sh.MaskIds.Length; mi++)
                {
                    int mid = sh.MaskIds[mi];
                    if (mid < 0 || mid >= _drawableCount) { continue; }
                    Shape msh = _shapes[mid];
                    if (msh == null || msh.Tex < 0 || msh.Tex >= _textures.Length) { continue; }
                    // 蒙版源坐标**必须在这里现算**，不能挪到预处理阶段只算一次 —— 实测那样做
                    // 画面会变（脸部和轮廓），说明蒙版源坐标在预处理之后会被别的东西改写。
                    // 用条带自己的数组，避免多线程同写 Shape.Mx/My。
                    BuildMaskScreen(band, msh, mid);
                    DrawMesh(msh, band.Cx[mid], band.Cy[mid], _texUse[msh.Tex], 1f, band.Mask, true, band);
                    band.MaskDraws++;
                }
                mask = band.Mask;
            }

            _traceCurrent = rec.D;
            DrawMesh(sh, sh.Px, sh.Py, _texUse[sh.Tex], rec.Op, mask, false, band, rec.MulB, rec.MulG, rec.MulR);

            if (TraceColor != null && DebugTraceX1 >= 0 && DebugTraceX1 < Width && DebugTraceY1 >= 0 && DebugTraceY1 < Height)
            {
                int o = (DebugTraceY1 * Width + DebugTraceX1) * 4;
                TraceColor[rec.D] = (Frame[o + 3] << 24) | (Frame[o] << 16) | (Frame[o + 1] << 8) | Frame[o + 2];
            }
        }
    }

    /// <summary>
    /// 把 Core 里的顶点换成屏幕坐标。一次 Marshal.Copy 拷完再算，比逐点 PtrToStructure 快几倍；
    /// 结果写进调用方给的复用数组（px/py 长度 >= Vn）。
    /// </summary>
    void BuildScreen(Shape sh, int d, IntPtr vpos, float scaleMul, float[] px, float[] py)
    {
        BuildScreen2(sh, d, vpos, scaleMul, scaleMul, px, py);
    }

    /// <summary>同上，但 x/y 用不同缩放（蒙版纹理是 256×256，画布不是方的，得分别拉）。</summary>
    void BuildScreen2(Shape sh, int d, IntPtr vpos, float sx, float sy, float[] px, float[] py)
    {
        IntPtr pPos = Marshal.ReadIntPtr(vpos, d * IntPtr.Size);
        int n = sh.Vn;
        Marshal.Copy(pPos, sh.Raw, 0, n * 2);
        float ox = _originX * sx, oy = _originY * sy;
        float kx = _ppu * sx, ky = _ppu * sy;
        float[] raw = sh.Raw;
        for (int k = 0; k < n; k++)
        {
            px[k] = ox + raw[k * 2] * kx;
            py[k] = oy - raw[k * 2 + 1] * ky;
        }
    }

    /// <summary>
    /// 蒙版签名：蒙版源里只要有一层"顶点变了/可见性变了"，签名就变（返回 0 = 这一帧算不出稳定签名，不缓存）。
    /// 用 core 的 dynamic flags：bit1 = 可见性变了，bit3 = 顶点变了。
    /// </summary>
    int MaskSignature(Shape sh)
    {
        int sig = 17;
        for (int mi = 0; mi < sh.MaskIds.Length; mi++)
        {
            int mid = sh.MaskIds[mi];
            if (mid < 0 || mid >= _drawableCount) { continue; }
            if (_visFlags[mid] != 0) { return 0; }   // 有任何 flag（含"变了"位）→ 不缓存，强制重画
            sig = sig * 31 + mid;
        }
        return sig;
    }

    void StoreMaskCache(int d, int sig)
    {
        if (_maskCacheBytes + _maskBuf.Length > MASK_CACHE_LIMIT) { return; }
        if (!_maskCache.ContainsKey(d))
        {
            _maskCache[d] = new byte[_maskBuf.Length];
            _maskCacheBytes += _maskBuf.Length;
        }
        Buffer.BlockCopy(_maskBuf, 0, _maskCache[d], 0, _maskBuf.Length);
        _maskCacheSig[d] = sig;
    }

    /// <summary>画一个 mesh。maskOnly 时只把 alpha 写进 _maskBuf（生成蒙版）。</summary>
    void DrawMesh(Shape sh, float[] px, float[] py, Texture tex, float opacity,
        byte[] mask, bool maskOnly, Band band, int mulB = 256, int mulG = 256, int mulR = 256)
    {
        int n = sh.Idx.Length;
        for (int i = 0; i + 2 < n; i += 3)
        {
            int a = sh.Idx[i], b = sh.Idx[i + 1], c = sh.Idx[i + 2];
            if (a < 0 || b < 0 || c < 0 || a >= sh.Vn || b >= sh.Vn || c >= sh.Vn) { continue; }
            if (maskOnly)
            {
                MaskTri(px[a], py[a], sh.U[a], sh.V[a],
                        px[b], py[b], sh.U[b], sh.V[b],
                        px[c], py[c], sh.U[c], sh.V[c], tex, opacity, band);
            }
            else
            {
                RasterTri(px[a], py[a], sh.U[a], sh.V[a],
                          px[b], py[b], sh.U[b], sh.V[b],
                          px[c], py[c], sh.U[c], sh.V[c], tex, opacity, mask, band, mulB, mulG, mulR);
            }
        }
    }

    static void SwapF(ref float a, ref float b)
    {
        float t = a;
        a = b;
        b = t;
    }

    /// <summary>
    /// 画一个三角形：**扫描线 + 沿行增量插值**（2026-10-29 第二刀之后的重写）。
    ///
    /// 旧版是"包围盒里逐像素解重心坐标、不满足就 continue" —— 细长三角和斜边附近
    /// 有大量空转，实测 460px 一帧要 18ms。现在每行只算一次左右边和 u/v 步长，
    /// 行内是一次加法，空像素根本不进循环。像素中心规则（x+0.5）没变，
    /// 所以和旧版只差边沿上一两个像素。
    /// </summary>
    void RasterTri(float x0, float y0, float u0, float v0,
                   float x1, float y1, float u1, float v1,
                   float x2, float y2, float u2, float v2,
                   Texture tex, float opacity, byte[] mask, Band band,
                   int mulB = 256, int mulG = 256, int mulR = 256)
    {
        // 三点按 y 排序：保证 y0 <= y1 <= y2
        if (y1 < y0) { SwapF(ref x0, ref x1); SwapF(ref y0, ref y1); SwapF(ref u0, ref u1); SwapF(ref v0, ref v1); }
        if (y2 < y1) { SwapF(ref x1, ref x2); SwapF(ref y1, ref y2); SwapF(ref u1, ref u2); SwapF(ref v1, ref v2); }
        if (y1 < y0) { SwapF(ref x0, ref x1); SwapF(ref y0, ref y1); SwapF(ref u0, ref u1); SwapF(ref v0, ref v1); }

        int yStart = (int)Math.Ceiling(y0 - 0.5f);
        int yEnd = (int)Math.Ceiling(y2 - 0.5f) - 1;
        if (yStart < band.Y0) { yStart = band.Y0; }
        if (yEnd > band.Y1 - 1) { yEnd = band.Y1 - 1; }
        if (yEnd < yStart) { return; }

        float dyAC = y2 - y0;
        if (dyAC < 1e-6f) { return; }
        float dxAC = x2 - x0, duAC = u2 - u0, dvAC = v2 - v0;
        float dyAB = y1 - y0, dxAB = x1 - x0, duAB = u1 - u0, dvAB = v1 - v0;
        float dyBC = y2 - y1, dxBC = x2 - x1, duBC = u2 - u1, dvBC = v2 - v1;
        float invAC = 1f / dyAC;
        float invAB = dyAB > 1e-6f ? 1f / dyAB : 0f;
        float invBC = dyBC > 1e-6f ? 1f / dyBC : 0f;

        for (int y = yStart; y <= yEnd; y++)
        {
            float yc = y + 0.5f;
            float tAC = (yc - y0) * invAC;
            float xa = x0 + dxAC * tAC, ua = u0 + duAC * tAC, va = v0 + dvAC * tAC;
            float xb, ub, vb;
            if (yc < y1)
            {
                float t = (yc - y0) * invAB;
                xb = x0 + dxAB * t; ub = u0 + duAB * t; vb = v0 + dvAB * t;
            }
            else
            {
                float t = (yc - y1) * invBC;
                xb = x1 + dxBC * t; ub = u1 + duBC * t; vb = v1 + dvBC * t;
            }
            float xL = xa, uL = ua, vL = va, xR = xb, uR = ub, vR = vb;
            if (xb < xa)
            {
                xL = xb; uL = ub; vL = vb;
                xR = xa; uR = ua; vR = va;
            }
            int xStart = (int)Math.Ceiling(xL - 0.5f);
            int xEnd = (int)Math.Ceiling(xR - 0.5f) - 1;
            if (xStart < 0) { xStart = 0; }
            if (xEnd > Width - 1) { xEnd = Width - 1; }
            if (xEnd < xStart) { continue; }

            float span = xR - xL;
            float duStep = 0f, dvStep = 0f;
            if (span > 1e-6f)
            {
                duStep = (uR - uL) / span;
                dvStep = (vR - vL) / span;
            }
            float off = xStart + 0.5f - xL;
            float u = uL + duStep * off;
            float v = vL + dvStep * off;
            int row = y * Width;
            bool fast = tex.Fast;
            // 这条 span 的缩小倍数 → mip 层号（官方 GPU 上就是自动算的 LOD）。
            float texelsPerPx = Math.Max(Math.Abs(duStep) * tex.W, Math.Abs(dvStep) * tex.H);
            float lod = texelsPerPx > 1f ? (float)Math.Log(texelsPerPx, 2.0) : 0f;
            // 追踪检查提到循环外：每像素一个分支 + 三次比较在内层太贵（32.9 → 实测见 §10.23）
            bool tracing = TraceHits != null && _traceCurrent >= 0
                && y >= DebugTraceY1 && y <= DebugTraceY2;
            int traceX1 = DebugTraceX1, traceX2 = DebugTraceX2, traceId = _traceCurrent;
            // opacity 折成 0..256 的整数，内层只做整数乘法 + 移位
            int opK = (int)(opacity * 256f);
            if (opK <= 0) { return; }
            if (opK > 256) { opK = 256; }
            int maskRow = (y >> 1) * _maskW;

            for (int x = xStart; x <= xEnd; x++)
            {
                int packed = fast ? SampleNearPacked(tex, u, v)
                           : (tex.UseMips ? SampleLodPacked(tex, u, v, lod) : SamplePacked(tex, u, v));
                u += duStep; v += dvStep;
                int sa = (packed >> 24) & 0xFF;   // 必须 &0xFF：packed 是 int，a=255 时 >>24 会变 -1
                if (sa == 0) { continue; }

                // omK = opacity × mask（0..256）；ak = 有效 alpha = omK × sa
                // 纹理是预乘的，所以颜色通道乘 omK 就够，**不能再乘 sa**（乘了就是 sa²，会偏淡）。
                int omK = opK;
                if (mask != null)
                {
                    // 最近邻取样：试过双线性，画质没区别（蒙版本来就是软的），但每帧贵一倍
                    int mv = mask[maskRow + (x >> 1)];
                    if (mv == 0) { continue; }
                    omK = (opK * T256[mv]) >> 8;
                    if (omK == 0) { continue; }
                }
                int ak = (omK * T256[sa]) >> 8;
                if (ak == 0) { continue; }
                if (ak > 255) { ak = 255; }   // 满值时 256 会溢出成 0（byte 截断），必须夹住
                int inv = 256 - ak;

                int o = (row + x) * 4;
                band.Pixels++;
                // ── 必须夹到 255（2026-10-31 修青点）─────────────────────────
                // 预乘合成的理论最大值是 255，但整数往返会把它推过一点点：
                //   dst=255, src_premul=236(=sa), omK=254, ak=234
                //   R = (255*22 + 236*254) >> 8 = 65554 >> 8 = **256**
                // `(byte)256` 回绕成 **0** —— 白皮肤上就出现"红通道被清零"的青点；
                // alpha 通道同样会算出 256 → 变成透明洞。所以四个通道都要夹。
                int nB = (Frame[o + 0] * inv + (((packed & 0xFF) * mulB) >> 8) * omK) >> 8;
                int nG = (Frame[o + 1] * inv + ((((packed >> 8) & 0xFF) * mulG) >> 8) * omK) >> 8;
                int nR = (Frame[o + 2] * inv + ((((packed >> 16) & 0xFF) * mulR) >> 8) * omK) >> 8;
                int nA = (Frame[o + 3] * inv + (ak << 8)) >> 8;
                if (tracing && x >= traceX1 && x <= traceX2) { TraceHits[traceId]++; }
                Frame[o + 0] = (byte)(nB > 255 ? 255 : nB);
                Frame[o + 1] = (byte)(nG > 255 ? 255 : nG);
                Frame[o + 2] = (byte)(nR > 255 ? 255 : nR);
                Frame[o + 3] = (byte)(nA > 255 ? 255 : nA);
            }
        }
    }

    /// <summary>
    /// 双线性采样蒙版（返回 0..1）。官方是把 256² 的蒙版纹理交给 GPU 双线性采样，
    /// 这里照做 —— **细缝会被插值糊掉**，这正是我们要的效果。
    /// </summary>
    float MaskSample(byte[] buf, float fx, float fy)
    {
        float u = fx - 0.5f, v = fy - 0.5f;
        int x0 = (int)u, y0 = (int)v;
        float ax = u - x0, ay = v - y0;
        if (ax < 0f) { x0 -= 1; ax += 1f; }
        if (ay < 0f) { y0 -= 1; ay += 1f; }
        int x1 = x0 + 1, y1 = y0 + 1;
        if (x0 < 0) { x0 = 0; } else if (x0 > _maskW - 1) { x0 = _maskW - 1; }
        if (x1 < 0) { x1 = 0; } else if (x1 > _maskW - 1) { x1 = _maskW - 1; }
        if (y0 < 0) { y0 = 0; } else if (y0 > _maskH - 1) { y0 = _maskH - 1; }
        if (y1 < 0) { y1 = 0; } else if (y1 > _maskH - 1) { y1 = _maskH - 1; }
        int r0 = y0 * _maskW, r1 = y1 * _maskW;
        float top = buf[r0 + x0] + (buf[r0 + x1] - buf[r0 + x0]) * ax;
        float bot = buf[r1 + x0] + (buf[r1 + x1] - buf[r1 + x0]) * ax;
        return (top + (bot - top) * ay) * (1f / 255f);
    }

    /// <summary>
    /// 蒙版专用：画进 256² 的 _maskBuf（坐标是蒙版空间），**相乘累加**。
    ///
    /// 2026-10-31 改成相乘（交集），和官方 `CubismRenderer` 一致：它把蒙版缓冲清成 1 之后
    /// 用 `Cd*Cs` 累乘。之前用"取最大/并集"是因为当时**蒙版源被当不可见图层丢掉了**，
    /// 缺了几个源才需要并集去凑；源补回来以后，并集反而让该裁的地方没裁
    /// （脸皮上那 16 个蒙版没盖到鼻梁 → 并集仍为空 → 洞；改成相乘 + 256² 双线性后洞被糊住）。
    /// </summary>
    void MaskTri(float x0, float y0, float u0, float v0,
                 float x1, float y1, float u1, float v1,
                 float x2, float y2, float u2, float v2,
                 Texture tex, float opacity, Band band)
    {
        if (y1 < y0) { SwapF(ref x0, ref x1); SwapF(ref y0, ref y1); SwapF(ref u0, ref u1); SwapF(ref v0, ref v1); }
        if (y2 < y1) { SwapF(ref x1, ref x2); SwapF(ref y1, ref y2); SwapF(ref u1, ref u2); SwapF(ref v1, ref v2); }
        if (y1 < y0) { SwapF(ref x0, ref x1); SwapF(ref y0, ref y1); SwapF(ref u0, ref u1); SwapF(ref v0, ref v1); }

        int yStart = (int)Math.Ceiling(y0 - 0.5f);
        int yEnd = (int)Math.Ceiling(y2 - 0.5f) - 1;
        if (yStart < band.M0) { yStart = band.M0; }
        if (yEnd > band.M1 - 1) { yEnd = band.M1 - 1; }
        if (yEnd < yStart) { return; }

        float dyAC = y2 - y0;
        if (dyAC < 1e-6f) { return; }
        float dxAC = x2 - x0, duAC = u2 - u0, dvAC = v2 - v0;
        float dyAB = y1 - y0, dxAB = x1 - x0, duAB = u1 - u0, dvAB = v1 - v0;
        float dyBC = y2 - y1, dxBC = x2 - x1, duBC = u2 - u1, dvBC = v2 - v1;
        float invAC = 1f / dyAC;
        float invAB = dyAB > 1e-6f ? 1f / dyAB : 0f;
        float invBC = dyBC > 1e-6f ? 1f / dyBC : 0f;

        for (int y = yStart; y <= yEnd; y++)
        {
            float yc = y + 0.5f;
            float tAC = (yc - y0) * invAC;
            float xa = x0 + dxAC * tAC, ua = u0 + duAC * tAC, va = v0 + dvAC * tAC;
            float xb, ub, vb;
            if (yc < y1)
            {
                float t = (yc - y0) * invAB;
                xb = x0 + dxAB * t; ub = u0 + duAB * t; vb = v0 + dvAB * t;
            }
            else
            {
                float t = (yc - y1) * invBC;
                xb = x1 + dxBC * t; ub = u1 + duBC * t; vb = v1 + dvBC * t;
            }
            float xL = xa, uL = ua, vL = va, xR = xb, uR = ub, vR = vb;
            if (xb < xa)
            {
                xL = xb; uL = ub; vL = vb;
                xR = xa; uR = ua; vR = va;
            }
            int xStart = (int)Math.Ceiling(xL - 0.5f);
            int xEnd = (int)Math.Ceiling(xR - 0.5f) - 1;
            if (xStart < 0) { xStart = 0; }
            if (xEnd > _maskW - 1) { xEnd = _maskW - 1; }
            if (xEnd < xStart) { continue; }

            float span = xR - xL;
            float duStep = 0f, dvStep = 0f;
            if (span > 1e-6f)
            {
                duStep = (uR - uL) / span;
                dvStep = (vR - vL) / span;
            }
            float off = xStart + 0.5f - xL;
            float u = uL + duStep * off;
            float v = vL + dvStep * off;
            int row = y * _maskW;
            bool fast = tex.Fast;

            for (int x = xStart; x <= xEnd; x++)
            {
                byte sb, sg, sr, sa;
                if (fast) { SampleNear(tex, u, v, out sb, out sg, out sr, out sa); }
                else { Sample(tex, u, v, out sb, out sg, out sr, out sa); }
                u += duStep; v += dvStep;
                if (sa == 0) { continue; }
                band.Pixels++;
                byte val = (byte)(sa * opacity);
                int p = row + x;
                if (val > band.Mask[p]) { band.Mask[p] = val; }   // 并集（见 MaskTri 的注释）
            }
        }
    }

    // —— model3.json 的最小解析（不引 JSON 库：这个 exe 只依赖 System.Drawing/WinForms）——

    static string CombineRel(string dir, string rel)
    {
        return Path.GetFullPath(Path.Combine(dir, rel.Replace('/', Path.DirectorySeparatorChar)));
    }

    static string ReadJsonString(string json, string key)
    {
        int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return null; }
        int colon = json.IndexOf(':', i);
        if (colon < 0) { return null; }
        int q1 = json.IndexOf('"', colon + 1);
        if (q1 < 0) { return null; }
        int q2 = json.IndexOf('"', q1 + 1);
        if (q2 < 0) { return null; }
        return json.Substring(q1 + 1, q2 - q1 - 1);
    }

    public static string[] ReadJsonStringArray(string json, string key)
    {
        int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return new string[0]; }
        int lb = json.IndexOf('[', i);
        int rb = lb < 0 ? -1 : json.IndexOf(']', lb);
        if (lb < 0 || rb < 0) { return new string[0]; }
        string inner = json.Substring(lb + 1, rb - lb - 1);
        var list = new List<string>();
        int p = 0;
        while (true)
        {
            int q1 = inner.IndexOf('"', p);
            if (q1 < 0) { break; }
            int q2 = inner.IndexOf('"', q1 + 1);
            if (q2 < 0) { break; }
            list.Add(inner.Substring(q1 + 1, q2 - q1 - 1));
            p = q2 + 1;
        }
        return list.ToArray();
    }

    // —— 表情文件解析（exp3 = {"Parameters":[{"Id":..,"Value":..,"Blend":..}]}）——

    /// <summary>把 model3.json 里登记的表情都读进来（名字 → 参数表）；坏一个就跳过一个。</summary>
    void LoadExpressions(string modelDir, string manifestJson, Action<string> L)
    {
        _expressions = new Dictionary<string, Expression>(StringComparer.Ordinal);
        string body = JsonArrayBody(manifestJson, "Expressions");
        if (string.IsNullOrEmpty(body)) { return; }
        int ok = 0, bad = 0, empty = 0;
        foreach (string item in JsonObjects(body))
        {
            string name = ObjString(item, "Name");
            string file = ObjString(item, "File");
            if (string.IsNullOrEmpty(name) || string.IsNullOrEmpty(file)) { bad++; continue; }
            string path = CombineRel(modelDir, file);
            if (!File.Exists(path)) { bad++; continue; }
            Expression e = ParseExp3(path, name);
            if (e == null) { bad++; continue; }
            if (e.Mods.Length == 0) { empty++; }   // VTube 导出的"关掉某物"型：全是 Add 0，戴了也看不出
            _expressions[name] = e;
            // 文件名（去掉 .exp3.json）也当别名：日志/命令里写哪个都认
            string stem = Path.GetFileName(file);
            int dot = stem.IndexOf('.');
            if (dot > 0) { _expressions[stem.Substring(0, dot)] = e; }
            ok++;
        }
        L("live2d expressions " + ok + " 个"
            + (empty > 0 ? "（其中 " + empty + " 个没有任何有效参数）" : "")
            + (bad > 0 ? "（坏/缺 " + bad + "）" : ""));
        if (ok == 0 && bad > 0) { L("live2d 表情一个都没读进来：Expressions 段没解析出来？"); }
    }

    Expression ParseExp3(string path, string name)
    {
        string json;
        try { json = File.ReadAllText(path, Encoding.UTF8); }
        catch { return null; }
        string body = JsonArrayBody(json, "Parameters");
        if (string.IsNullOrEmpty(body)) { return null; }
        var mods = new List<ExprMod>();
        foreach (string item in JsonObjects(body))
        {
            string id = ObjString(item, "Id");
            if (string.IsNullOrEmpty(id)) { continue; }
            int idx;
            if (!_paramIndex.TryGetValue(id, out idx)) { continue; }   // 模型里没这个参数：跳过
            float value = ObjFloat(item, "Value");
            string blend = ObjString(item, "Blend");
            ExprMod m = new ExprMod();
            m.Index = idx;
            m.Blend = string.Equals(blend, "Multiply", StringComparison.OrdinalIgnoreCase) ? BLEND_MULTIPLY
                    : string.Equals(blend, "Overwrite", StringComparison.OrdinalIgnoreCase) ? BLEND_OVERWRITE
                    : BLEND_ADD;
            // "等于没改"的条目直接扔掉：脸红 里那条 ParamEyeLOpen Add 0.0 留着只会让眨眼白停
            bool trivial = (m.Blend == BLEND_MULTIPLY && Math.Abs(value - 1f) < 1e-3f)
                        || (m.Blend == BLEND_ADD && Math.Abs(value) < 1e-3f);
            if (trivial) { continue; }
            m.Value = value;
            mods.Add(m);
        }
        // 全是 Add 0 的表情（VTube 的"关掉某个 item"）也登记：名字要认得，戴上去就是没变化
        Expression e = new Expression();
        e.Name = name;
        e.Mods = mods.ToArray();
        return e;
    }

    /// <summary>取 key 后面那个数组的括号之间内容（跳过字符串里的括号）。</summary>
    public static string JsonArrayBody(string json, string key)
    {
        if (string.IsNullOrEmpty(json)) { return null; }
        int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return null; }
        int lb = json.IndexOf('[', i);
        if (lb < 0) { return null; }
        int rb = MatchBracket(json, lb);
        if (rb < 0) { return null; }
        return json.Substring(lb + 1, rb - lb - 1);
    }

    /// <summary>括号配对；字符串里的括号不算（文件名是中文，但路径里可能有别的符号）。</summary>
    public static int MatchBracket(string s, int open)
    {
        char o = s[open];
        char c = o == '[' ? ']' : '}';
        int depth = 0;
        bool inStr = false;
        for (int i = open; i < s.Length; i++)
        {
            char ch = s[i];
            if (inStr)
            {
                if (ch == '\\') { i++; }
                else if (ch == '"') { inStr = false; }
                continue;
            }
            if (ch == '"') { inStr = true; continue; }
            if (ch == o) { depth++; }
            else if (ch == c)
            {
                depth--;
                if (depth == 0) { return i; }
            }
        }
        return -1;
    }

    /// <summary>把数组内容切成一串 {...} 对象（每个对象只留括号里面的部分）。</summary>
    public static List<string> JsonObjects(string body)
    {
        var list = new List<string>();
        if (string.IsNullOrEmpty(body)) { return list; }
        int i = 0;
        while (true)
        {
            int lb = body.IndexOf('{', i);
            if (lb < 0) { break; }
            int rb = MatchBracket(body, lb);
            if (rb < 0) { break; }
            list.Add(body.Substring(lb + 1, rb - lb - 1));
            i = rb + 1;
        }
        return list;
    }

    public static string ObjString(string obj, string key)
    {
        return ReadJsonString(obj, key);
    }

    /// <summary>取 key 后面那个**对象**的括号之间内容（`"poses": { ... }`）；没有就 null。</summary>
    public static string JsonObjectBody(string json, string key)
    {
        if (string.IsNullOrEmpty(json)) { return null; }
        int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return null; }
        int lb = json.IndexOf('{', i);
        if (lb < 0) { return null; }
        int rb = MatchBracket(json, lb);
        if (rb < 0) { return null; }
        return json.Substring(lb + 1, rb - lb - 1);
    }

    /// <summary>数字字段：有就 true。用来区分"没写这个字段"和"写了 0"。</summary>
    public static bool ObjFloatOr(string obj, string key, out float value)
    {
        value = 0f;
        int i = obj.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return false; }
        int colon = obj.IndexOf(':', i);
        if (colon < 0) { return false; }
        int j = colon + 1;
        while (j < obj.Length && (char.IsWhiteSpace(obj[j]) || obj[j] == '"')) { j++; }
        int k = j;
        while (k < obj.Length && (char.IsDigit(obj[k]) || obj[k] == '-' || obj[k] == '+'
            || obj[k] == '.' || obj[k] == 'e' || obj[k] == 'E')) { k++; }
        return k > j && float.TryParse(obj.Substring(j, k - j), NumberStyles.Float,
            CultureInfo.InvariantCulture, out value);
    }

    public static float ObjFloat(string obj, string key)
    {
        int i = obj.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) { return 0f; }
        int colon = obj.IndexOf(':', i);
        if (colon < 0) { return 0f; }
        int j = colon + 1;
        while (j < obj.Length && (char.IsWhiteSpace(obj[j]) || obj[j] == '"')) { j++; }
        int k = j;
        while (k < obj.Length && (char.IsDigit(obj[k]) || obj[k] == '-' || obj[k] == '+'
            || obj[k] == '.' || obj[k] == 'e' || obj[k] == 'E')) { k++; }
        float v;
        if (float.TryParse(obj.Substring(j, k - j), NumberStyles.Float, CultureInfo.InvariantCulture, out v))
        {
            return v;
        }
        return 0f;
    }

    static int ClampInt(int v, int lo, int hi)
    {
        if (v < lo) { return lo; }
        if (v > hi) { return hi; }
        return v;
    }

    /// <summary>最近邻：mip 已经和输出 1:1 左右时用它（比双线性快一倍，肉眼没差别）。</summary>
    static void SampleNear(Texture t, float u, float v, out byte b, out byte g, out byte r, out byte a)
    {
        int x = (int)(u * t.W);
        int y = (int)(v * t.H);
        if (x < 0) { x = 0; } else if (x >= t.W) { x = t.W - 1; }
        if (y < 0) { y = 0; } else if (y >= t.H) { y = t.H - 1; }
        int o = (y * t.W + x) * 4;
        b = t.Px[o];
        g = t.Px[o + 1];
        r = t.Px[o + 2];
        a = t.Px[o + 3];
    }

    /// <summary>
    /// 双线性采样（贴图原尺寸时就是旧版观感）。
    ///
    /// 2026-10-29 第二版：把 `Math.Floor`×2、`IsNaN/IsInfinity`×4、`ClampInt`×4 和 4 次方法调用
    /// 全去掉，改成截断取整 + 就地夹紧 + 内联插值。数学等价（u,v 本来就在 0..1），
    /// 但省掉的这些都是每次采样都要付的固定开销 —— 460px 一帧 25 万次采样，一笔就是几毫秒。
    /// </summary>
    /// <summary>
    /// 按 LOD 选一层 mip，再普通双线性（**不**在两层之间插值）。
    /// 2026-10-31 实测：真正贵的是**缓存缺失**而不是算术 —— 2048² 贴图每个像素取 4 个点，
    /// 32.7 ns/px（≈100 周期）基本都在等内存；缩到 512²（1MB）就能进 L2。
    /// 所以缩小场景下"选层 + 4 次采样"比"原图 4 次采样"更快，也比"两层各 4 次"快一倍。
    /// </summary>
    static void SampleLod(Texture t, float u, float v, float lod,
        out byte b, out byte g, out byte r, out byte a)
    {
        if (t.Mips == null || t.Levels <= 1)
        {
            Sample(t, u, v, out b, out g, out r, out a);
            return;
        }
        int lv = (int)(lod + 0.5f);          // 四舍五入选层
        if (lv < 0) { lv = 0; }
        if (lv > t.Levels - 1) { lv = t.Levels - 1; }
        Sample(t.Mips[lv], u, v, out b, out g, out r, out a);
    }

    /// <summary>0..255 → 0..256（255 映射成 256 = 1.0）。整数混合用它，否则满值只有 255/256，
    /// 十几层叠下来会整体偏暗（实测和浮点版差 56k 像素）。</summary>
    static readonly int[] T256 = BuildT256();
    static int[] BuildT256()
    {
        var t = new int[256];
        for (int i = 0; i < 255; i++) { t[i] = (i * 257) >> 8; }
        t[255] = 256;
        return t;
    }

    // ── 打包版采样器（2026-10-31 优化内层循环用）：返回 0xAARRGGBB 的 int，
    //    省掉 4 个 out 参数的栈写，配合整数混合（见 DrawMesh）。
    static int SamplePacked(Texture t, float u, float v)
    {
        float fx = u * t.W - 0.5f;
        float fy = v * t.H - 0.5f;
        int x0 = (int)fx;
        int y0 = (int)fy;
        int wMax = t.W - 1, hMax = t.H - 1;
        if (x0 < 0) { x0 = 0; } else if (x0 > wMax) { x0 = wMax; }
        if (y0 < 0) { y0 = 0; } else if (y0 > hMax) { y0 = hMax; }
        float ax = fx - x0, ay = fy - y0;
        if (ax < 0f) { ax = 0f; } else if (ax > 1f) { ax = 1f; }
        if (ay < 0f) { ay = 0f; } else if (ay > 1f) { ay = 1f; }
        int x1 = x0 < wMax ? x0 + 1 : wMax;
        int y1 = y0 < hMax ? y0 + 1 : hMax;
        byte[] px = t.Px;
        int r0 = y0 * t.W, r1 = y1 * t.W;
        int o00 = (r0 + x0) * 4, o10 = (r0 + x1) * 4;
        int o01 = (r1 + x0) * 4, o11 = (r1 + x1) * 4;
        float w00 = (1f - ax) * (1f - ay);
        float w10 = ax * (1f - ay);
        float w01 = (1f - ax) * ay;
        float w11 = ax * ay;
        int b = (int)(px[o00] * w00 + px[o10] * w10 + px[o01] * w01 + px[o11] * w11);
        int g = (int)(px[o00 + 1] * w00 + px[o10 + 1] * w10 + px[o01 + 1] * w01 + px[o11 + 1] * w11);
        int r = (int)(px[o00 + 2] * w00 + px[o10 + 2] * w10 + px[o01 + 2] * w01 + px[o11 + 2] * w11);
        int a = (int)(px[o00 + 3] * w00 + px[o10 + 3] * w10 + px[o01 + 3] * w01 + px[o11 + 3] * w11);
        return (a << 24) | (r << 16) | (g << 8) | b;
    }

    static int SampleNearPacked(Texture t, float u, float v)
    {
        int x = (int)(u * t.W);
        int y = (int)(v * t.H);
        if (x < 0) { x = 0; } else if (x > t.W - 1) { x = t.W - 1; }
        if (y < 0) { y = 0; } else if (y > t.H - 1) { y = t.H - 1; }
        int o = (y * t.W + x) * 4;
        byte[] px = t.Px;
        return (px[o + 3] << 24) | (px[o + 2] << 16) | (px[o + 1] << 8) | px[o];
    }

    static int SampleLodPacked(Texture t, float u, float v, float lod)
    {
        if (t.Mips == null || t.Levels <= 1) { return SamplePacked(t, u, v); }
        int lv = (int)(lod + 0.5f);
        if (lv < 0) { lv = 0; }
        if (lv > t.Levels - 1) { lv = t.Levels - 1; }
        return SamplePacked(t.Mips[lv], u, v);
    }

    static void Sample(Texture t, float u, float v, out byte b, out byte g, out byte r, out byte a)
    {
        float fx = u * t.W - 0.5f;
        float fy = v * t.H - 0.5f;
        int x0 = (int)fx;          // 截断向零（比 Math.Floor 快一个数量级）
        int y0 = (int)fy;
        int wMax = t.W - 1, hMax = t.H - 1;
        if (x0 < 0) { x0 = 0; } else if (x0 > wMax) { x0 = wMax; }
        if (y0 < 0) { y0 = 0; } else if (y0 > hMax) { y0 = hMax; }
        float ax = fx - x0;
        float ay = fy - y0;
        if (ax < 0f) { ax = 0f; } else if (ax > 1f) { ax = 1f; }
        if (ay < 0f) { ay = 0f; } else if (ay > 1f) { ay = 1f; }
        int x1 = x0 < wMax ? x0 + 1 : wMax;
        int y1 = y0 < hMax ? y0 + 1 : hMax;

        byte[] px = t.Px;
        int r0 = y0 * t.W, r1 = y1 * t.W;
        int o00 = (r0 + x0) * 4, o10 = (r0 + x1) * 4;
        int o01 = (r1 + x0) * 4, o11 = (r1 + x1) * 4;

        float w00 = (1f - ax) * (1f - ay);
        float w10 = ax * (1f - ay);
        float w01 = (1f - ax) * ay;
        float w11 = ax * ay;
        b = (byte)(px[o00] * w00 + px[o10] * w10 + px[o01] * w01 + px[o11] * w11);
        g = (byte)(px[o00 + 1] * w00 + px[o10 + 1] * w10 + px[o01 + 1] * w01 + px[o11 + 1] * w11);
        r = (byte)(px[o00 + 2] * w00 + px[o10 + 2] * w10 + px[o01 + 2] * w01 + px[o11 + 2] * w11);
        a = (byte)(px[o00 + 3] * w00 + px[o10 + 3] * w10 + px[o01 + 3] * w01 + px[o11 + 3] * w11);
    }

    public void Dispose()
    {
        Ready = false;
        // 核心没有 delete 接口暴露在本类里；进程退出时整体回收（桌宠本来就是常驻）
    }
}
