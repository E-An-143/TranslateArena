# Translate Arena

三位独立翻译者并行生成候选，Judge 按四个维度评分，由应用计算各候选的总分并展示评审结果。面向 Windows 10/11 x64，使用 Python、PySide6 / Qt Quick、httpx 与 SQLite。

## 翻译与评审

应用默认使用多维度评审，并支持在设置中自由组合开启 **LLM Judge**（DeepSeek / OpenAI / Anthropic 对话接口）与 **SystemOne 评审**（AMD Token Factory 的 `Clef` 与 `d3` 决策模型）。所有启用的评审器并行评分，各自展示最高得分者。将 LLM Judge 和 SystemOne 都设为「停用」后，任务只请求译者接口。

SystemOne 每次 `POST /v1/systemone` 发送一份候选译文与原文，同时执行两项评审。

- **三选一得分判别**对各路分别进行四维打分，由应用计算并比较总分。
- **错译复核**显示模型估计整份译文至少有一处实质改变原意或遗漏关键信息的错误的概率。显示值低于 15% 时提示「错译迹象较弱」，达到 15% 时提示「建议复核」。

每位译者可分别设置偏直译／偏意译、偏异化／偏归化，以及通用、学术、对话、商务、文学、新闻六种风格。所有偏好均以事实忠实和目标语言可理解为前提。

| 评审维度 | 权重 |
| --- | ---: |
| 忠实性 | 50% |
| 语言表达 | 25% |
| 术语规范与一致性 | 15% |
| 文体适配 | 10% |

术语维度对全部候选统一适用或不适用；不适用时按其余权重重新归一化。总分使用未舍入值比较，同分依次比较忠实性、语言表达、术语、文体，完全相同则按候选顺序选择。

LLM Judge 返回每份候选的四项评分。应用计算总分并在评审区标出该评审器的最高分候选。 [评审提示词](docs/MULTI_JUDGE_PROMPT.md)

## 使用

在 Windows 10/11 x64 上解压 `TranslateArena-Windows-x64-Portable.zip`，双击解压目录中的 `TranslateArena.exe`。首次连线前，请在设置中填写自己的服务地址和 API Key。

在「设置」中可以随时编辑 A/B/C、LLM Judge 和 SystemOne 的 Base URL 和 API Key，停用的评审器也可以配置。已有密钥时，直接输入新 Key 即可更换，同一地址的 Key 留空会沿用已保存的值。任何修改都要通过「测试」才能点击「应用」。测试失败后可继续编辑，离开设置会丢弃尚未应用的修改。

A/B/C 和 LLM Judge 在测试时自动识别接口格式并读取服务的模型列表。服务只列出一个模型时会自动选中。需要从列表选择或填写模型 ID 时，选定后再测试一次。每张卡片的「清空」都会先请求确认，确认后清除本栏的地址、模型、当前输入和保存过的 API Key。

**SystemOne 评审 · AMD Token Factory** 默认使用 `https://developer.amd.com.cn/radeon/api/v1/systemone`，也可填写兼容 SystemOne 协议的网关地址。修改 `Clef` / `d3` 的选择后，测试通过再应用。评审器的启用开关独立生效。翻译进行中可以应用新配置，下一轮任务会读取新设置。

主页按当前设置展示「大模型评审」「Clef评审」「d3评审」卡片。单张卡片占满一行，多张卡片等宽等高并排。点击展开按钮可查看该次翻译的完整评审记录。可在候选卡片中阅读或复制对应译文。

| API 格式 | 请求路径 | Base URL 示例 |
| --- | --- | --- |
| OpenAI 格式 | `/chat/completions` | `http://127.0.0.1:11434/v1` |
| Anthropic 格式 | `/messages` | `https://gateway.example/anthropic/v1` |

Base URL 可以是服务提供的 API 前缀，也可以是完整的生成接口地址。识别过程在填写的地址上检查接口和模型列表，部分服务会收到一条短测试请求。同一轮翻译可以混用不同格式和服务地址。

输入原文并选择目标语言后，点击「开始翻译」。生成中会显示接口返回的思考或译文预览，展开阅读可同时查看这两类内容。只有完整生成的译文参加评审。

某一路失败时其他路继续运行，可用译文仍可评审。“重新生成”只替换所点的一路。启用评审时，换稿会取消正在运行的旧评审，等待新译文完成后再评审。评审失败时可通过重新生成一路译文来重试评审。取消操作会关闭网络请求。

支持复制、展开阅读、历史恢复和多选删除。预览无内容时放大按钮置灰禁用，有思考、译文或评审内容后自动启用。历史记录只在多选模式下删除；多选时标题保持“翻译记录”，入口显示“退出多选模式”。Enter 换行，Ctrl+N 新建，Esc 取消任务或关闭弹层。

原文和评审结果的正文字号为 17 像素，原文采用 1.3 倍行高。评审评分在窄栏中自动改为单列排列。评审放大窗口中的 Agent 标题和评分项与“评审结果”标题左对齐。

Agent 评审结果的组间距随预览栏高度自动分配，首组贴齐顶部、末组贴齐底部，各组之间均匀留白，完整填充结果区。主页评审栏和展开窗口均会保留足够高度，一次显示全部评分，无需在结果区内滚动。

Judge 展开窗口将思考过程与输出分区展示、独立滚动：评审中实时更新，完成后保留思考并显示结构化评审结果，恢复历史后也可查看。

## 本地运行

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

开发运行支持 `--data-dir` 指定独立数据目录。

从源码运行时，更新源码后重新启动应用即可加载最新界面。

## 数据

免安装版按程序所在的文件夹分配本机数据目录，Windows 通常位于 `%LOCALAPPDATA%\TranslateArena\Portable\<目录标识>`。解压到新文件夹后首次运行时，设置和历史从空白开始。再次打开同一份程序时会沿用这份副本的数据。公开源码运行时使用 `%LOCALAPPDATA%\TranslateArena\Source\<目录标识>`。

可以在设置中选择其他数据文件夹。启动定位文件 `data-location.json` 保存在这份副本的默认数据目录中。

SQLite 保存设置与历史。Windows DPAPI 按角色、API 格式和 Base URL 加密保存 API Key。切回已经配置过的地址时可以再次使用该地址的 Key。非 Windows 开发环境在内存保存凭据。

数据库版本为 schema 6。升级旧数据库时保留翻译偏好与主题设置，清空旧历史；升级前保存数据库快照。此后新历史正常保存与恢复。任务只记录单份译文、思考和预览，不再记录轮次或翻译模式。

## 验证与构建

```powershell
.venv\Scripts\python.exe scripts/release_privacy.py
.\build.bat -Portable
```

构建环境要求 Python 3.12 x64。`build.bat -Portable` 生成可上传到 GitHub Releases 的 `dist/TranslateArena-Windows-x64-Portable.zip`。压缩包包含 Python 和 Qt 运行时。直接运行 `build.bat` 会生成单文件 `dist/TranslateArena.exe`。

公开仓库不包含本地启动脚本和开发测试目录。构建过程保留隐私检查，以及源码和打包程序的界面启动检查。

当前实现说明见 [ARCHITECTURE.md](docs/ARCHITECTURE.md)。发布前的隐私检查与干净源码包生成方法见 [RELEASE_PRIVACY.md](docs/RELEASE_PRIVACY.md)。请只分发构建输出或经过检查的源码压缩包。
