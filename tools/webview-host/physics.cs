// CubismPhysics 移植（照官方 CubismWebFramework 5-r.5 的 Framework/src/physics/cubismphysics.ts）。
//
// 为什么自己写：C 版 core 不含物理（physics3.json 是给 Framework 用的），
// 所以头发/尾巴/裙摆的晃动必须由我们按同一套算法算出来，否则模型是"冻住的"。
//
// 算法骨架（和官方一致，别乱改）：
//   每个 PhysicsSetting = 一条摆链（Vertices）
//   · 输入：参数值 → normalizeParameterValue → 归一化位移/角度（带 Weight 加权求和）
//   · 积分：updateParticles（重力 + 风 + 上一帧速度，按 Delay/Mobility/Acceleration/Radius 约束）
//   · 输出：链上第 VertexIndex 个点相对前一个点的位移/角度 → 缩放 → 写回参数（带 Weight 混合）
//   · 固定步长：按 Meta.Fps（一般 30）走，剩余时间在两次结果之间插值（interpolate）
using System;
using System.Collections.Generic;
using System.Text;

    /// <summary>二维向量（物理里到处用，用结构体省 GC）。</summary>
    struct V2f
    {
        public float X, Y;
        public V2f(float x, float y) { X = x; Y = y; }
        public float Length() { return (float)Math.Sqrt(X * X + Y * Y); }
        public void Normalize()
        {
            float len = Length();
            if (len <= 0f) { return; }
            X /= len; Y /= len;
        }
        public static V2f Add(V2f a, V2f b) { return new V2f(a.X + b.X, a.Y + b.Y); }
        public static V2f Sub(V2f a, V2f b) { return new V2f(a.X - b.X, a.Y - b.Y); }
        public static V2f Mul(V2f a, float s) { return new V2f(a.X * s, a.Y * s); }
        public static V2f Div(V2f a, float s) { return new V2f(a.X / s, a.Y / s); }
    }

    /// <summary>一条摆链的物理演算（一个 PhysicsSetting）。</summary>
    sealed class CubismPhysics
    {
        const float AirResistance = 5.0f;
        const float MaximumWeight = 100.0f;
        const float MovementThreshold = 0.001f;
        const float MaxDeltaTime = 5.0f;

        public const int TypeX = 0, TypeY = 1, TypeAngle = 2;

        sealed class PhysInput
        {
            public string Id;
            public int Type;
            public float Weight;
            public bool Reflect;
            public int Index = -1;
        }

        sealed class PhysOutput
        {
            public string Id;
            public int Type;
            public int VertexIndex;
            public float AngleScale;
            public float ScaleX, ScaleY;
            public float Weight;
            public bool Reflect;
            public int Index = -1;
            public float BelowMinimum, ExceededMaximum;
        }

        sealed class Particle
        {
            public V2f Position, LastPosition, Velocity, Force, LastGravity;
            public float Mobility, Delay, Acceleration, Radius;
        }

        sealed class Norm { public float Minimum, Maximum, Default; }

        sealed class Setting
        {
            public readonly List<PhysInput> Inputs = new List<PhysInput>();
            public readonly List<PhysOutput> Outputs = new List<PhysOutput>();
            public readonly List<Particle> Particles = new List<Particle>();
            public Norm NPos = new Norm(), NAng = new Norm();
            public float[] Current, Previous;
        }

        readonly List<Setting> _settings = new List<Setting>();
        float _fps = 30f;
        float _remainTime;
        V2f _gravity = new V2f(0f, -1f);
        V2f _wind = new V2f(0f, 0f);

        float[] _paramCache;
        float[] _paramInputCache;

        /// <summary>自检用：这一帧有没有输出过 NaN/Inf（被挡掉了）。</summary>
        public int LastNonFinite { get; private set; }
        /// <summary>自检用：设置条数 / 输入输出总数。</summary>
        public int SettingCount { get { return _settings.Count; } }
        public int InputCount { get; private set; }
        public int OutputCount { get; private set; }
        /// <summary>自检用：上一次输出的参数名（前若干个）。</summary>
        public string LastError { get; private set; }

        /// <summary>
        /// 某个"输出参数"背后的采集参数名；没有就返回 null。
        ///
        /// VTube Studio 导出的模型是这样接的：采集参数（不带 Param 前缀，如 AngleX / PositionX）
        /// → 摆链 → 显示参数（ParamAngleX …）。所以 ParamAngleX 是**物理输出**：
        /// 桌宠写它，PreUpdate 立刻用物理算出来的值覆盖，鼠标跟随就"没反应"。
        /// 正确做法是写源头 AngleX，让物理再算回来 —— 顺带把挂在 ParamAngleX 上的
        /// 次级链（尾巴、头发）也带动起来。
        ///
        /// 只有"整条链只有一个非 Param 输入"时才敢一对一改写；多输入或者链条互相引用就返回 null。
        /// </summary>
        public string SourceFor(string outputId)
        {
            if (string.IsNullOrEmpty(outputId)) { return null; }
            string found = null;
            for (int s = 0; s < _settings.Count; s++)
            {
                Setting st = _settings[s];
                bool isOut = false;
                for (int o = 0; o < st.Outputs.Count; o++)
                {
                    if (st.Outputs[o].Id == outputId) { isOut = true; break; }
                }
                if (!isOut) { continue; }
                if (st.Inputs.Count != 1) { return null; }
                string src = st.Inputs[0].Id;
                if (string.IsNullOrEmpty(src)) { return null; }
                if (src.StartsWith("Param", StringComparison.Ordinal)) { return null; }
                if (found != null && found != src) { return null; }
                found = src;
            }
            return found;
        }

        // ── 解析 ────────────────────────────────────────────────

        /// <summary>
        /// 从 physics3.json 建摆链。`indexOf` 把参数名映射成模型里的下标（找不到返回 -1）。
        /// 解析失败不抛异常（桌宠要能跑），错误写 LastError。
        /// </summary>
        public bool Load(string json, Func<string, int> indexOf)
        {
            _settings.Clear();
            InputCount = 0;
            OutputCount = 0;
            try
            {
                string meta = Live2DPet.JsonObjectBody(json, "Meta");
                float fps = 30f;
                if (meta != null)
                {
                    if (!Live2DPet.ObjFloatOr(meta, "Fps", out fps) || fps <= 0f) { fps = 30f; }
                    string forces = Live2DPet.JsonObjectBody(meta, "EffectiveForces");
                    if (forces != null)
                    {
                        string g = Live2DPet.JsonObjectBody(forces, "Gravity");
                        string w = Live2DPet.JsonObjectBody(forces, "Wind");
                        float gx, gy, wx, wy;
                        if (g != null && Live2DPet.ObjFloatOr(g, "X", out gx) & Live2DPet.ObjFloatOr(g, "Y", out gy))
                        {
                            _gravity = new V2f(gx, gy);
                        }
                        if (w != null && Live2DPet.ObjFloatOr(w, "X", out wx) & Live2DPet.ObjFloatOr(w, "Y", out wy))
                        {
                            _wind = new V2f(wx, wy);
                        }
                    }
                }
                _fps = fps;

                string body = Live2DPet.JsonArrayBody(json, "PhysicsSettings");
                if (string.IsNullOrEmpty(body)) { LastError = "没有 PhysicsSettings"; return false; }

                foreach (string item in Live2DPet.JsonObjects(body))
                {
                    var setting = new Setting();

                    string norm = Live2DPet.JsonObjectBody(item, "Normalization");
                    if (norm != null)
                    {
                        ReadNorm(Live2DPet.JsonObjectBody(norm, "Position"), setting.NPos);
                        ReadNorm(Live2DPet.JsonObjectBody(norm, "Angle"), setting.NAng);
                    }

                    string inArr = Live2DPet.JsonArrayBody(item, "Input");
                    if (inArr != null)
                    {
                        foreach (string one in Live2DPet.JsonObjects(inArr))
                        {
                            var pi = new PhysInput();
                            string src = Live2DPet.JsonObjectBody(one, "Source");
                            pi.Id = src == null ? null : Live2DPet.ObjString(src, "Id");
                            pi.Type = ReadType(Live2DPet.ObjString(one, "Type"));
                            float w;
                            pi.Weight = Live2DPet.ObjFloatOr(one, "Weight", out w) ? w : 0f;
                            pi.Reflect = ReadBool(one, "Reflect");
                            pi.Index = string.IsNullOrEmpty(pi.Id) ? -1 : indexOf(pi.Id);
                            setting.Inputs.Add(pi);
                            InputCount++;
                        }
                    }

                    string outArr = Live2DPet.JsonArrayBody(item, "Output");
                    if (outArr != null)
                    {
                        foreach (string one in Live2DPet.JsonObjects(outArr))
                        {
                            var po = new PhysOutput();
                            string dst = Live2DPet.JsonObjectBody(one, "Destination");
                            po.Id = dst == null ? null : Live2DPet.ObjString(dst, "Id");
                            po.Type = ReadType(Live2DPet.ObjString(one, "Type"));
                            float vi, wt;
                            po.VertexIndex = (int)(Live2DPet.ObjFloatOr(one, "VertexIndex", out vi) ? vi : 0f);
                            po.Weight = Live2DPet.ObjFloatOr(one, "Weight", out wt) ? wt : 0f;
                            po.Reflect = ReadBool(one, "Reflect");
                            // Scale 可能是数字（Angle）也可能是 {X,Y}（X/Y）
                            string scaleObj = Live2DPet.JsonObjectBody(one, "Scale");
                            if (scaleObj != null)
                            {
                                float sx, sy;
                                po.ScaleX = Live2DPet.ObjFloatOr(scaleObj, "X", out sx) ? sx : 0f;
                                po.ScaleY = Live2DPet.ObjFloatOr(scaleObj, "Y", out sy) ? sy : 0f;
                                po.AngleScale = po.ScaleX;
                            }
                            else
                            {
                                float s;
                                po.AngleScale = Live2DPet.ObjFloatOr(one, "Scale", out s) ? s : 0f;
                                po.ScaleX = po.AngleScale;
                                po.ScaleY = po.AngleScale;
                            }
                            po.Index = string.IsNullOrEmpty(po.Id) ? -1 : indexOf(po.Id);
                            setting.Outputs.Add(po);
                            OutputCount++;
                        }
                    }

                    string verts = Live2DPet.JsonArrayBody(item, "Vertices");
                    if (verts != null)
                    {
                        foreach (string one in Live2DPet.JsonObjects(verts))
                        {
                            var pt = new Particle();
                            string pos = Live2DPet.JsonObjectBody(one, "Position");
                            if (pos != null)
                            {
                                float x, y;
                                pt.Position = new V2f(
                                    Live2DPet.ObjFloatOr(pos, "X", out x) ? x : 0f,
                                    Live2DPet.ObjFloatOr(pos, "Y", out y) ? y : 0f);
                            }
                            float v;
                            pt.Mobility = Live2DPet.ObjFloatOr(one, "Mobility", out v) ? v : 1f;
                            pt.Delay = Live2DPet.ObjFloatOr(one, "Delay", out v) ? v : 1f;
                            pt.Acceleration = Live2DPet.ObjFloatOr(one, "Acceleration", out v) ? v : 1f;
                            pt.Radius = Live2DPet.ObjFloatOr(one, "Radius", out v) ? v : 0f;
                            pt.LastPosition = pt.Position;
                            pt.LastGravity = _gravity;
                            setting.Particles.Add(pt);
                        }
                    }

                    setting.Current = new float[setting.Outputs.Count];
                    setting.Previous = new float[setting.Outputs.Count];
                    _settings.Add(setting);
                }
                return _settings.Count > 0;
            }
            catch (Exception ex)
            {
                LastError = ex.GetType().Name + " " + ex.Message;
                _settings.Clear();
                return false;
            }
        }

        static void ReadNorm(string obj, Norm into)
        {
            if (obj == null) { into.Minimum = -10f; into.Maximum = 10f; into.Default = 0f; return; }
            float v;
            into.Minimum = Live2DPet.ObjFloatOr(obj, "Minimum", out v) ? v : -10f;
            into.Maximum = Live2DPet.ObjFloatOr(obj, "Maximum", out v) ? v : 10f;
            into.Default = Live2DPet.ObjFloatOr(obj, "Default", out v) ? v : 0f;
        }

        static int ReadType(string s)
        {
            if (string.Equals(s, "X", StringComparison.OrdinalIgnoreCase)) { return TypeX; }
            if (string.Equals(s, "Y", StringComparison.OrdinalIgnoreCase)) { return TypeY; }
            return TypeAngle;
        }

        static bool ReadBool(string obj, string key)
        {
            int i = obj.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
            if (i < 0) { return false; }
            int colon = obj.IndexOf(':', i);
            if (colon < 0) { return false; }
            return obj.IndexOf("true", colon, StringComparison.OrdinalIgnoreCase) > 0
                && obj.IndexOf("true", colon, StringComparison.OrdinalIgnoreCase) < colon + 8;
        }

        // ── 每帧推进 ─────────────────────────────────────────────

        /// <summary>清掉累计时间（换模型/暂停后调用，避免一次性补一大堆步）。</summary>
        public void Reset() { _remainTime = 0f; }

        /// <summary>
        /// 推进物理并把结果写回模型参数。必须在 csmUpdateModel 之前调用。
        /// </summary>
        public void Step(Live2DPet pet, double deltaSeconds)
        {
            if (_settings.Count == 0 || pet == null) { return; }
            LastNonFinite = 0;
            int pc = pet.ParamCount;
            if (pc <= 0) { return; }

            if (_paramCache == null || _paramCache.Length != pc)
            {
                _paramCache = new float[pc];
                _paramInputCache = new float[pc];
                for (int i = 0; i < pc; i++) { _paramInputCache[i] = pet.GetParamAt(i); }
            }

            float dt = (float)deltaSeconds;
            if (dt < 0f) { dt = 0f; }
            _remainTime += dt;
            if (_remainTime > MaxDeltaTime) { _remainTime = 0f; }

            float step = _fps > 0f ? 1f / _fps : dt;
            if (step <= 0f) { step = 1f / 30f; }

            int guard = 0;
            while (_remainTime >= step && guard++ < 8)
            {
                float inputWeight = _remainTime > 0f ? step / _remainTime : 1f;
                if (inputWeight > 1f) { inputWeight = 1f; }
                for (int j = 0; j < pc; j++)
                {
                    _paramCache[j] = _paramInputCache[j] * (1f - inputWeight) + pet.GetParamAt(j) * inputWeight;
                    _paramInputCache[j] = _paramCache[j];
                }

                for (int s = 0; s < _settings.Count; s++)
                {
                    Setting st = _settings[s];
                    for (int i = 0; i < st.Outputs.Count; i++) { st.Previous[i] = st.Current[i]; }
                    StepSetting(pet, st, step);
                }
                _remainTime -= step;
            }

            float alpha = step > 0f ? _remainTime / step : 1f;
            if (alpha < 0f) { alpha = 0f; }
            if (alpha > 1f) { alpha = 1f; }

            for (int s = 0; s < _settings.Count; s++)
            {
                Setting st = _settings[s];
                for (int i = 0; i < st.Outputs.Count; i++)
                {
                    PhysOutput po = st.Outputs[i];
                    if (po.Index < 0 || po.Index >= pc) { continue; }
                    float blended = st.Previous[i] * (1f - alpha) + st.Current[i] * alpha;
                    WriteOutput(pet, po, blended);
                }
            }
        }

        void StepSetting(Live2DPet pet, Setting st, float step)
        {
            V2f totalTranslation = new V2f(0f, 0f);
            float totalAngle = 0f;

            for (int i = 0; i < st.Inputs.Count; i++)
            {
                PhysInput pi = st.Inputs[i];
                if (pi.Index < 0) { continue; }
                float weight = pi.Weight / MaximumWeight;
                float value = _paramCache[pi.Index];
                float norm = NormalizeParameterValue(
                    value,
                    pet.ParamMinAt(pi.Index), pet.ParamMaxAt(pi.Index), pet.ParamDefaultAt(pi.Index),
                    st.NPos.Minimum, st.NPos.Maximum, st.NPos.Default,
                    st.NAng.Minimum, st.NAng.Maximum, st.NAng.Default,
                    pi.Type, pi.Reflect);
                if (pi.Type == TypeX) { totalTranslation.X += norm * weight; }
                else if (pi.Type == TypeY) { totalTranslation.Y += norm * weight; }
                else { totalAngle += norm * weight; }
            }

            float radAngle = DegreesToRadian(-totalAngle);
            float cos = (float)Math.Cos(radAngle);
            float sin = (float)Math.Sin(radAngle);
            float tx = totalTranslation.X * cos - totalTranslation.Y * sin;
            float ty = totalTranslation.X * sin + totalTranslation.Y * cos;
            totalTranslation = new V2f(tx, ty);

            UpdateParticles(st.Particles, totalTranslation, totalAngle,
                _wind, MovementThreshold * st.NPos.Maximum, step, AirResistance);

            for (int i = 0; i < st.Outputs.Count; i++)
            {
                PhysOutput po = st.Outputs[i];
                int idx = po.VertexIndex;
                if (idx < 1 || idx >= st.Particles.Count) { continue; }
                V2f translation = V2f.Sub(st.Particles[idx].Position, st.Particles[idx - 1].Position);
                st.Current[i] = OutputValue(st.Particles, idx, translation, po);
            }
        }

        float OutputValue(List<Particle> particles, int idx, V2f translation, PhysOutput po)
        {
            if (po.Type == TypeX) { return po.Reflect ? -translation.X : translation.X; }
            if (po.Type == TypeY) { return po.Reflect ? -translation.Y : translation.Y; }

            V2f parent;
            if (idx >= 2) { parent = V2f.Sub(particles[idx - 1].Position, particles[idx - 2].Position); }
            else { parent = V2f.Mul(_gravity, -1f); }
            float value = DirectionToRadian(parent, translation);
            return po.Reflect ? -value : value;
        }

        void WriteOutput(Live2DPet pet, PhysOutput po, float translation)
        {
            float scale = po.Type == TypeX ? po.ScaleX : (po.Type == TypeY ? po.ScaleY : po.AngleScale);
            float value = translation * scale;
            if (float.IsNaN(value) || float.IsInfinity(value)) { LastNonFinite++; return; }

            float min = pet.ParamMinAt(po.Index);
            float max = pet.ParamMaxAt(po.Index);
            if (value < min)
            {
                if (value < po.BelowMinimum) { po.BelowMinimum = value; }
                value = min;
            }
            else if (value > max)
            {
                if (value > po.ExceededMaximum) { po.ExceededMaximum = value; }
                value = max;
            }

            float weight = po.Weight / MaximumWeight;
            float current = pet.GetParamAt(po.Index);
            float result = weight >= 1f ? value : current * (1f - weight) + value * weight;
            pet.SetParamAt(po.Index, result);
        }

        // ── 官方算法的小工具（逐行照抄，别"优化"） ─────────────────

        /// <summary>
        /// 参数值 → 归一化值。注意最后一句：**没标 Reflect 的反而取反**（官方就是这么写的）。
        /// </summary>
        static float NormalizeParameterValue(
            float value, float paramMin, float paramMax, float paramDefault,
            float normPosMin, float normPosMax, float normPosDefault,
            float normAngMin, float normAngMax, float normAngDefault,
            int type, bool isInverted)
        {
            float nMin = type == TypeAngle ? normAngMin : normPosMin;
            float nMax = type == TypeAngle ? normAngMax : normPosMax;
            float nDefault = type == TypeAngle ? normAngDefault : normPosDefault;

            float maxValue = Math.Max(paramMax, paramMin);
            if (value > maxValue) { value = maxValue; }
            float minValue = Math.Min(paramMax, paramMin);
            if (value < minValue) { value = minValue; }

            float minNorm = Math.Min(nMin, nMax);
            float maxNorm = Math.Max(nMin, nMax);
            float midNorm = nDefault;

            float midValue = minValue + Math.Abs(maxValue - minValue) / 2f;
            float paramValue = value - midValue;
            float result;
            if (paramValue > 0f)
            {
                float nLength = maxNorm - midNorm;
                float pLength = maxValue - midValue;
                result = pLength != 0f ? paramValue * (nLength / pLength) + midNorm : midNorm;
            }
            else if (paramValue < 0f)
            {
                float nLength = minNorm - midNorm;
                float pLength = minValue - midValue;
                result = pLength != 0f ? paramValue * (nLength / pLength) + midNorm : midNorm;
            }
            else
            {
                result = midNorm;
            }
            return isInverted ? result : -result;
        }

        void UpdateParticles(List<Particle> strand, V2f totalTranslation, float totalAngle,
            V2f windDirection, float thresholdValue, float deltaTimeSeconds, float airResistance)
        {
            if (strand.Count == 0) { return; }
            strand[0].Position = totalTranslation;

            float totalRadian = DegreesToRadian(totalAngle);
            V2f currentGravity = RadianToDirection(totalRadian);
            currentGravity.Normalize();

            for (int i = 1; i < strand.Count; i++)
            {
                Particle p = strand[i];
                p.Force = V2f.Add(V2f.Mul(currentGravity, p.Acceleration), windDirection);
                p.LastPosition = p.Position;

                float delay = p.Delay * deltaTimeSeconds * 30f;
                V2f direction = V2f.Sub(p.Position, strand[i - 1].Position);

                float radian = DirectionToRadian(p.LastGravity, currentGravity) / airResistance;
                float cos = (float)Math.Cos(radian);
                float sin = (float)Math.Sin(radian);
                float dx = cos * direction.X - direction.Y * sin;
                float dy = sin * direction.X + direction.Y * cos;
                direction = new V2f(dx, dy);

                p.Position = V2f.Add(strand[i - 1].Position, direction);

                V2f velocity = V2f.Mul(p.Velocity, delay);
                V2f force = V2f.Mul(V2f.Mul(p.Force, delay), delay);
                p.Position = V2f.Add(V2f.Add(p.Position, velocity), force);

                V2f newDirection = V2f.Sub(p.Position, strand[i - 1].Position);
                newDirection.Normalize();
                p.Position = V2f.Add(strand[i - 1].Position, V2f.Mul(newDirection, p.Radius));

                if (Math.Abs(p.Position.X) < thresholdValue) { p.Position.X = 0f; }

                if (delay != 0f)
                {
                    p.Velocity = V2f.Sub(p.Position, p.LastPosition);
                    p.Velocity = V2f.Div(p.Velocity, delay);
                    p.Velocity = V2f.Mul(p.Velocity, p.Mobility);
                }

                p.Force = new V2f(0f, 0f);
                p.LastGravity = new V2f(currentGravity.X, currentGravity.Y);
            }
        }

        static float DegreesToRadian(float deg) { return deg * (float)Math.PI / 180f; }

        static V2f RadianToDirection(float radian)
        {
            return new V2f((float)Math.Sin(radian), (float)Math.Cos(radian));
        }

        /// <summary>两个方向之间的夹角（-π..π）。</summary>
        static float DirectionToRadian(V2f from, V2f to)
        {
            float q1 = (float)Math.Atan2(to.Y, to.X);
            float q2 = (float)Math.Atan2(from.Y, from.X);
            float ret = q1 - q2;
            while (ret < -Math.PI) { ret += (float)Math.PI * 2f; }
            while (ret > Math.PI) { ret -= (float)Math.PI * 2f; }
            return ret;
        }
    }