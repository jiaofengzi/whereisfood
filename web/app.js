const state = {
  travel_mode: "walking",
  lat: null,
  lng: null,
};

const MODE_LABELS = {
  walking: "步行",
  cycling: "骑行",
  driving: "驾车",
  transit: "公交/地铁",
};

function fmtDist(m) {
  return m < 1000 ? `${m}m` : `${(m / 1000).toFixed(2)}km`;
}

function getSelectedDietary() {
  return Array.from(document.querySelectorAll('input[name="dietary"]:checked')).map((el) => el.value);
}

async function runSearch() {
  const params = new URLSearchParams();
  const locText = document.getElementById("locationInput").value.trim();
  if (state.lat !== null && state.lng !== null && !locText) {
    params.set("lat", state.lat);
    params.set("lng", state.lng);
  } else if (locText) {
    params.set("location", locText);
  }

  params.set("travel_mode", state.travel_mode);
  params.set("radius_m", document.getElementById("radiusSelect").value);
  params.set("sort_by", document.getElementById("sortSelect").value);
  params.set("min_rating", document.getElementById("minRating").value);

  const cuisine = document.getElementById("cuisineSelect").value;
  if (cuisine) params.set("cuisine", cuisine);

  const keyword = document.getElementById("keywordInput").value.trim();
  if (keyword) params.set("keyword", keyword);

  const maxPrice = document.getElementById("maxPrice").value;
  if (maxPrice) params.set("max_price", maxPrice);

  const spicy = document.getElementById("spicySelect").value;
  if (spicy) params.set("spicy", spicy);

  const scene = document.getElementById("sceneSelect").value;
  if (scene) params.set("scene", scene);

  const maxDuration = document.getElementById("maxDuration").value;
  if (maxDuration) params.set("max_duration_min", maxDuration);

  const dietary = getSelectedDietary();
  if (dietary.length) params.set("dietary", dietary.join(","));

  if (document.getElementById("useLiveCheck").checked) {
    params.set("use_live", "true");
  }

  const summaryEl = document.getElementById("statusSummary");
  summaryEl.textContent = "正在分析周边高分餐厅与到店路线...";

  try {
    const res = await fetch(`/api/search?${params.toString()}`);
    const data = await res.json();
    renderResults(data);
  } catch (err) {
    summaryEl.textContent = `查询失败：${err.message}`;
  }
}

function renderResults(data) {
  const summaryEl = document.getElementById("statusSummary");
  const listEl = document.getElementById("resultsList");
  const origin = data.origin || {};
  summaryEl.textContent = `基准位置：${origin.label || "未知"} · 共找到 ${data.count} 家匹配餐厅（数据源：${(data.data_sources || []).join(", ")}）`;

  if (!data.results || data.results.length === 0) {
    listEl.innerHTML = `<div class="empty-state">暂未找到符合全部条件的餐厅，请尝试放宽评分、预算、辣度或搜索半径。</div>`;
    return;
  }

  listEl.innerHTML = data.results
    .map((item) => {
      const r = item.restaurant;
      const tr = item.travel;
      const allTr = item.all_travel_modes || {};
      const compare = ["walking", "cycling", "driving", "transit"]
        .filter((m) => allTr[m])
        .map((m) => `${MODE_LABELS[m]} ${allTr[m].duration_min}分`)
        .join(" · ");

      const tagsHtml = (r.tags || []).map((t) => `<span class="tag">${t}</span>`).join("");
      const reasonsHtml = (item.match_reasons || []).map((t) => `<span class="reason-tag">✓ ${t}</span>`).join("");
      const dishes = (r.signature_dishes || []).join("、") || "店内特色菜";

      return `
        <article class="rest-card" data-id="${r.id}">
          <div class="rest-header">
            <h3 class="rest-title">${r.name}</h3>
            <span class="ai-badge">AI 推荐 ${item.ai_score}</span>
          </div>
          <div class="meta-line">
            <span class="rating-pill">★ ${r.rating.toFixed(1)}</span>
            <span class="muted">${r.review_count} 条点评</span>
            <span class="price-pill">人均 ¥${r.avg_price}</span>
            <span class="muted">${r.cuisine} · 口味 ${r.taste_score} / 环境 ${r.environment_score} / 服务 ${r.service_score}</span>
          </div>
          <div class="travel-bar">
            <span class="travel-main">⏱ ${tr.mode_label}约 ${tr.duration_min} 分钟（${fmtDist(tr.distance_m)}）</span>
            <span class="travel-others">${compare}</span>
          </div>
          <div class="tags-row">${reasonsHtml}${tagsHtml}</div>
          <p class="dishes-line"><strong>招牌菜：</strong>${dishes}</p>
          <p class="address-line">📍 ${r.address || `${r.city} ${r.district}`} · 🕒 ${r.open_hours}</p>
        </article>
      `;
    })
    .join("");

  listEl.querySelectorAll(".rest-card").forEach((card) => {
    card.addEventListener("click", () => openDetail(card.dataset.id));
  });
}

async function openDetail(id) {
  const modal = document.getElementById("detailModal");
  const body = document.getElementById("modalBody");
  body.innerHTML = "<p>加载餐厅详情中...</p>";
  modal.classList.remove("hidden");

  const res = await fetch(`/api/restaurants/${encodeURIComponent(id)}`);
  const r = await res.json();

  const reviewsHtml = (r.reviews || []).length
    ? r.reviews
        .map(
          (rv) => `
        <div class="review-item">
          <div><strong>${rv.author}</strong> · <span class="rating-pill">★ ${rv.rating.toFixed(1)}</span> <span class="muted">（口味 ${rv.taste} / 环境 ${rv.environment} / 服务 ${rv.service}）</span></div>
          <div>${rv.comment}</div>
        </div>`
        )
        .join("")
    : `<p class="muted">暂无用户点评，来写第一条吧！</p>`;

  body.innerHTML = `
    <h2 style="margin-top:0">${r.name}</h2>
    <p class="muted">${r.summary || ""}</p>
    <div class="meta-line">
      <span class="rating-pill">★ ${r.rating.toFixed(1)}</span>
      <span>人均 ¥${r.avg_price}</span>
      <span>${r.cuisine}</span>
      <span>🕒 ${r.open_hours}</span>
    </div>
    <p><strong>地址：</strong>${r.address} ${r.phone ? ` · ☎ ${r.phone}` : ""}</p>
    <p><strong>招牌菜：</strong>${(r.signature_dishes || []).join("、") || "暂无"}</p>
    <h3>食客点评（${r.review_count}）</h3>
    <div id="reviewsList">${reviewsHtml}</div>
    <form class="review-form" id="reviewForm">
      <strong>写一条点评</strong>
      <div class="filter-row">
        <input id="revAuthor" type="text" placeholder="你的昵称" value="美食探索者" />
        <select id="revRating">
          <option value="5">5.0 ★ 强烈推荐</option>
          <option value="4.5" selected>4.5 ★ 很好吃</option>
          <option value="4">4.0 ★ 不错</option>
          <option value="3">3.0 ★ 一般</option>
        </select>
      </div>
      <textarea id="revComment" rows="3" placeholder="分享口味、环境、排队情况或必点菜..." required></textarea>
      <button type="submit" class="btn btn-primary">提交点评</button>
    </form>
  `;

  document.getElementById("reviewForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      author: document.getElementById("revAuthor").value.trim() || "匿名食客",
      rating: parseFloat(document.getElementById("revRating").value),
      comment: document.getElementById("revComment").value.trim(),
    };
    const resp = await fetch(`/api/restaurants/${encodeURIComponent(id)}/reviews`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      await openDetail(id);
      runSearch();
    }
  });
}

document.getElementById("modalClose").addEventListener("click", () => {
  document.getElementById("detailModal").classList.add("hidden");
});
document.getElementById("modalBackdrop").addEventListener("click", () => {
  document.getElementById("detailModal").classList.add("hidden");
});

document.getElementById("modeTabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".mode-btn");
  if (!btn) return;
  document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.travel_mode = btn.dataset.mode;
  runSearch();
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    state.lat = null;
    state.lng = null;
    document.getElementById("locationInput").value = chip.dataset.loc;
    runSearch();
  });
});

document.getElementById("geoBtn").addEventListener("click", () => {
  if (!navigator.geolocation) {
    alert("当前浏览器不支持地理定位");
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      state.lat = pos.coords.latitude;
      state.lng = pos.coords.longitude;
      document.getElementById("locationInput").value = `${state.lat.toFixed(5)}, ${state.lng.toFixed(5)}`;
      runSearch();
    },
    () => alert("定位失败，请手动输入地标或坐标")
  );
});

document.getElementById("searchBtn").addEventListener("click", runSearch);
document.getElementById("applyBtn").addEventListener("click", runSearch);
document.getElementById("sortSelect").addEventListener("change", runSearch);
document.getElementById("locationInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") runSearch();
});

runSearch();
