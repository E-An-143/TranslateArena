# 发布前隐私检查

公开源码包采用明确的文件清单，只收录程序源码、界面、必要资源、构建脚本和当前说明。

数据库及其 WAL/SHM 文件、加密 API 凭据、日志、旧版备份、数据目录定位文件、缓存、本地启动脚本 `start.bat`、测试目录、测试截图和报告、虚拟环境、环境变量文件，以及旧 Git 历史均不包含在包中。

## 检查与打包

在项目目录运行：

```powershell
python scripts/release_privacy.py
python scripts/release_privacy.py --source-zip releases/TranslateArena-source.zip
```

脚本检查常见密钥格式、本机用户目录和当前账户名；发现可疑内容、意外资源或符号链接时停止。检查结果只报告文件名和类别，不打印匹配内容。源码包附带重新计算的 SHA-256 校验清单。

`build.bat -Portable` 会执行隐私检查、验证源码与打包后的界面，并将 Release 压缩包写到 `dist/TranslateArena-Windows-x64-Portable.zip`。将这个 ZIP 作为 GitHub Releases 的附件上传。源码目录的 `.gitignore` 已排除 `dist/` 和本地构建文件。

## 首次运行

解压到新文件夹后首次运行时，请自行填写 API Key。历史记录从空白开始。每份副本按程序所在的文件夹分配独立的本机应用数据目录。

本机清理不会撤销服务商后台的 API Key，也不会删除已上传到服务商或已发布到其他位置的副本。需要停用 Key 时，应在服务商后台撤销。

该检查属于发布前防误带检查，不能代替所有形式的人工隐私审查。
