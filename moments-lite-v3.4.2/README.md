# Moments Lite

> Windows · Python · OpenCV · Tesseract · v3.4.2（发行候选）

面向 Windows 桌面微信朋友圈的视觉交互实验。通过本地截图、模板匹配、OCR 和窗口归属检查识别界面状态。默认只预览，不发送鼠标点击或滚动事件。项目独立于早期 RPA ENGINE 图形工作台，无需安装该工作台。

**使用边界：** 仅在自己有权操作的客户端中进行有限、有人监督的测试。自动化社交互动可能违反平台规则或导致账号限制；不要用于刷量、骚扰、无人值守批量互动或规避平台限制。不要在管理员权限下运行。本项目非微信官方软件，不保证兼容、成功率或账号安全。

## 功能与设计

- 本地 OpenCV 模板匹配，识别当前窗口中的菜单候选。
- Tesseract 简体中文 OCR，用于判断赞 / 取消赞等菜单状态；不明确时不发送点赞点击。
- 根据屏幕纵坐标顺序遍历；滚动后使用图像重叠位移估计继承搜索游标。
- Windows 窗口归属检查、Qt 弹出菜单校验、边缘区域过滤、异常停止。
- 输出处理摘要及耗时；点击请求计数不是服务器确认的点赞数量。
- 不使用微信网络协议、账号凭证、进程注入或 Hook。

## 目录

```text
moments-lite/
├── moments_batch.py             # 独立主程序
├── moments_menu_current.png     # 菜单模板
├── moments_like_current.png     # 赞按钮模板
├── requirements.txt            # Python 依赖
├── README.md
├── LICENSE
└── .gitignore
```

## 环境与安装

推荐 Windows 10/11 和 Python 3.12。Python 3.12 为此前本机测试使用的版本；其他版本没有系统验证。微信窗口需完整显示在主屏幕，当前实现依赖特定 Qt 窗口类名，不保证所有微信版本可用。

在项目根目录打开普通权限 PowerShell：

```powershell
python -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt
```

实际操作模式需要 Tesseract OCR 及 `chi_sim` 语言模型。可参考 [Tesseract 安装文档](https://tesseract-ocr.github.io/tessdoc/Installation.html)。程序优先寻找 `D:\Tools\tesseract.exe`，其次查找当前 PATH。请根据实际安装路径配置 PATH。检查：

```powershell
tesseract --version
tesseract --list-langs
```

## 快速验证

先打开朋友圈并关闭已有的弹出菜单，在 PowerShell 运行：

```powershell
& ".\.venv\Scripts\python.exe" moments_batch.py
```

启动倒计时内切换到朋友圈窗口，并保持窗口可见。默认预览仅列出菜单候选，不会点击或滚动。查看参数说明：

```powershell
& ".\.venv\Scripts\python.exe" moments_batch.py --help
```

## 示例
& "D:\Projects\WeChatRPA\.venv\Scripts\python.exe" moments_batch.py --apply --delay 20 --limit 999 --scrolls 999 --scroll-clicks 300 --scroll-gap-ms 99

如需进行受监督的交互测试，请先确认预览识别无误，选择单条测试而不是扩大操作规模。按 ESC、Ctrl+C（终端获得焦点时）或将鼠标移至屏幕角落可以中止。结束后请手动检查实际状态。

## 已知限制

| 情况 | 说明 |
|---|---|
| 识别不到按钮 | 模板随微信版本、DPI、主题和窗口尺寸变化。 |
| 窗口变化 | 前台窗口、客户区、弹出菜单归属不符合预期时停止。 |
| 页面重新进入 | 微信可能刷新到顶部；没有持久化帖子身份记录。 |
| 滚动 | 滚轮刻度不等于像素；滚动距离依赖客户端。缺少可靠重叠时停止。 |
| 操作结果 | 统计的是发送的点击请求，不保证实际成功。 |
| 运行边界 | 实际循环仍有独立的检查次数（40条）、会话时间和导航/点击参数限制。 |

## 版本与测试状态

v3.4.2 发行候选来自此前的独立脚本迭代。本次整理移除了早期 RPA GUI、任务调度、EXE 构建产物、旧版本脚本和本地配置。主程序固定读取同目录的两张模板，不再查找上级目录的历史模板。新发行目录尚未完成 Windows 实机回归测试；本次已验证 Python 语法、命令行帮助、模板可读性和本地静态函数的基本断言。

提交 Issue 时请提供版本号、Windows / 微信版本和去除个人信息的错误日志；不要上传聊天内容、朋友圈原始截图、账号信息、密钥或个人配置。

## 来源与许可证

参考项目：[fish1234-cn/weixinpyq](https://github.com/fish1234-cn/weixinpyq)（原仓库 MIT，原版权声明：Copyright (c) 2026 fish123cn）。本项目为后续 AI 辅助开发与实机迭代的独立精简实现。保留上游版权声明，许可证见 `LICENSE`；发布者应确认新增内容及界面模板的分发权利。微信及其相关标识属于各自权利人。
