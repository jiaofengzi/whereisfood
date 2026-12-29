---
name: whereisfood
description: >-
  Use this skill when the user wants nearby high-rated restaurant recommendations
  based on location, dining preferences, and travel time (walking, cycling,
  driving, or public transit), combining Amap real-time routing & HD food photos,
  Dianping ratings via OpenCLI, and Xiaohongshu 点点 AI summaries rendered as
  A2UI Xiaohongshu-journal PNG cards and interactive HTML pages.
---

# WhereIsFood — 附近高分美食推荐 Skill

本 Skill 锚定最优数据链路：**高德 Web 服务 API（精确坐标 + 实时路况耗时 + 兜底实景图）× OpenCLI 大众点评（真实星级/评价数/人均/榜单 + 优先提取食客实拍实物图）× OpenCLI 小红书点点（AI 汇总必点招牌与避雷点）**，最终通过 **Google A2UI v1.0** 渲染为紧凑小红书手账风的 **2x 高清纯图 PNG** 与 **可交互 HTML**。

---

## 执行流程

### 第 1 步：检查最优运行环境（缺项先引导配置，不做残缺降级）

运行环境自检（首次运行会自动静默初始化 `~/.whereisfood/venv`、同步包、安装 `@jackwener/opencli` 并打好点点 `ask.js` 与大众点评实物图 `shop.js` 补丁）：

```bash
python3 <skill_dir>/scripts/find_food.py doctor
```

如果返回 `status: "needs_setup"`，查看 `missing` 字段：
- 缺少 **高德 Web 服务 Key**、**OpenCLI 浏览器扩展连接**、或后续执行时提示 **大众点评/小红书未登录** → 立刻阅读 [setup_guide.md](./references/setup_guide.md)，**手把手教用户完成注册、填 Key、装扩展与登录**，直到 `doctor` 关键环境项就绪。

---

### 第 2 步：初始化并维护本地用户画像（优先用 AI 记忆自动填）

`doctor` 输出中包含本地数据库里的 `profile`（`~/.whereisfood/dianping.db` 的 `user_profile` 表）。

- 若 `profile.initialized` 为 `false`：
  1. **先根据你对用户的已有记忆**，自动填写已知的常驻城市、常驻位置/小区、常用出门交通方式、可接受通勤分钟数、口味/辣度喜好、饮食忌口、常见预算和输出偏好，并写入本地库：
     ```bash
     python3 <skill_dir>/scripts/find_food.py profile set \
       --city "杭州" --location "西湖文化广场" --mode driving --max-duration 15 \
       --likes "日料,烧鸟,本帮菜" --spicy mild --max-price 150
     ```
  2. **只有记忆里确实缺失的关键信息**（例如完全不知道用户常驻位置或常用交通方式），才简短向用户询问并补充保存。
- 后续对话中，如果用户提到新的长期偏好（如“我不吃香菜”、“平时喜欢骑车出门”、“以后直接给我纯图”），顺手用 `profile set` 更新到本地库。

---

### 第 3 步：直接查询并生成结果（默认满血：3 家 + 大众点评实物图优先 + 点点总结）

`find` 命令**默认**已开启：
- 返回 **3 家店**（每家优先抓取 **大众点评食客实拍实物图**，自动过滤头像/logo/团购海报/广告推荐图，不足 3 张时用高德实景图补齐）
- 自动开启 **小红书点点 AI 总结**（拉取原始口碑全文并写入 `a2ui.jsonl`）
- 自动读取本地用户画像中的默认位置、城市、交通方式、通勤上限、预算与忌口
- 默认导出 **A2UI bundle**（`a2ui.jsonl` + 可交互 `.html` + 2x 高清 `.png`，默认 `journal` 紧凑手账风）

**只需传入本次用户明确提到的增量条件**（不要重复传默认参数，支持 `--keyword` 或直接传位置关键词）：

```bash
# 示例 1：用户只说“想吃日式烧鸟”（位置/交通方式自动读本地画像）
python3 <skill_dir>/scripts/find_food.py --keyword "烧鸟"
# 或简写：python3 <skill_dir>/scripts/find_food.py find "烧鸟"

# 示例 2：用户指定了新地点/出行方式/时间/数量
python3 <skill_dir>/scripts/find_food.py \
  --location "静安寺" --city "上海" --keyword "本帮菜" \
  --mode walking --max-duration 15 --limit 4
```

**参数提取要点**：
- 细分品类（如烧鸟、火锅、拉面、牛排、粤式早茶）优先用 `--keyword`，不要用过严的 `--cuisine`；
- 仅在用户明确要求修改数量、关闭点点、或切换风格时才加覆盖参数（`--limit 4`、`--no-xhs`、`--theme editorial`）。

---

### 第 4 步：从点点原始文本精修文案并重渲染（必做！）

脚本自动规则解析点点长文时可能出现语病、冗长或重点不够突出。**在把 PNG/HTML 交付给用户前，必须完成一次文案精修**：

1. 读取上一步生成的 `files.a2ui_jsonl`（第 2 行 `updateDataModel.value.shops` 中每家店的 `diandian_raw` 原始文本及当前 `must_try` / `avoid` / `tips`）。
2. **由你根据 `diandian_raw` 原始文本进行适当缩略与提炼**，为每家店填写**语义完整、通顺自然、美观匀称**的卡片文案：
   - **`must_try`（必点招牌，3～4 项）**：`name` 为简洁菜名，`desc` 为 **8～18 字完整短句**（说清口感/特色，例如 `"果木慢熏入味，肉质软嫩多汁"`）；
   - **`avoid`（避雷提醒，1～2 项）**：`name` 为菜品或槽点关键词，`desc` 为 **8～18 字完整短句**（说清具体原因，绝不留半截话）；
   - **`tips`（注意事项，1～2 项）**：提炼预约、等位、库存、停车、环境等实用信息，同样保持完整通顺。
   - **严禁出现半句截断**（如“带来的淡淡果木”“提到服务员挤酱时”），也不要生硬堆砌省略号。
3. 将精修结果写成一个临时 JSON 文件（例如 `/tmp/copy_override.json`）：
   ```json
   {
     "shops": [
       {
         "rank": 1,
         "must_try": [
           {"name": "果木烟熏牛胸肉", "desc": "招牌必点，果木慢熏软嫩多汁"}
         ],
         "avoid": [
           {"name": "部分菜品偏甜腻", "desc": "BBQ酱偏甜，多人分享更合适"}
         ],
         "tips": [
           {"name": "提前确认库存", "desc": "低温慢熏耗时，晚间热门肉品易售罄"}
         ]
       }
     ]
   }
   ```
4. 调用 `render` 命令**秒级重渲染**（不重新请求外部 API，直接覆盖更新 `.a2ui.jsonl`、`.html` 和 2x 高清 `.png`）：
   ```bash
   python3 <skill_dir>/scripts/find_food.py render "<files.a2ui_jsonl>" --copy-json /tmp/copy_override.json
   ```

---

### 第 5 步：智能决定交付形态（纯图 PNG vs 可交互 HTML）

脚本执行完成后会返回 JSON，其中 `files.png` 是 2x 高清纯图，`files.html` 是可交互网页（含高德一键导航、大众点评主页、展开点点全文）。

**由你根据当前使用场景与用户习惯自行判断呈现方式**：
1. 若 `profile.preferred_output` 已设明确偏好（`png` / `html` / `both`），直接遵从；
2. 若为 `auto`，结合用户当前使用环境判断：
   - 手机端对话 / 需要保存转发给朋友或微信群 / 快速看图做决定 → **直接展示纯图 PNG**（用 Markdown 图片语法引用绝对路径）；
   - 桌面端浏览器/IDE 内浏览 / 用户需要点击跳转高德导航、大众点评主页或展开点点完整原文 → **提供可交互 HTML 链接**（或图文一起给）；
   - 若确实无法从上下文判断用户的偏好 → **简短询问用户更想要纯图还是可交互网页**，并把结果记入 `profile set --output <png|html|both>`。
3. 交付图片或网页后，只补 **2～3 句极简选店结论**，不要把卡片内容再大段复述一遍。
