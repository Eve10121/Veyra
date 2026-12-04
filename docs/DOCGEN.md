# 让她写 Word 文档（docgen 扩展）

> 2026-11-28 新增。给 Veyra 一支"能写 .docx 的笔"，配合已有的"读文档"能力（`services/doc_extract.py`），
> 她就能做「给一份格式要求 → 按着写一篇论文并产出文件」这类活。

---

## 1. 她多了两个工具

| 工具 | 干什么 |
|---|---|
| `write_doc(title, content, filename?, style?)` | 把结构化文字写成 `.docx`，返回**路径 + 结构 + 各章字数** |
| `check_doc(filename)` | 读回已生成的 `.docx`，回报总字数、标题数、每节字数（改稿前后确认用） |

文件默认写到 `D:\Veyra\data\exports\`，**也可以指定目录**（见下）。

---

## 1′. 怎么指定保存目录

三种方式，优先级从高到低：

| 方式 | 怎么做 | 适合 |
|---|---|---|
| **跟她说**（单次） | 「生成后存到 `D:\论文\毕业设计`」 | 临时换个地方 |
| **扩展设置**（长期默认） | 侧栏「扩展」→ docgen → **默认保存目录** 填 `D:\论文` | 以后都存这儿 |
| 不管 | 落到 `D:\Veyra\data\exports\` | 只是想先看看 |

规则：

- **绝对路径**（`D:\论文`、`E:\作业\期末`）→ 直接用，文件夹不存在会自动建
- **相对路径**（`论文`）→ 落在 `data\exports\论文\`
- **系统目录会被拒绝**：`C:\Windows`、`C:\Program Files`、`C:\ProgramData` 一律不写（写错地方比写不出来更糟）
- 同名文件自动加 `-2`、`-3`，**不会覆盖**你手上的那一版

她调用时传的是 `write_doc` 的 `folder` 参数，所以你在聊天里怎么说都行，只要她听懂"存到哪儿"。

### content 的写法（轻量标记）

```
# 一、绪论
正文直接写，一行一段。
## 1.1 研究背景
- 列表项
| 表头A | 表头B |
| 数据1 | 数据2 |
---
```

- `#` / `##` / `###` → 一/二/三级标题
- `-` → 项目符号列表
- `| a | b |` → 表格（连续多行；第一行当表头）
- `---` → 分页符
- 其余每行 → 一个正文段落（1.5 倍行距、首行缩进 2 字符）

`style` 可以传 `"宋体 小四 1.5倍行距"`、`"仿宋 小四 双倍行距 不缩进"` 这类，认得出中文常用的几种字号和间距；认不出的保持默认。

---

## 2. 为什么她要"自检"

`write_doc` 返回的不只是路径，还有：

```
已生成 Word 文档：D:\Veyra\data\exports\论文.docx（36 KB）
排版：宋体 12pt / 1.5 倍行距 / 首行缩进 2 字符
结构：标题 1 个、小标题 5 个、正文 3 段、列表 2 项、表格 1 张
字数：约 6812 字
各章节字数：
  · 一、绪论 —— 1240 字
  · 1.1 研究背景 —— 860 字
提醒：「三、结论」只有 120 字，如果格式要求写了字数下限，这几节还要扩写。
```

这是她的"眼睛"：没有这段回读，她不知道哪一章太短、表格有没有写进去。

---

## 2′. 套模板（2026-11-28 补）

除了「新建空白文档」，她还能**照别人的模板写**。两个工具配合：

```
inspect_template("E:\test\软件工程\模板.docx")
  → 纸张 A4 / 页边距 上2.5 下2.5 左3.2 右3.2 / 可用样式 1级标题→「Heading 1」… / 正文 10.5pt

write_doc(title=..., content=..., template="E:\test\软件工程\模板.docx",
          replace="网***=网络工程; ***=张三", sources="…")
```

`template` 走的是「**复制模板 → 清空正文 → 用模板自己的样式写**」：

| 保留 | 说明 |
|---|---|
| 页面设置 | 纸张、页边距、分节 |
| 样式定义 | `Normal`/`Heading 1-3`/列表样式全在，写进去就带着 |
| 页眉页脚 | 原样不动 |
| 封面 | 默认保留到**第一个分页符**；也可以用 `keep_until="说明"` 指定从某段开始清 |

`replace` 用于填模板里的空位（`专业：网***` 这种），**改的是 run 文本**，
如果模板把一句话拆成了好几个 run，可能替换不全 —— 自检里会报「替换了 N 处」。

⚠️ 模板必须是 `.docx`；`.doc` 老格式要先在 Word 里另存（她会明确提示）。

---

## 3. 先查资料，再动笔（防"凭记忆编"）

**2026-11-28 踩过的坑**：让她写一篇「明日方舟自动化脚本」的论文，她 2000 多字一口气写完，
**全程一次网都没搜**，内容读着通顺，但没有任何可核对的出处。

现在有两道闸：

| 闸 | 规则 |
|---|---|
| **提示词** | `manifest.envPrompt` 明写「写作前先 web_search 3~5 次，正文末尾加参考文献，不许编事实/数据/引文」 |
| **工具闸** | `write_doc` 收到 **1200 字以上、且像论文/报告**（含摘要/关键词/参考文献/绪论… 命中 2 个）的 content，但 `sources` 为空 → **直接拒绝**，并要求先搜；确实不需要联网时传 `sources="不需要联网"` |

有 `sources` 时，工具会自动在文末加一节「资料来源」，逐条列出。

搜索本身走的是模型网关的 `/tools/search`（`agent_core/websearch.py`）。
**第三方网关（opencode.ai 之类）通常没有这个端点** —— 2026-11-28 的日志：

```
POST https://api.deepseek.com/v1/tools/search                     → 200 OK
POST https://opencode.ai/inference/go/openai/v1/v1/tools/search   → 404   ← 网关没有 + 拼错
```

### 现在有三层：原生 → 网关 → 自带抓取

| 层 | 走哪 | 成本 / 质量 |
|---|---|---|
| 1 | **DeepSeek 原生服务端搜索**（Anthropic Messages + `web_search_20250305`，`services/search_deepseek.py`） | 每次算一次模型调用；质量最高、带引用摘要 |
| 2 | 模型网关 `/tools/search`（DeepSeek 私有 API） | 按次计费；质量高 |
| 3 | `services/search_fallback.py`：Bing RSS → DuckDuckGo HTML | 免费；质量中等，可能被反爬 |
| — | 三层都不通 | 抛 `SearchError`，她必须如实说「我搜不了」 |

第一层就是 **DSH 里我自己的 `web_search` 用的那条路**（包 `@deepseek-ai/dsh-web-search-deepseek`），
所以她的搜索质量现在和我一致。关掉它：`data/config/settings.json` 里设
`"search_tool_backend": "no-native"`；端点/模型可另配 `search_tool_base_url` / `search_tool_model`。

启动自检会明说走的是哪一层：

```
搜索自检：… → 可用（返回 1 条，走的是 DeepSeek 原生服务端搜索）
主搜索接口不可用（…），改用自带后端兜底
兜底搜索命中 1 条（Bing RSS）：今天 新闻
搜索自检：… → 可用（返回 1 条，走的是自带后端（Bing/DDG））
```

> 实测方式：把 `search_base_url` 临时改成 `http://127.0.0.1:9/v1`（必然连不上）重启，
> 日志显示 Bing RSS 命中 1 条 —— 兜底链路真的能出结果，不是"写了没跑"。

**代价**：抓的是公开结果页，Bing/DDG 改版可能要跟着改解析；原生搜索按次收费。

---

## 4. 依赖是怎么装进来的

`python-docx` 不在 Veyra 的内嵌 Python 里，而那个 Python **没有 pip**。所以：

```powershell
D:\Veyra\.python\python.exe D:\Veyra\tools\vendor-docx.py
```

它从本机已有的 site-packages（默认找 `%USERPROFILE%\.dsh\dsh-runtimes\*\dependencies\python\Lib\site-packages`）
把 `docx` / `lxml` / `typing_extensions` 拷进 `D:\Veyra\.python\Lib\site-packages`。

- `.python/` 在 `.gitignore` 里，所以这是**每台机器一次**的步骤
- 换机器 / 重装 Python 后重跑一次即可
- 只想确认装没装：`... vendor-docx.py --check`

> ⚠️ 往 `.python` 里写文件需要**沙箱外的 shell**（沙箱会拒绝写这个目录）。用 MCP 的 PowerShell 跑。

---

## 4. 能力边界（跟用户说清楚，别过度承诺）

**能保证**
- 标题层级、字体字号、行距、首行缩进、页边距、表格、分页
- 按文字要求组织内容（章节结构、每章字数、摘要关键词、参考文献条目格式）
- 单次最多 6 万字；超了会明确拒绝并建议分两次写

**只能"接近"，不能 1:1 复刻**
- 学校模板 `.docx` 里的复杂样式（分节、页眉页脚偏移、样式继承、多级列表编号）
- 目录页码/自动域：能插，但要在 Word 里按 F9 更新

**做不到**
- 扫描版 PDF 里的文字（读不出来，只能走截图发图）
- 老格式 `.xls`（BIFF 二进制，还没做）

> `.doc`（Word 97-2003）**已经支持**：走 CFB 复合文档 + FIB + 片段表解出正文，
> 跟 Word 自己的 `Content.Text` 对过（同一份 224KB 申报表，归一化后 1734 字符完全一致）。
> 实现见 `services/doc_extract.py` 的 `_CompoundFile` / `_from_doc`。

---

## 5. 开发侧的坑

1. **扩展默认是关闭的**：新的 `data\extensions\<name>` 放进去了，还得启用一次
   （界面「扩展」页，或 `POST /api/extensions/toggle {"name":"docgen","enabled":true}`）。
2. **中文要自己设 `w:eastAsia`**：`python-docx` 的 `run.font.name` 只管西文，中文得写
   `rPr/rFonts` 的 `w:eastAsia`，否则 Word 里显示的是宋体回退、不是你要的字体。
3. **首行缩进按"字"算**：`first_line_indent = 字号 × 2`（小四 12pt → 24pt），别用固定厘米。
4. **重名不要覆盖**：`write_doc` 遇到同名文件自动加 `-2`，避免把她刚写好的一版顶掉。
5. **测试**：`app/tests/test_docgen.py` 六条（标记解析、真写出能读回、各章字数、超长拒绝、回读、缺依赖的人话）。
