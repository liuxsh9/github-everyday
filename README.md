# GitHub Everyday

零服务器、零日常 API 消耗的个人 GitHub 每日学习门户。通过 **GitHub Actions + GitHub Pages** 每天早上 07:00（北京时间）自动更新。

## 门户包含什么？

1. **今日雷达**：
   - 每天自动轮播 1 个 **AI 时代经典仓（10 分钟精读）**，附带 4 个架构思考题与 DeepWiki 直达。
   - **GitHub Trending** 日榜（1 天爆火）+ 周榜（持续爬坡，含 Python / Go / Rust / TS）。
   - **社区排雷源**：Hacker News 100+ 赞 GitHub 项目、Show HN 50+ 赞、Lobste.rs（自带讨论区链接，不当小白鼠）。
2. **专题雷达**（GitHub 官方 Search API，使用 Actions 内置免费 `GITHUB_TOKEN`）：
   - 近期爆火 AI Agent & Coding 工具
   - 沙箱与隔离执行（教师模型蒸馏 / Agent 运行环境）
   - AI API 网关、路由与计费管理
   - 近期高星稳步爬坡工程项目
3. **动态与周刊**：核心关注仓的最新 Releases 动态 + HelloGitHub / 阮一峰周刊 / Simon Willison 博客兜底。
4. **经典仓地图**：按主题整理的 26 个 AI Coding Agent 时代必读经典基建仓，支持本地已读打卡与 DeepWiki 一键看架构图。
5. **稍后精读 + 14 天归档**：支持浏览器本地收藏、一键复制为 Markdown 笔记，以及切换查看过去 14 天的日报快照。

---

## 3 步部署到你自己的 GitHub（零服务器）

### 第 1 步：在 GitHub 创建公开仓库并推送代码

在 GitHub 上新建一个名为 `github-everyday` 的 **Public（公开）** 仓库（公开仓库的 Actions 与 GitHub Pages 均永久免费，且本仓库不含任何私密 Key）。

```bash
cd github-everyday
git init -b main
git add .
git commit -m "init: github-everyday portal"
git remote add origin https://github.com/<你的用户名>/github-everyday.git
git push -u origin main
```

### 第 2 步：等待首次 Action 构建完成

推送后，进入仓库的 **Actions** 页面，等待 `Daily GitHub Everyday Build` 跑完（约 20~30 秒），它会自动创建并推送 `gh-pages` 分支。

> 如果未自动触发，可在 **Actions -> Daily GitHub Everyday Build** 页面点一次 **Run workflow**。

### 第 3 步：开启 GitHub Pages

1. 进入仓库 **Settings -> Pages**；
2. **Build and deployment -> Source** 选择 **Deploy from a branch**；
3. **Branch** 选择 **`gh-pages`**、目录选 **`/ (root)`**，点击 **Save**。

等 1 分钟，打开 `https://<你的用户名>.github.io/github-everyday/` 即可使用！此后每天早上 7:00 自动刷新。

---

## 日常如何自定义？

直接在 GitHub 网页上打开并编辑 [`config.yml`](./config.yml)，提交到 `main` 后会自动触发重建并更新网页：

- 想盯新的沙箱/网关项目？加到 `watch_releases`；
- 想换专题关键词或 Star 门槛？改 `radar_queries`；
- 想加自己收藏的经典仓？加到 `classic_map`。

## 本地预览（可选）

```bash
pip install -r requirements.txt
python3 build.py
# 如果本地有 GITHUB_TOKEN，可加上以避免 GitHub Search API 匿名限流：
# GITHUB_TOKEN=ghp_xxx python3 build.py
# 生成的静态页面在 dist/index.html，直接浏览器打开或启本地静态服务：
python3 -m http.server -d dist 8080
```
