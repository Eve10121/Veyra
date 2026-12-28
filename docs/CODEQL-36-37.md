# 委托卡与离线剧场安全修复

## 范围与顺序

1. 处理 #36。委托卡编辑器会把表单读取值和任务数据再次拼入 HTML。改用 DOM 节点、文本和控件属性构建整张卡，保留原有样式、选择器、读写事件、草稿、步骤增删和跟进确认。用含引号、尖括号与实体的文本验证重绘后原样保留。
2. 处理 #37。主模型和 MVU 额外模型共用加密存储。Android 使用 Android Keystore 中的 AES 密钥，网页使用 Web Crypto 的不可导出密钥。只把加密后的凭据记录放入本地 IndexedDB，使用独立的用途标识，普通配置只返回掩码。保留空值不覆盖、显式清除及电脑导入语义。
3. 兼容旧版本。读取旧 Preferences 和 localStorage，先写入加密记录并验证，再移除两个旧来源。失败时不新增明文、不误删原值、不覆盖已有密文。密钥异常允许重新设置。迁移只在应用运行时发生，测试使用虚构凭据。
4. 验证委托卡 DOM 回归、离线密钥迁移和清除、失败分支、剧场回归、Android 编译和移动静态资源一致性。不修改版本或发布 APK。GitHub 告警状态以提交后的 CodeQL 扫描为准。

## 验证记录

- 委托卡整卡使用 DOM 节点构建，输入框赋值与显示文本分离。重绘、删除、添加、保存后引号和尖括号都按原文保留。面板测试覆盖 13 个面板、70 条断言。对应规则见 [CodeQL 的 DOM 文本重解析说明](https://codeql.github.com/codeql-query-help/javascript/js-xss-through-dom/)。
- 两个凭据槽位分别使用 AES-GCM 加密，槽位参与认证。旧存储只读和清除，迁移记录写入事务完成并可解密后才清除旧值。清理失败会在下次读取重试。Android 的 Capacitor 桥接日志已关闭，本地打包脚本会同步配置。参考 [CodeQL 的敏感信息存储建议](https://codeql.github.com/codeql-query-help/javascript/js-clear-text-storage-of-sensitive-data/)、[Android Keystore](https://developer.android.com/privacy-and-security/keystore) 和 [Android 加密指南](https://developer.android.com/privacy-and-security/cryptography)。
- 26 个非浏览器测试文件及 Chromium 回归通过。浏览器使用真实 IndexedDB 和 Web Crypto，模拟旧存储和原生插件，检查并发迁移、写入失败、清除重试、独立替换、显式清除和不可读后的重新录入。Android 离线编译通过。两个共享脚本在桌面源码与手机离线目录中一致。
- 新逻辑需要新版应用才能在手机生效。原生 Keystore 尚未真机验证。当前机器没有 CodeQL CLI，未在 GitHub 运行扫描。未发布 APK，未修改版本。
