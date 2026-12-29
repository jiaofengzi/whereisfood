# WhereIsFood 类大众点评站点 REST API 规范

启动本地站点后（默认 `http://127.0.0.1:8765`），提供以下接口：

## `GET /api/health`
返回服务健康状态及本地点评库统计信息（餐厅数、点评数、覆盖城市与菜系）。

## `GET /api/search`
按地理位置、食物筛选条件与出行方式搜索并排序周边高分餐厅。

常用查询参数：
- `location` 或 `lat` & `lng`：基准位置
- `radius_m`：搜索半径（米，默认 `3000`）
- `travel_mode`：`walking` | `cycling` | `driving` | `transit`
- `cuisine` / `keyword` / `min_rating` / `max_price` / `min_price`
- `spicy` / `dietary`（逗号分隔） / `scene` / `max_duration_min` / `open_now`
- `sort_by`：`ai` | `rating` | `duration` | `distance` | `price_asc` | `price_desc`
- `use_live`：`true` | `false`（是否同时联网融合高德/OSM实时 POI）

## `GET /api/restaurants/{id}`
获取单个餐厅的完整点评信息（含口味/环境/服务分、招牌菜、最新食客点评列表）。

## `POST /api/restaurants/{id}/reviews`
提交一条新点评并实时更新该餐厅的综合评分与点评总数。

请求体 JSON：
```json
{
  "author": "食客昵称",
  "rating": 4.8,
  "taste": 4.9,
  "environment": 4.7,
  "service": 4.8,
  "comment": "味道非常正宗，推荐红烧肉！"
}
```
