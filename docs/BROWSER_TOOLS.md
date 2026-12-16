# 本地 HTML 预览

从 v0.6.43 起，Trina 用一个 `browser` 工具预览项目中的静态页面。它适合检查页面标题、可见文字和指定视口里的排版。每次调用使用新的离线 Chromium 上下文，结束时关闭浏览器。

## 快速试用

在项目根目录保存一个 UTF-8 文件 `index.html`。

```html
<!doctype html>
<meta charset="utf-8">
<title>本地预览</title>
<style>body { font: 20px system-ui; margin: 32px; color: #19324f }</style>
<h1>订单概览</h1>
<p>本周完成 12 笔订单</p>
```

在控制台输入“预览 index.html，检查 390 × 844 下的标题并截图”。也可以直接调用命令行工具。

```bash
python -m trina tool browser --params '{"action":"preview","path":"index.html","width":390,"height":844}'
```

| action | 返回内容 |
|---|---|
| `snapshot` | 页面标题和最多 6000 个 UTF-16 代码单元的可见文本，超长时设置 `truncated` |
| `screenshot` | 页面标题和视口 PNG 的绝对路径 `data.screenshot` |
| `preview` | 在同一次渲染中返回文本和截图 |

`path` 必须指向当前项目内的 `.html` 或 `.htm` 文件，文件上限 1 MiB。宽高默认为 1280 × 800，各自可取 240 至 2560 的整数。PNG 保存在本次运行目录中，使用独立文件名。

## 安装与边界

需要 Node.js、可在 PATH 上找到的 npm 全局 Playwright 或 @playwright/cli，以及匹配版本的 Chromium。使用 npm 全局 Playwright 时可以运行以下命令。

```bash
npm install -g playwright
playwright install chromium
```

工具不会自动安装依赖。缺少运行环境会返回错误。`browser.enabled=false` 或 `scope.trust_mode=restricted` 时禁止启动，单次渲染受 `browser.command_timeout` 和任务预算约束。

文档由驱动在内存中提供，网络请求被阻止。页面脚本、外部样式、相对路径资源和远程地址均不可用。请使用内联 CSS、内嵌图片与字体。动态应用需要先导出自包含 HTML。

## 挂载与迁移

- Web 或前端预览需求可触发挂载。普通代码任务不携带 `browser`，对话每轮重新判断，恢复会话后也按新请求判断。
- `python -m trina tools --all` 显示完整注册表。`python -m trina tools --route web` 显示该路由的工具列表。
- 旧版独立的 `browser_*` 和依赖持久会话的 `api_recon_runtime` 已移除。旧脚本中的会话 ID、交互步骤和存储记录不会迁移。检查历史页面时请使用已有工件。
- 本地预览只支持表内三个动作。旧版页面导航、表单交互和运行时采集没有对应动作。

## 验证

```bash
python -m unittest tests.test_browser tests.test_binary tests.test_tool_profile tests.test_tool_catalog
```

在装有 Chromium 的环境中，还可以运行上面的示例，核对可见文字、PNG 实际尺寸及 `audit` 字段给出的日志。
