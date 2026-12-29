# WhereIsFood 首次环境配置引导（给 AI 教用户使用）

在首次安装会话中完成以下配置，而不是等用户第一次请求找餐厅才处理。`doctor` 会识别部分缺项，但下面的登录与实际连通性须另行验证。

---

## 1. 申请并配置高德地图 Web 服务 Key（必需）

向用户说明以下 4 步：
1. 打开高德开放平台：`https://lbs.amap.com/`，登录并完成个人实名认证（免费）；
2. 进入「控制台」→「应用管理」→「我的应用」→ 点击「创建新应用」；
3. 在该应用下点击「添加 Key」，服务平台务必勾选 **「Web服务」**（不要选 Web端 JS API）；
4. 引导用户用安全方式将 Key 写入 `~/.whereisfood/.env`（或 `WHEREISFOOD_HOME` 指定的目录），配置 `AMAP_API_KEY=...`，文件权限为 `600`。保留已有配置项，不将 Key 写入 Git、公开日志或普通聊天。

---

## 2. 安装并连接 OpenCLI 浏览器扩展（必需）

1. `setup.sh` 会尝试安装 `@jackwener/opencli` 并应用兼容补丁；
2. 引导用户从 `https://github.com/jackwener/opencli/releases` 下载最新版 **Browser Bridge** Chrome 扩展并解压；
3. 在专用的自动化 Chrome 浏览器中打开 `chrome://extensions/` → 开启右上角「开发者模式」→ 点击「加载已解压的扩展程序」→ 选中解压后的扩展目录；
4. 运行 `opencli doctor`，确认 `"extensionConnected": true`。

---

## 3. 登录大众点评与小红书（必需）

在装好 OpenCLI 扩展的那个自动化浏览器里：
1. 打开 `https://www.dianping.com` 完成登录（确认能正常使用搜索）；
2. 打开 `https://www.xiaohongshu.com` 完成登录（确保能正常使用搜索与点点 AI 问答）。

---

## 4. 验证全部就绪

```bash
python3 <skill_dir>/scripts/find_food.py doctor
```
检查 `amap_configured`、`opencli_bridge_connected` 和兼容补丁状态。使用不涉及用户常住位置的公共地标做一次最小高德只读请求，确认 Key 实际可用；在 OpenCLI 连接的浏览器确认大众点评已登录且小红书点点入口可用。必要时进行最小只读验证；不要把配置存在、浏览器扩展已连上或补丁标记当作登录成功。

继续按 Skill 第 2 步完成个人画像，再运行 `doctor`。若状态仍为 `needs_setup`，说明具体缺项并解决（用户明确拒绝保存常驻位置的情况除外，仍需在首次搜索时提供位置）；用户明确未完成授权或登录时，不要声称已初始化。
