"""JobFinder v3 —— 博后、兼职与其他工作搜索和跟踪。

架构要点：
- 浏览器端：Chrome 扩展（chrome_extension/）运行在你自己的 Chrome 里，
  复用你的登录态和网络代理，遇到验证码由你手动完成。
- 服务端：本地 FastAPI 服务（127.0.0.1），负责任务队列、限速、解析、
  分类、PI 识别与画像（OpenAlex / ORCID 公开 API）。
"""

VERSION = "3.2.0"
