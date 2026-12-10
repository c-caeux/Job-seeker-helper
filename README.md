# 精准就业辅助系统 · Job Seeker Helper

> 基于 DeepSeek 大模型的 AI 就业助手：职业规划、简历优化、岗位匹配、面试辅导。
> 一套后端同时驱动 **网页版（手机 / 电脑自适应）** 与 **桌面端（PyQt5）**。

<!-- 部署完成后把下面的占位链接换成真实地址 -->
**在线体验**：[待部署后填写](https://github.com/c-caeux/Job-seeker-helper)

---

## 功能

| 模块 | 说明 |
|---|---|
| 🤖 AI 就业助手 | 多轮对话，SSE 流式输出，参考用户画像给出针对性建议 |
| 📋 个性化职业规划 | 按专业 / 技能 / 求职意向生成短、中、长期路径与推荐岗位方向 |
| 📝 简历优化 | 指出缺失关键词、格式问题，给出「职责 + 成果 + 数据」的改写建议 |
| 🎯 岗位匹配分析 | 简历 × JD 对比，输出匹配项、缺失项与提升方案 |
| 📜 历史记录 | 每次 AI 生成结果落库，可回看、删除、清空 |
| ⚙️ 数据管理 | 资料一键保存 / 一键清空 |
| 🛡️ 管理员后台 | 用户列表、资料与对话查看、重置密码、清空数据、删除账号 |
| 📱 多端适配 | 手机底部导航 + 桌面顶部标签页；可安装为 PWA |

## 界面

> 截图为界面示意，内容为示例数据。

| 手机端 | 桌面端 |
|---|---|
| ![登录](docs/screenshots/mobile-auth.png) | ![助手](docs/screenshots/desktop-agent.png) |
| ![助手](docs/screenshots/mobile-agent.png) | ![职业规划](docs/screenshots/desktop-career.png) |
| ![岗位匹配](docs/screenshots/mobile-match.png) | ![管理员后台](docs/screenshots/desktop-admin.png) |
| ![历史记录](docs/screenshots/mobile-history.png) | |

更多截图见 [`docs/screenshots/`](docs/screenshots/)。

## 技术栈

- **后端**：Python 3.11 · Flask 3 · Gunicorn（gthread worker，适配 SSE 长连接）
- **AI**：DeepSeek Chat API（OpenAI 兼容 SDK），SSE 流式响应
- **数据层**：可插拔 Store —— `json` / `sqlite`（WAL）/ `remote_api`，改一行配置切换，业务代码零改动
- **前端**：单文件原生 HTML + CSS + JS，无框架、无构建步骤、无 CDN 依赖（国内网络直连）
- **桌面端**：PyQt5
- **部署**：Dockerfile（Zeabur / Render / Koyeb / Fly.io 通用）+ GitHub Actions CI

## 安全设计

| 项 | 做法 |
|---|---|
| 密钥管理 | 仓库内只有 `config.example.json` / `.env.example`；API Key、管理员口令、会话密钥、数据接口 token 全部走环境变量 |
| 密码存储 | `werkzeug` scrypt 加盐哈希，不存明文 |
| 会话 | Cookie `HttpOnly` + `SameSite=Lax`，HTTPS 环境可开 `Secure`，有效期 30 天 |
| CSRF | 写操作校验 `Origin` / `Referer` 同源，跨站直接 403 |
| 限流 | 登录注册每 IP 30 次/分钟；AI 接口每用户 12 次/分钟 |
| 输入约束 | 单条消息 ≤ 2000 字，简历 / JD ≤ 8000 字，请求体 ≤ 1 MB |
| 数据隔离 | 所有业务接口强制登录鉴权，查询全部带 `user_id` 过滤 |

## 目录结构

```
.
├── webapp/
│   ├── app.py                  # Flask 路由、鉴权、限流、CSRF、AI 调用
│   ├── db.py                   # 数据层：JsonStore / SqliteStore / RemoteApiStore
│   ├── config.example.json     # 配置模板（真实配置见 .env / 环境变量）
│   ├── .env.example            # 环境变量模板
│   ├── requirements.txt
│   ├── templates/index.html    # 单页前端（响应式 + PWA）
│   ├── static/                 # 图标、manifest、service worker
│   ├── test_sqlite_store.py    # 数据层自测（含 8 线程并发写）
│   └── test_sqlite_http.py     # HTTP 端到端测试（不调用收费接口）
├── desktop/test4.py            # PyQt5 桌面端
├── docs/screenshots/           # 界面截图
├── Dockerfile / Procfile       # 部署
└── .github/workflows/ci.yml    # CI：语法检查 + 数据层自测 + 端到端测试
```

## 本地运行

```bash
# 1. 安装依赖
pip install -r webapp/requirements.txt

# 2. 配置密钥（二选一）
cp webapp/.env.example webapp/.env     # 然后填入 DEEPSEEK_API_KEY
# 或：cp webapp/config.example.json webapp/config.json 后填写

# 3. 启动（默认 http://localhost:8686）
cd webapp && python app.py
```

桌面端：`pip install PyQt5 openai httpx` 后，把 `config.json` 放在 `desktop/` 下，运行 `python desktop/test4.py`。

## 部署

仓库自带 `Dockerfile`，任何支持 Docker 的平台都能直接部署。

**环境变量（必填 / 建议）**

| 变量 | 必填 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | ✅ | DeepSeek API Key |
| `SESSION_SECRET` | 建议 | 会话签名密钥，不设则容器重建后全员登出 |
| `DB_SQLITE_PATH` | 建议 | 指向持久化卷，例如 `/data/career_assistant.db` |
| `ADMIN_PASSWORD_HASH` | 可选 | 管理员口令哈希（优于明文 `ADMIN_PASSWORD`） |
| `SESSION_COOKIE_SECURE` | 可选 | HTTPS 环境设为 `1` |

**数据持久化**：容器文件系统是临时的，重新部署会清空 SQLite 文件。
请在平台给服务挂一个持久化卷（如 Zeabur 的 Storage → Volume，挂载路径 `/data`），
并设置 `DB_SQLITE_PATH=/data/career_assistant.db`。

**Zeabur**：新建项目 → 从 GitHub 导入本仓库 → 平台自动识别 Dockerfile →
在 Variables 里填环境变量 → 在 Storage 里挂卷 → 绑定域名。

**Render**：New → Web Service → 选本仓库 → 选 Docker → 填环境变量 →
免费实例 15 分钟无流量会休眠，且不支持持久盘，长期留存数据建议用外部 Postgres。

## 测试

```bash
python webapp/test_sqlite_store.py          # 数据层自测
# 端到端测试需要先起服务
PORT=8691 DB_MODE=sqlite DB_SQLITE_PATH=/tmp/e2e.db ADMIN_PASSWORD=xxx python webapp/app.py &
TEST_BASE=http://127.0.0.1:8691 TEST_ADMIN_PWD=xxx TEST_DB_FILE=/tmp/e2e.db \
  python webapp/test_sqlite_http.py
```

CI 在每次 push / PR 时自动跑语法检查、数据层自测和端到端测试。

## 后续计划

- [ ] 职业规划 / 简历优化 / 岗位匹配改为流式输出
- [ ] 岗位匹配返回结构化 JSON，前端做匹配度可视化
- [ ] 生成结果导出 Markdown / PDF
- [ ] 用户反馈（有用 / 无用）与使用数据看板
- [ ] 接入外部 Postgres，支持多实例横向扩容

## License

[MIT](LICENSE)
