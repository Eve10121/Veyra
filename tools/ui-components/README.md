# Veyra 共享界面组件

这里维护对话首页快捷栏、离线剧场底栏和附件选择器。主页面沿用原生 JS。组件只接收入口标识、标签、图标、当前页和回调，角色内容、用户消息和文件数据继续由原模块处理。

## 本地构建

在仓库根目录使用 Node.js 20 或 22 和 npm。第一次安装需访问 npm 和 GitHub。安装时关闭依赖的生命周期脚本。

~~~powershell
npm --prefix tools/ui-components ci --ignore-scripts --no-fund --no-audit
npm --prefix tools/ui-components run build
Copy-Item -Path .\app\web\static\theater\* -Destination .\mobile\www\theater -Recurse -Force
node --test app/tests/theater_interface.test.js
node app/tests/panels_dom.test.js
~~~

- 构建输出在 **app/web/static/theater/vendor/**，脚本为 **veyra-controls.min.js**，许可证汇总为 **veyra-controls.LICENSE.txt**。两个文件一起分发，运行时无需访问外部组件站点。
- 修改 JSX 后重复构建和复制。只改共享 CSS 或 JS 时重复复制。手工构建 Windows 安装包、Android APK 前先完成上述步骤。发布工作流和 Docker 在构建阶段自动生成组件包。
- 依赖已经安装，且 **.cache/magicui/** 三个文件完整时，直接运行构建命令可以离线复用。原始缓存、安装目录和产物均被 Git 忽略。首次直接运行未构建的源码时，浏览器可能报告该本地脚本缺失，原生快捷操作和附件面板仍可用。

## 来源与更新

[Magic UI](https://github.com/magicuidesign/magicui/tree/7f784bac83b5f029e78b52bed61183758fa0bd4e) 的 Dock、Magic Card 和许可证在 build.mjs 中固定提交与 SHA-256。校验失败会停止打包。更新时先核对上游文件、依赖、许可证和交互差异，再同步提交号与三个校验值，并将旧缓存移到备份目录。

[Radix Primitives](https://github.com/radix-ui/primitives) 的 Toolbar、Tooltip、Dialog 和依赖版本由 package-lock.json 固定。React 与 Motion 只在组件包内使用。classes.mjs 负责拼接类名，组件样式放在共用的 interface.css 中。

## 回归检查

1. 空会话中能用鼠标、触屏和键盘打开附件、任务、会话或快速查找。快捷栏使用方向键移焦、回车执行。放大图标时文字与触控范围不移动。
2. 弹窗打开后焦点落在照片按钮。Esc、取消或返回只关闭当前面板，关闭后恢复原入口。照片和文档须触发对应的原生文件选择器。
3. 离线打开四个剧场页面，确认当前页标记与底栏同步。320 像素宽度下检查裁切和横向滚动。键盘、安全区和系统返回键需在 Android 实机复测。
4. 组件加载失败或浏览器不具备所需布局能力时，检查原生入口，确保没有重复按钮。
