# 前端视觉升级任务单（2026-11-28，给接手的 agent）

> 配套阅读：[UI-HANDOFF.md](UI-HANDOFF.md) 的「0′ 2026-11-28 增量速览」和
> [NEW-SESSION-PROMPT.md](../NEW-SESSION-PROMPT.md)（项目铁律）。
> 本单只讲**这一轮要做什么、绝对不能做什么**。

## 1. 目标文件（就这三个）

| 文件 | 现在的行数 | 你能做什么 |
|---|---|---|
| `app/web/chat.html` | 106 | **只**改 `?v=` 版本号 |
| `app/web/static/app.css` | 约 5 065 | **只能追加**新区块，不许覆写、不许删旧规则 |
| `app/web/static/app.js` | 约 6 250 | 只有在需要新类名/新 DOM 时才改（字符串模板） |

`app/web/static/ui-utils.js` 是纯函数 + node 断言，除非改算法，否则别动。

## 2. 三条红线（碰了整站会坏）

1. **不要"覆写" `app.css`。**
   这 5 000 行里有 7×2 套主题、整个外观面板、面板系统、手机断点。
   覆写 = 打开应用只剩裸文字。要加样式就**在文件末尾新增一节**：
   ```css
   /* ══ 17. 视觉升级（2026-11-28）══════════════════ */
   /* 只写新规则 / 只覆盖你想改的选择器，别整段替换 */
   ```
2. **不要改主题 id**（`studio original canopy current hearth orchid classic`）。
   它们存在 `data/config/ui.json`，改名等于清空用户设置。
3. **不要动这两个选择器的语义**（它们承载用户自己选的样式）：
   - `.row.user .bubble { background: var(--user); color: var(--on-accent); }`
     —— `--user` 由外观面板实时计算（跟主题 / 单色 / 渐变 + 角度），
     写死成某个 tint 会让「单色/渐变」直接失效，`--on-accent` 换成深色还会掉对比度。
   - `.send` —— 输入舱的发送键是**主色填充 + 白字**，视觉权重最高；
     可以加 hover/active 微动效，**不要把配色改成浅底主色字**。

## 3. 想落地的视觉改造：按这个映射来

你原来那套 CSS 的令牌名是 `--primary-*`，本项目叫 `--accent*`。**不要另起一套**，
否则两套色系会打架（改主题时只有一套跟着变）。建议：

| 你原来的 | 本项目的写法 |
|---|---|
| `--primary-color` | `var(--accent)` |
| `--primary-tint-10/16/24` | `color-mix(in srgb, var(--accent) N%, var(--panel))` |
| `--primary-border` | `color-mix(in srgb, var(--accent) 22%, transparent)` |
| `--primary-ink` | 亮色下 `var(--accent)` 或 `var(--text)`；暗色下 `var(--accent-bright)` |
| `--surface-bot` / `--ink-bot` | `var(--bot-bg)` / `var(--text)` |
| 新增动效令牌 | ✅ 可以加：`--vc-duration: 150ms`、`--vc-ease-spring: cubic-bezier(.34,1.56,.64,1)` |

## 4. 允许 / 鼓励改的（现在确实缺）

- **`:focus-visible` 焦点环**：`.panel button`、`.send`、`.rail-item`、`.theme-card`、
  `.tex-swatch`、`.grad-stop`、`input`、`textarea`（现在基本没有，键盘用户看不见焦点）
- **`:active` 回弹**：按钮 `/ check 开关` 加 `transform: scale(.96)` + 弹性曲线
- **`:disabled` 统一**：`opacity: .45; cursor: default; transform: none; box-shadow: none`
- **`hover` 抬升**：`.theme-card`、`.tex-swatch`、`.ext-card` 加 `translateY(-1px)` + 柔和阴影
- **checkbox 开关**：`.panel input[type="checkbox"]` 已有自定义样式（约 L2444），
  可以重画（轨道 + 圆形滑块 + `:checked::after` 位移），但**尺寸别超过 44×26**，
  手机端点得到为准
- **`@media (prefers-reduced-motion: reduce)`**：新增的动效全部在这里关掉
- **暗色对比度**：`--muted` / `--muted-dim` 对深底可能不够，用 `color-mix` 提亮一档

## 5. 硬约束（这两天踩过的，违反会白改）

1. `#log` **就是** `<main id="log">`，而且是滚动容器：
   背景/纹理必须写在 `#log` 上；想覆盖整个滚动区域用 `background-attachment: local`；
   ❌ 别拿 `#log::before { position:absolute; inset:0 }` 当背景层（只有一屏高、钉在顶部）。
2. **`background` 简写会重置 `background-image`** —— `#log` 同时用 `background-color`
   （聊天背景）和 `background-image`（纹理），别往上写简写。
3. **`pointerdown` 里 `preventDefault()` 会吞掉 `click`/`dblclick`**（Chromium）。
4. **拖动过程中别重建 DOM**，否则 `dblclick` 失效（渐变圆点踩过）。
5. 面板是 flex 列，**卡片类元素要 `flex: none`**，否则被压成 0 高。
6. **`.ps1` 保持纯 ASCII**；**别用 PowerShell 改 HTML/JS/CSS**（插值吃 `$`、GBK 炸中文）。
7. 改完 `app.css` / `app.js` **必须 bump `chat.html` 里的 `?v=`**（静态文件 `max-age=60`）。

## 6. 验收（做到什么算完成）

```powershell
node --check app\web\static\app.js
$env:QQBOT_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
& 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'    # 基线 923/923，必须全绿
tools\restart-veyra.ps1                                  # 在沙箱外的 shell 里跑
```

人工检查矩阵：

| 维度 | 要看的 |
|---|---|
| 亮色 × 7 套预设 | 气泡（跟主题/单色/渐变）、按钮、开关、面板卡片都不串色 |
| 暗色 × 7 套预设 | 同上，另看 `--muted` 文本对比度 |
| 外观面板 | 渐变编辑器拖点/双击/加点/删点/角度都还能用；预览卡正常 |
| 键盘 | Tab 走一遍：rail → 面板控件 → 发送，焦点环清晰可见 |
| 手机 ≤600px | 触控目标 ≥44px；开关不溢出；面板不横向滚动 |
| 动效 | 开 `prefers-reduced-motion` 后不再有位移/缩放 |

## 7. 提交切分建议

1. 动效令牌 + focus-visible + disabled（纯新增，风险最低）
2. checkbox 开关重画
3. 卡片/按钮 hover 抬升
4. 暗色对比度微调
5. 最后统一 bump `?v=`

每步都跑测试；**别一边跑测试一边重启**（重启脚本会跳过 `run_tests.py`，但别赌）。
