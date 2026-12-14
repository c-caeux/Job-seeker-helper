# 精准就业辅助系统 · Job Seeker Helper

AI 就业助手：职业规划、简历优化、岗位匹配、面试对话。
Flask + 原生前端，手机 / 电脑自适应；另有 PyQt5 桌面端。

**在线体验**：https://career-assistant-34301.app.workbuddy.host/?sharecode=HXOJWPL7UL

## 功能

- **AI 就业助手**：多轮对话，流式输出，结合个人资料给建议
- **职业规划**：按专业 / 技能 / 求职意向生成短中长期路径与推荐岗位方向
- **简历优化**：指出缺失关键词与格式问题，给出「职责 + 成果 + 数据」改写建议
- **岗位匹配**：简历 × JD 对比，输出匹配项、缺失项与提升方案
- **数据管理**：历史记录回看、资料一键保存 / 清空、管理员后台
- **多端**：手机底部导航 + 桌面标签页，可安装为 PWA

## 用法

### 环境变量

复制 `webapp/.env.example` 为 `webapp/.env`，或在部署平台逐项注入：

| 变量 | 必填 | 说明 |
|---|---|---|
| `SESSION_SECRET` | 建议 | 会话签名密钥，不设则容器重建后全员登出 |
| `DB_SQLITE_PATH` | 建议 | 指向持久化卷，如 `/data/career_assistant.db` |
| `ADMIN_PASSWORD_HASH` | 可选 | 管理员口令哈希（优于明文 `ADMIN_PASSWORD`） |
| `SESSION_COOKIE_SECURE` | 可选 | HTTPS 环境设为 `1` |

### 本地运行

```bash
pip install -r webapp/requirements.txt
cp webapp/.env.example webapp/.env     # 填 SESSION_SECRET
cd webapp && python app.py             # http://localhost:8686
```

### 部署

仓库自带 `Dockerfile` 与 `Procfile`，支持任何能跑 Python HTTP 服务的平台。
数据层默认 SQLite，容器文件系统是临时的——**重新部署会清空数据**，请挂持久化卷并把
`DB_SQLITE_PATH` 指过去。

### 测试

```bash
python webapp/test_sqlite_store.py                    # 数据层自测
PORT=8691 DB_MODE=sqlite DB_SQLITE_PATH=/tmp/e2e.db python webapp/app.py &
TEST_BASE=http://127.0.0.1:8691 TEST_DB_FILE=/tmp/e2e.db python webapp/test_sqlite_http.py
```

## 说明

AI 能力由**浏览器端**调用云端大模型（免密钥），生成结果再回传后端落库，因此服务端不需要任何
大模型 API Key。该通道校验请求来源，**只在 WorkBuddy 发布的正式域名下可用**；页面仅开放
「Hy4 flash（免费）」与「DeepSeek V4.1 Flash」两个模型，**访客无需登录**即可使用（额度由应用
所有者承担）。

> 访问链接**必须保留 `?sharecode=` 参数**。把查询参数截掉、只留域名会返回「链接不完整」，
> 不是服务故障。

技术栈：Flask 3 · SQLite（可切 `json` / `remote_api`）· 原生 HTML/CSS/JS · Gunicorn · PyQt5 桌面端

## 素材署名

助手形象「大肥鱼」为社区二创形象，非官方物料：

- 角色原型「溟月」：**上善无形**，[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)（署名 · 非商用 · 相同方式共享）
- 女仆装设计：**ZipZipPipe**（禁止商用）
- 素材整理：**梗鲸社区** <https://aigengtu.com/>

本项目为非营利作品，遵循上述非商用条款；商用请联系原作者。

## License

[MIT](LICENSE)
