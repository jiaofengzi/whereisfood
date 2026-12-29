<img src="assets/icon.svg" width="64" height="64" alt="">

# WhereIsFood

基于 **高德地图 API × OpenCLI（大众点评 + 小红书点点）× Google A2UI v1.0** 的 AI 附近高分美食推荐工具与标准 **Agent Skill**。

## 核心特性

1. **三阶段满血数据链路**
   - **高德 POI 2.0 + 实时算路**：按精确坐标/小区圈定周边餐厅，获取 1+2 高清实拍美食图，并计算步行/骑行/驾车/公交地铁真实到店耗时。
   - **OpenCLI 大众点评**：反查每家候选店的真实星级、评价数、人均消费、榜单与主页链接。
   - **OpenCLI 小红书点点 AI**（内置 `ask.js` 自动兼容补丁）：自动聚合 30～80 篇站内真实笔记，提炼单行精炼的「必点招牌」「避雷提醒」「注意事项」。
2. **本地用户画像数据库（SQLite）**
   - `~/.whereisfood/dianping.db` 自动保存用户常驻位置、默认交通方式、可接受通勤时间、口味/忌口、预算与输出偏好；
   - Skill 初始化时由 AI 优先根据记忆自动填写，缺失项再向用户确认。
3. **Google A2UI v1.0 一源双态输出**
   - 默认产出 **紧凑小红书手账风**（`--theme journal`，另可选日系杂志风 `--theme editorial`）：
     - **2x 高清纯图 PNG**（手机竖版 780px，1+2 拍立得居中实拍图，单行不换行、两列像素对齐，适合直接发微信）；
     - **自包含可交互 HTML**（内置零依赖 A2UI Web Renderer，支持高德一键导航、大众点评主页跳转、展开点点原文）；
     - **标准 A2UI JSONL**（可对接任意支持 A2UI 协议的客户端）。
4. **一键安装 & 自动环境同步**
   - 安装 Skill 后首次运行自动初始化 `~/.whereisfood/venv`、同步数据库、安装 `@jackwener/opencli` 并打好点点补丁。

## 快速开始

### 1. 一键安装 Skill（自动同步环境）

```bash
# 安装到 Antigravity 全局 Skills (~/.gemini/config/skills/whereisfood)
bash install.sh antigravity

# 或同时安装到 Antigravity 与 Claude Code
bash install.sh all
```

### 2. 环境体检与用户画像

```bash
# 检查高德 Key、OpenCLI 浏览器桥接、点点补丁与用户画像状态
python3 .agents/skills/whereisfood/scripts/find_food.py doctor

# 初始化/更新个人画像（之后寻店无需重复输入位置和出行方式）
python3 .agents/skills/whereisfood/scripts/find_food.py profile set \
  --city "杭州" --location "西湖文化广场" --mode driving --max-duration 15
```

### 3. 一句话寻店（默认 3 家 + 1+2 实拍图 + 点点总结 + 手账风 PNG/HTML）

```bash
python3 .agents/skills/whereisfood/scripts/find_food.py --keyword "烧鸟"
```
