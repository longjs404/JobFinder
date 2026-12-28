# JobFinder 4.0 · 求职与 LinkHub 工作台

JobFinder 使用 Dart 提供博后、高校教职、其他工作与副业三个入口，集中管理职位、研究团队和跟进任务。LinkHub 在同一个本机服务中连接 ReviewMe、ResearchNote、LitDesk、HydroSpeak、InterviewMate 和 JobFinder。工作台显示 ReviewMe 的短期、中期、长期目标。

[跨阶段科研、移动配对、本地模型、签名与换机](docs/科研工作台.md)

## 快速开始

- Windows 便携版可在 JobFinder 目录双击 JobFinder.exe 或 启动.bat，或从相邻的 LinkHub 目录打开 LinkHub.cmd。请先解压全部文件。
- Windows 上从源码构建新版检索，请先安装 Dart 3.14 并在 PowerShell 运行 ./dart/build.ps1。内置采集、经典界面和 LinkHub 服务从源码运行需要 Python 3.11 或更高版本。先在独立环境执行 python -m pip install -r requirements.txt，再运行 python run.py --linkhub。仅需后台服务时使用 python run.py --no-browser。
- 默认访问 [求职界面](http://127.0.0.1:8766/) 和 [LinkHub](http://127.0.0.1:8766/linkhub)。采集需要登录的内容时请阅读[求职说明](使用说明.md)，并在本机浏览器加载 chrome_extension。
- [本地与 OSS 加密备份、换机恢复、本机模型](docs/LinkHub-迁移.md) · [工作台与同步配置](docs/LinkHub.md) · [联动约定](docs/LINKAGE.md)

## Windows 桌面后台运行

将五个便携版放在 JobFinder 的同级目录，目录名采用 ReviewMe-2.1.1-portable 这样的格式。首次准备好 JobFinder 的 .venv 后，双击“全部后台运行.bat”。它跳过已经打开的程序，选择各自版本号最高的便携版，在本机后台启动求职服务。运行日志在 data/launcher.log。只在你信任的目录使用此入口。

各应用可以最小化到后台。支持托盘的版本点关闭可隐藏窗口，单击托盘图标恢复，右键选择退出。浏览器关闭后求职服务继续运行，重新双击“启动.bat”可打开界面。启动器不会设置开机自启。不同日期、目标或内容的跟进会作为新消息发送，完全相同的重复点击只投递一次。
