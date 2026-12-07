# Prompt Agent · 提示词助手

## Windows 启动

先解压整个 ZIP，双击 Demo.cmd 即可离线试用。正式使用时把 .env.example 复制为 .env，填写 DEEPSEEK_API_KEY 后双击 Start.cmd。也可以把旧项目的 .env 复制到 main.py 旁边。需要 Python 3.10+ 和 Windows 的 py 启动器。源代码无需 npm 或 pip 安装。

默认在 Windows 的 Edge 独立窗口中打开，找不到 Edge 时使用默认浏览器。保留启动时的终端窗口，使用完毕按 Ctrl+C 停止本地进程。macOS / Linux 可用 python3 main.py 或 python3 main.py --demo。

## 使用与数据

点击「新建对话」输入需求。生成的提示词支持复制原文，可以继续要求修改。在离线模式中「演示澄清」会展示澄清问题，「演示失败」可体验重试。离线模式仅使用本地模板。连接 DeepSeek 后才会生成模型回复。

后端只监听本机回环地址，API Key 在 Python 内读取。正式模式使用 chat.sqlite3，离线模式使用 demo.sqlite3，沿用旧版的数据表和默认数据目录。Windows 默认为 %LOCALAPPDATA%/prompt-agent，macOS 为 ~/Library/Application Support/prompt-agent，Linux 为 $XDG_DATA_HOME/prompt-agent 或 ~/.local/share/prompt-agent。旧版如果使用了 --data-dir，请使用同一路径。升级时先关闭旧版。

ui/styles.css 控制视觉，ui/ui.js 控制交互，skills/draft-prompts/SKILL.md 定义提示词编写规则。CSS 设计参考了 GitHub 上的 [anthropics/skills · frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design)。
