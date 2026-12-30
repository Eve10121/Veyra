"""前端样式层的加载顺序（唯一声明处）。

2026-12-04 之前，这份顺序抄在 `app/web/static/app.css` 的 `@import` 里，只给测试当基准；
浏览器从不加载 app.css（`chat.html` 已按同一顺序直接 `<link>` 九个分层样式），
那份文件于是成了只为测试存在的死文件，已删除。

现在顺序只写在这里：
- `test_css_order.py` 用它校验 `chat.html` 的 `<link>` 顺序，并做层叠规则检查；
- `test_css_contracts.py` 用它按同样顺序拼接样式文本做契约断言。

改顺序 = 同时改 `chat.html` 和这里。
"""

STYLE_LAYERS = (
    "styles/base.css",              # 设计令牌、字体、基础排版
    "styles/chat.css",              # 对话舞台、气泡、Markdown、流式
    "styles/panels-core.css",       # 面板容器、按钮、表单、网格
    "styles/themes.css",            # 主题预设、聊天纹理、深浅色
    "styles/panels-views.css",      # 各面板的视图细节
    "styles/chat-overlays.css",     # 多选、图片查看、弹层
    "styles/voice-call.css",        # 伙伴通话、头像频谱与字幕
    "styles/polish-and-motion.css", # 动效与外观收口（含生物钟、夜间色温）
    "styles/bond.css",              # 羁绊球与浮窗
    "styles/models-and-combo.css",  # 模型下拉与组合控件
    "theater/theater.css",          # 双模切换器、二级页签与剧场模式样式
    "theater/interface.css",        # 联网与离线共用的导航、剧场及交互组件
    "styles/workspace.css",         # 伙伴、桌面和手机联网工作区
)
