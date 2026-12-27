# Windows 应用图标

六个 SVG 是同一套图标的源文件，只有本目录负责制作和维护。使用 Windows PowerShell 在此目录运行 `.\Build.ps1` 即可生成多分辨率 ICO、各尺寸 PNG 和预览图，无需安装字体或第三方包。

| 应用 | 颜色和图形 |
| --- | --- |
| ReviewMe | 青绿，进度环和对勾 |
| ResearchNote | 蓝色，笔记与笔 |
| LitDesk | 紫色，打开的书 |
| HydroSpeak | 青蓝，水滴与声波 |
| InterviewMate | 玫红，对话与声波 |
| JobFinder | 橙色，公文包与放大镜 |

桌面快捷方式的图标可选同名 ICO。Flutter 项目构建时的 Windows 资源文件为 `app/windows/runner/resources/app_icon.ico`。JobFinder 的浏览器图标使用 JobFinder-32.png，扩展图标使用 16、48 和 128 像素的 PNG。

生成时保留透明像素。尺寸包括 16、20、24、32、40、48、64、96、128 和 256 像素。