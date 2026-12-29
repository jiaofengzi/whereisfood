# WhereIsFood 首次环境配置引导（给 AI 教用户使用）

当 `whereisfood doctor` 返回 `status: "needs_setup"` 时，按缺失项逐条教用户完成配置：

---

## 1. 申请并配置高德地图 Web 服务 Key（必需）

向用户说明以下 4 步：
1. 打开高德开放平台：`https://lbs.amap.com/`，登录并完成个人实名认证（免费）；
2. 进入「控制台」→「应用管理」→「我的应用」→ 点击「创建新应用」；
3. 在该应用下点击「添加 Key」，服务平台务必勾选 **「Web服务」**（不要选 Web端 JS API）；
4. 复制生成的 Key，让用户发给你，你帮他写入本地安全配置（不入 Git）：
   ```bash
   mkdir -p ~/.whereisfood && printf 'AMAP_API_KEY=%s\n' "<用户提供的Key>" > ~/.whereisfood/.env && chmod 600 ~/.whereisfood/.env
   ```

---

## 2. 安装并连接 OpenCLI 浏览器扩展（必需）

1. `setup.sh` 会自动安装 `@jackwener/opencli` 并打好小红书点点 `ask.js` 补丁；
2. 引导用户从 `https://github.com/jackwener/opencli/releases` 下载最新版 **Browser Bridge** Chrome 扩展并解压；
3. 在专用的自动化 Chrome 浏览器中打开 `chrome://extensions/` → 开启右上角「开发者模式」→ 点击「加载已解压的扩展程序」→ 选中解压后的扩展目录；
4. 运行 `opencli doctor`，确认 `"extensionConnected": true`。

---

## 3. 登录大众点评与小红书（必需）

在装好 OpenCLI 扩展的那个自动化浏览器里：
1. 打开 `https://www.dianping.com` 完成登录（拿到有效 `dper` cookie）；
2. 打开 `https://www.xiaohongshu.com` 完成登录（确保能正常使用搜索与点点 AI 问答）。

---

## 4. 验证全部就绪

```bash
python3 .agents/skills/whereisfood/scripts/find_food.py doctor
```
看到 `"amap_configured": true`、`"opencli_bridge_connected": true`、`"opencli_xhs_ask_patched": true` 即表示最优环境完全就绪！
