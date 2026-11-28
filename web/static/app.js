/* Front-end controller for the Multi-Canvas Airline Operations & A* Rebooking Portal
   Uses 100% self-contained vector US Aviation Maps (zero external tile API keys required). */

let META = null;
let CURRENT_HOTSPOTS = [];
const RANK_COLORS = ["#10b981", "#a855f7", "#f59e0b", "#38bdf8", "#ec4899"];

async function apiGet(url) {
  const res = await fetch(url);
  return res.json();
}

async function apiPost(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

/* Project (lat, lon) onto a 760x350 US Aviation Map SVG canvas
   with insets for Alaska (ANC) and Hawaii (HNL) */
function projectUS(lat, lon, iata = "") {
  if (iata === "ANC" || lat > 55) {
    return [72, 285];
  }
  if (iata === "HNL" || (lat < 24 && lon < -140)) {
    return [165, 305];
  }
  const x = 68 + ((lon + 125.0) / 58.0) * 635;
  const y = 298 - ((lat - 24.5) / 25.5) * 245;
  return [
    Math.round(Math.max(40, Math.min(725, x)) * 10) / 10,
    Math.round(Math.max(28, Math.min(322, y)) * 10) / 10,
  ];
}

function baseUSMapSVG(width = 760, height = 350) {
  let grid = "";
  for (let x = 80; x < width; x += 80) {
    grid += `<line x1="${x}" y1="0" x2="${x}" y2="${height}" stroke="rgba(168,85,247,0.08)" stroke-width="1"/>`;
  }
  for (let y = 60; y < height; y += 60) {
    grid += `<line x1="0" y1="${y}" x2="${width}" y2="${y}" stroke="rgba(168,85,247,0.08)" stroke-width="1"/>`;
  }
  // Stylized continental US boundary + AK/HI inset boxes
  const usOutline =
    "M 72,58 L 195,52 L 340,56 L 455,66 L 540,94 L 620,88 L 690,58 L 708,85 L 675,135 L 652,185 L 615,245 L 628,298 L 598,305 L 555,260 L 470,268 L 415,310 L 365,288 L 312,248 L 210,242 L 118,218 L 65,155 Z";
  return `
    ${grid}
    <path d="${usOutline}" fill="rgba(140,69,255,0.06)" stroke="rgba(168,85,247,0.22)" stroke-width="1.4" stroke-linejoin="round"/>
    <rect x="26" y="255" width="92" height="72" rx="6" fill="rgba(140,69,255,0.04)" stroke="rgba(255,255,255,0.12)" stroke-dasharray="3,3"/>
    <text x="34" y="270" fill="rgba(255,255,255,0.38)" font-size="9" font-weight="600">ALASKA INSET</text>
    <rect x="128" y="275" width="84" height="52" rx="6" fill="rgba(140,69,255,0.04)" stroke="rgba(255,255,255,0.12)" stroke-dasharray="3,3"/>
    <text x="136" y="290" fill="rgba(255,255,255,0.38)" font-size="9" font-weight="600">HAWAII INSET</text>
  `;
}

/* ------------------------------------------------------------------ INIT */
window.addEventListener("DOMContentLoaded", async () => {
  setupNavigation();
  META = await apiGet("/api/meta");
  populateDropdowns(META);
  renderWarehouseAudit(META);

  await refreshDashboard();
  await runAstarSearch();
  await runPrediction();
  await runSpatialQuery();
});

function setupNavigation() {
  const appInner = document.querySelector(".figma-app-inner");
  const toggleBtn = document.getElementById("btnToggleSidebar");
  if (toggleBtn && appInner) {
    // Collapse sidebar by default on mobile so KPIs & maps are immediately visible
    if (window.innerWidth <= 900) {
      appInner.classList.add("sidebar-collapsed");
    }
    toggleBtn.addEventListener("click", () => {
      appInner.classList.toggle("sidebar-collapsed");
    });
  }

  // Mobile top navigation drawer toggle
  const navToggle = document.getElementById("btnNavToggle");
  const navPill = document.getElementById("mainNavPill");
  if (navToggle && navPill) {
    navToggle.addEventListener("click", () => {
      const open = navPill.classList.toggle("nav-open");
      navToggle.setAttribute("aria-expanded", String(open));
      navToggle.textContent = open ? "✕" : "☰";
    });
    navPill.querySelectorAll("a.nav-link").forEach((link) => {
      link.addEventListener("click", () => {
        navPill.querySelectorAll("a.nav-link").forEach((l) => l.classList.remove("active"));
        link.classList.add("active");
        if (window.innerWidth <= 960) {
          navPill.classList.remove("nav-open");
          navToggle.setAttribute("aria-expanded", "false");
          navToggle.textContent = "☰";
        }
      });
    });
  }

  const qBtn = document.getElementById("btnQuickRoute");
  if (qBtn) {
    qBtn.addEventListener("click", () => {
      const raw = (document.getElementById("quickRouteInput").value || "LAX>JFK").toUpperCase();
      const parts = raw.split(/[^A-Z0-9]+/).filter(Boolean);
      if (parts.length >= 2) {
        const oSel = document.getElementById("astarOrigin");
        const dSel = document.getElementById("astarDest");
        if ([...oSel.options].some((o) => o.value === parts[0])) oSel.value = parts[0];
        if ([...dSel.options].some((o) => o.value === parts[1])) dSel.value = parts[1];
      }
      document.getElementById("canvas-astar").scrollIntoView({ behavior: "smooth" });
      runAstarSearch();
    });
  }
}

function populateDropdowns(meta) {
  const badge = document.getElementById("mysqlBadge");
  badge.textContent = `● ${meta.mysql_status}`;

  const sMonth = document.getElementById("slicerMonth");
  const pMonth = document.getElementById("predMonth");
  meta.months.forEach((m) => {
    sMonth.add(new Option(`${m.num} - ${m.name}`, m.num));
    pMonth.add(new Option(`${m.num} - ${m.name}`, m.num));
  });
  pMonth.value = "7";

  const sAir = document.getElementById("slicerAirline");
  const aAir = document.getElementById("astarAirline");
  const pAir = document.getElementById("predAirline");
  meta.airlines.forEach((a) => {
    const label = `${a.code} — ${a.name}`;
    sAir.add(new Option(label, a.code));
    aAir.add(new Option(label, a.code));
    pAir.add(new Option(label, a.code));
  });
  aAir.value = "AA";
  pAir.value = "UA";

  const sAp = document.getElementById("slicerAirport");
  const aOrig = document.getElementById("astarOrigin");
  const aDest = document.getElementById("astarDest");
  const pOrig = document.getElementById("predOrigin");
  const pDest = document.getElementById("predDest");
  const spHub = document.getElementById("spatialHub");

  meta.airports.forEach((ap) => {
    const label = `${ap.iata} — ${ap.city}, ${ap.state} (${ap.climate_region})`;
    sAp.add(new Option(label, ap.iata));
    aOrig.add(new Option(label, ap.iata));
    aDest.add(new Option(label, ap.iata));
    pOrig.add(new Option(label, ap.iata));
    pDest.add(new Option(label, ap.iata));
    spHub.add(new Option(label, ap.iata));
  });
  aOrig.value = "LAX";
  aDest.value = "JFK";
  pOrig.value = "ORD";
  pDest.value = "LGA";
  spHub.value = "EWR";

  const sSev = document.getElementById("slicerSeverity");
  meta.severities.forEach((sv) => sSev.add(new Option(sv, sv)));

  const dSel = document.getElementById("disruptedSelect");
  meta.sample_disrupted_flights.forEach((fl) => {
    const tag = fl.cancelled ? "CANCELLED" : `Delayed ${fl.arr_delay_min}m`;
    dSel.add(
      new Option(
        `Flight SK #${fl.flight_sk} | ${fl.date} | ${fl.airline_code}${fl.flight_number} ${fl.origin} → ${fl.dest} (${tag}, Wx: ${fl.origin_severity})`,
        JSON.stringify(fl)
      )
    );
  });

  dSel.addEventListener("change", () => {
    if (!dSel.value) return;
    const fl = JSON.parse(dSel.value);
    aOrig.value = fl.origin;
    aDest.value = fl.dest;
    aAir.value = fl.airline_code;
    document.getElementById("astarType").value = fl.cancelled ? "Cancelled" : "Delayed";
    document.getElementById("astarDelayMin").value = fl.cancelled ? 720 : Math.round(fl.arr_delay_min);
    runAstarSearch();
  });

  ["astarOrigin", "astarDest", "astarAirline"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => {
      document.getElementById("disruptedSelect").value = "";
    });
  });

  ["slicerMonth", "slicerAirline", "slicerAirport", "slicerSeverity"].forEach((id) => {
    document.getElementById(id).addEventListener("change", refreshDashboard);
  });
  document.getElementById("btnResetSlicers").addEventListener("click", () => {
    ["slicerMonth", "slicerAirline", "slicerAirport", "slicerSeverity"].forEach((id) => {
      document.getElementById(id).value = "ALL";
    });
    refreshDashboard();
  });

  document.getElementById("btnRunAstar").addEventListener("click", runAstarSearch);
  document.getElementById("btnCommitAstar").addEventListener("click", commitAstarRoutes);

  const bindSlider = (id, lbl) => {
    const el = document.getElementById(id);
    el.addEventListener("input", () => {
      document.getElementById(lbl).textContent = el.value;
    });
  };
  bindSlider("predOWind", "lblOWind");
  bindSlider("predOVis", "lblOVis");
  bindSlider("predOPrecip", "lblOPrecip");
  bindSlider("predOTemp", "lblOTemp");
  bindSlider("predDWind", "lblDWind");
  bindSlider("predDVis", "lblDVis");
  bindSlider("predDPrecip", "lblDPrecip");
  bindSlider("spatialRadius", "lblSpatialRadius");

  document.getElementById("btnRunPredict").addEventListener("click", runPrediction);
  document.getElementById("btnPresetStorm").addEventListener("click", () => {
    document.getElementById("predOWind").value = 38;
    document.getElementById("lblOWind").textContent = "38";
    document.getElementById("predOVis").value = 0.8;
    document.getElementById("lblOVis").textContent = "0.8";
    document.getElementById("predOPrecip").value = 14;
    document.getElementById("lblOPrecip").textContent = "14";
    document.getElementById("predOExt").checked = true;
    runPrediction();
  });
  document.getElementById("btnPresetClear").addEventListener("click", () => {
    document.getElementById("predHour").value = 7;
    document.getElementById("predOWind").value = 6;
    document.getElementById("lblOWind").textContent = "6";
    document.getElementById("predOVis").value = 10;
    document.getElementById("lblOVis").textContent = "10";
    document.getElementById("predOPrecip").value = 0;
    document.getElementById("lblOPrecip").textContent = "0";
    document.getElementById("predOExt").checked = false;
    runPrediction();
  });

  document.getElementById("btnRunSpatial").addEventListener("click", runSpatialQuery);
}

/* ------------------------------------------------------------------ CANVAS 1: SITE OVERVIEW & HOTSPOTS */
async function refreshDashboard() {
  const m = document.getElementById("slicerMonth").value || "ALL";
  const al = document.getElementById("slicerAirline").value || "ALL";
  const ap = document.getElementById("slicerAirport").value || "ALL";
  const sv = document.getElementById("slicerSeverity").value || "ALL";

  const data = await apiGet(
    `/api/dashboard?month=${encodeURIComponent(m)}&airline=${encodeURIComponent(al)}&airport=${encodeURIComponent(ap)}&severity=${encodeURIComponent(sv)}&_t=${Date.now()}`
  );

  const k = data.kpis;
  document.getElementById("kpiOnTime").textContent = `${k.on_time_rate_pct.toFixed(2)}%`;
  document.getElementById("kpiFlightsSub").textContent = `${k.total_flights.toLocaleString()} flights (${k.operated_flights.toLocaleString()} operated)`;
  document.getElementById("kpiAvgDelay").textContent = `${k.avg_arr_delay_min.toFixed(2)} min`;
  document.getElementById("kpiDepDelaySub").textContent = `Avg Dep Delay: ${k.avg_dep_delay_min.toFixed(2)} min`;
  document.getElementById("kpiCancelRate").textContent = `${k.cancellation_rate_pct.toFixed(2)}%`;
  document.getElementById("kpiDisruptedSub").textContent = `${k.disrupted_flights.toLocaleString()} disrupted flights`;
  document.getElementById("kpiWxShare").textContent = `${k.weather_delay_share_pct.toFixed(2)}%`;
  document.getElementById("kpiAstarSaved").textContent = `${k.mean_time_saved_astar_min.toFixed(1)} min`;

  // Update topbar active filter pill
  const pill = document.getElementById("activeFilterPill");
  if (pill) {
    const mLbl = m === "ALL" ? "All Months" : `Month ${m}`;
    const alLbl = al === "ALL" ? "All Carriers" : al;
    const apLbl = ap === "ALL" ? `All ${data.hotspots.length} Hubs` : ap;
    const svLbl = sv === "ALL" ? "All Weather" : sv;
    pill.textContent = `📅 ${mLbl} · ${alLbl} · ${apLbl} · ${svLbl} → ${k.total_flights.toLocaleString()} Flights`;
  }

  CURRENT_HOTSPOTS = data.hotspots;
  updateSidebarInspector(ap, k, data.hotspots);
  renderHotspotMap(data.hotspots, ap);
  renderHotspotRecordsTable(data.hotspots, ap);
  renderAirlineCauseBars(data.by_airline);
  renderHeatmap(data.heatmap);
  renderWeatherCards(data.by_weather);
  renderRebookingLedger(data.recent_rebookings);
}

function delayColor(min) {
  if (min >= 8.7) return "#f43f5e";
  if (min >= 8.2) return "#f97316";
  if (min >= 7.6) return "#a855f7";
  return "#10b981";
}

function updateSidebarInspector(selectedAirport, kpis, hotspots) {
  if (selectedAirport && selectedAirport !== "ALL") {
    const h = hotspots.find((x) => x.iata === selectedAirport);
    if (h) {
      document.getElementById("sacCode").textContent = `${h.iata} — ${h.name}`;
      document.getElementById("sacLoc").textContent = `${h.city}, ${h.state} · ${h.climate_region} (${h.coastal_flag ? "Coastal" : "Inland"})`;
      document.getElementById("sacDep").textContent = h.departures.toLocaleString();
      document.getElementById("sacDel").textContent = `${h.avg_dep_delay} min`;
      document.getElementById("sacOtp").textContent = `${h.on_time_rate_pct}%`;
      document.getElementById("sacCan").textContent = `${h.cancel_rate_pct}%`;
      return;
    }
  }
  document.getElementById("sacCode").textContent = `ALL ${hotspots.length} ORIGIN HUBS`;
  document.getElementById("sacLoc").textContent = `Full US Network Summary (Click any hub to filter)`;
  document.getElementById("sacDep").textContent = kpis.total_flights.toLocaleString();
  document.getElementById("sacDel").textContent = `${kpis.avg_dep_delay_min.toFixed(2)} min`;
  document.getElementById("sacOtp").textContent = `${kpis.on_time_rate_pct.toFixed(2)}%`;
  document.getElementById("sacCan").textContent = `${kpis.cancellation_rate_pct.toFixed(2)}%`;
}

window.selectHotspotAirport = function (iata) {
  const sel = document.getElementById("slicerAirport");
  if (!sel) return;
  // Toggle: clicking an already-filtered airport resets back to ALL
  sel.value = sel.value === iata ? "ALL" : iata;
  refreshDashboard();
};

function renderHotspotMap(hotspots, selectedAirport = "ALL") {
  const box = document.getElementById("hotspotMap");
  let nodes = "";
  hotspots.forEach((h) => {
    const [x, y] = projectUS(h.lat, h.lon, h.iata);
    const r = Math.max(5.5, Math.min(18, Math.sqrt(h.departures) * 0.18));
    const col = delayColor(h.avg_dep_delay);
    const isSel = selectedAirport === h.iata;
    nodes += `
      <g style="cursor:pointer" onclick="selectHotspotAirport('${h.iata}')">
        <circle cx="${x}" cy="${y}" r="${(r * (isSel ? 2.1 : 1.65)).toFixed(1)}" fill="${col}" fill-opacity="${isSel ? 0.35 : 0.18}"/>
        <circle cx="${x}" cy="${y}" r="${r.toFixed(1)}" fill="${col}" fill-opacity="0.9" stroke="${isSel ? "#ffffff" : "#08040f"}" stroke-width="${isSel ? 2.2 : 1.4}">
          <title>${h.iata} (${h.city}, ${h.state}) · NOAA Zone: ${h.climate_region}\nDepartures: ${h.departures.toLocaleString()} · Avg Dep Delay: ${h.avg_dep_delay}m · OTP: ${h.on_time_rate_pct}%\n(Click to filter / reset)</title>
        </circle>
        <text x="${x}" y="${(y - r - 4).toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="10" font-weight="600">${h.iata}</text>
      </g>
    `;
  });

  const legend = `
    <g transform="translate(525, 315)">
      <rect x="0" y="0" width="220" height="24" rx="5" fill="rgba(8,4,15,0.85)" stroke="rgba(255,255,255,0.12)"/>
      <circle cx="14" cy="12" r="4.5" fill="#10b981"/><text x="23" y="15" fill="#cbd5e1" font-size="9.5">&lt;7.6m</text>
      <circle cx="66" cy="12" r="4.5" fill="#a855f7"/><text x="75" y="15" fill="#cbd5e1" font-size="9.5">7.6-8.2m</text>
      <circle cx="128" cy="12" r="4.5" fill="#f97316"/><text x="137" y="15" fill="#cbd5e1" font-size="9.5">8.2-8.7m</text>
      <circle cx="188" cy="12" r="4.5" fill="#f43f5e"/><text x="197" y="15" fill="#cbd5e1" font-size="9.5">8.7m+</text>
    </g>
  `;

  box.innerHTML = `<svg viewBox="0 0 760 350" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">${baseUSMapSVG()}${nodes}${legend}</svg>`;
}

function renderHotspotRecordsTable(hotspots, selectedAirport = "ALL") {
  const countEl = document.getElementById("hotspotRecordCount");
  if (countEl) countEl.textContent = hotspots.length;
  const tbody = document.querySelector("#hotspotRecordsTable tbody");
  if (!tbody) return;
  tbody.innerHTML = hotspots
    .map(
      (h) => `
    <tr style="cursor:pointer;${selectedAirport === h.iata ? "background:rgba(152,85,255,0.18)" : ""}" onclick="selectHotspotAirport('${h.iata}')">
      <td><strong>${h.iata}</strong></td>
      <td>${h.name}</td>
      <td>${h.city}, ${h.state}</td>
      <td>${h.climate_region}</td>
      <td>${h.coastal_flag ? "Coastal" : "Inland"}</td>
      <td><strong>${h.departures.toLocaleString()}</strong></td>
      <td style="color:#34d399">${h.on_time_rate_pct}%</td>
      <td style="color:${delayColor(h.avg_dep_delay)};font-weight:600">${h.avg_dep_delay} min</td>
      <td>${h.avg_arr_delay} min</td>
      <td>${h.cancel_rate_pct}%</td>
      <td>${h.wx_disrupted_pct}%</td>
    </tr>`
    )
    .join("");
}

function renderAirlineCauseBars(rows) {
  const box = document.getElementById("airlineCauseBars");
  box.innerHTML = "";
  const maxSum = Math.max(
    1,
    ...rows.map((r) => r.carrier + r.weather + r.nas + r.security + r.late_aircraft)
  );
  rows.forEach((r) => {
    const pct = (v) => ((v / maxSum) * 100).toFixed(1);
    const div = document.createElement("div");
    div.className = "bar-row";
    div.innerHTML = `
      <div><strong>${r.code}</strong> <span style="color:#94a3b8;font-size:11.5px">${r.name}</span></div>
      <div class="bar-track" title="Carrier ${r.carrier}m | Weather ${r.weather}m | NAS ${r.nas}m | Security ${r.security}m | Late Aircraft ${r.late_aircraft}m">
        <div class="bar-seg" style="width:${pct(r.carrier)}%;background:#a855f7"></div>
        <div class="bar-seg" style="width:${pct(r.weather)}%;background:#f97316"></div>
        <div class="bar-seg" style="width:${pct(r.nas)}%;background:#38bdf8"></div>
        <div class="bar-seg" style="width:${pct(r.security)}%;background:#10b981"></div>
        <div class="bar-seg" style="width:${pct(r.late_aircraft)}%;background:#ec4899"></div>
      </div>
      <div class="bar-meta">OTP <b>${r.on_time_pct}%</b> · <b>${r.avg_arr_delay}m</b></div>
    `;
    box.appendChild(div);
  });
}

function renderHeatmap(rows) {
  const tbl = document.getElementById("heatmapTable");
  const mNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  let html = `<thead><tr><th>Airline</th>${mNames.map((m) => `<th style="text-align:center">${m}</th>`).join("")}</tr></thead><tbody>`;
  rows.forEach((r) => {
    html += `<tr><td><strong>${r.airline}</strong> <span style="color:#94a3b8;font-size:11.5px">${r.name}</span></td>`;
    r.months.forEach((v) => {
      if (v === null) {
        html += `<td class="cell-num" style="color:#64748b">—</td>`;
      } else {
        const ratio = Math.min(1, Math.max(0, (v - 1) / 8));
        const bg = `rgba(140, 69, 255, ${(0.14 + ratio * 0.58).toFixed(2)})`;
        html += `<td class="cell-num" style="background:${bg}">${v.toFixed(1)}</td>`;
      }
    });
    html += `</tr>`;
  });
  html += `</tbody>`;
  tbl.innerHTML = html;
}

function renderWeatherCards(rows) {
  const box = document.getElementById("weatherImpactBox");
  const colors = { Clear: "#10b981", Moderate: "#38bdf8", Severe: "#f59e0b", Extreme: "#f43f5e" };
  box.innerHTML = rows
    .map(
      (r) => `
    <div class="wx-card" style="border-left:4px solid ${colors[r.severity] || "#64748b"}">
      <h4>${r.severity} Weather (${r.flights.toLocaleString()} flights)</h4>
      <div class="wx-metrics">
        <span>Avg Arr Delay: <strong>${r.avg_arr_delay} min</strong></span>
        <span>Avg Dep Delay: <strong>${r.avg_dep_delay} min</strong></span>
        <span>On-Time Rate: <strong>${r.on_time_pct}%</strong></span>
        <span>Cancel Rate: <strong>${r.cancel_pct}%</strong></span>
        <span>Mean Wind: <strong>${r.avg_wind_kt} kt</strong></span>
        <span>Mean Vis: <strong>${r.avg_vis_mi} mi</strong></span>
      </div>
    </div>`
    )
    .join("");
}

function renderRebookingLedger(rows) {
  const tbody = document.querySelector("#rebookingLedgerTable tbody");
  tbody.innerHTML = rows
    .map(
      (r) => `
    <tr>
      <td><strong>#${r.rebooking_sk}</strong></td>
      <td>#${r.disrupted_flight_sk}</td>
      <td><span style="padding:3px 8px;border-radius:99px;font-size:11px;background:${r.disruption_type === "Cancelled" ? "rgba(244,63,94,0.2)" : "rgba(245,158,11,0.2)"};color:${r.disruption_type === "Cancelled" ? "#fda4af" : "#fcd34d"}">${r.disruption_type}</span></td>
      <td>Rank #${r.rank}</td>
      <td><strong>${r.origin} → ${r.dest}</strong></td>
      <td>${r.carrier}</td>
      <td><strong>${r.route_path}</strong></td>
      <td>${r.airline_path}</td>
      <td>${r.num_legs}</td>
      <td>${r.est_travel_min}m</td>
      <td>${r.astar_cost}m</td>
      <td>${r.original_delay_min}m</td>
      <td style="color:#34d399;font-weight:700">+${r.time_saved_min}m</td>
    </tr>`
    )
    .join("");
}

/* ------------------------------------------------------------------ CANVAS 2: A* REBOOKING */
function getAstarPayload() {
  const dVal = document.getElementById("disruptedSelect").value;
  const fl = dVal ? JSON.parse(dVal) : null;
  const origin = document.getElementById("astarOrigin").value;
  const dest = document.getElementById("astarDest").value;
  const airline = document.getElementById("astarAirline").value;
  const matchedSk =
    fl && fl.origin === origin && fl.dest === dest && fl.airline_code === airline
      ? fl.flight_sk
      : null;

  return {
    flight_sk: matchedSk,
    origin,
    dest,
    airline,
    disruption_type: document.getElementById("astarType").value,
    original_delay_min: Number(document.getElementById("astarDelayMin").value || 180),
    max_legs: Number(document.getElementById("astarMaxLegs").value || 3),
    k: 3,
  };
}

async function runAstarSearch() {
  document.getElementById("commitToast").classList.add("hidden");
  const data = await apiPost("/api/astar", getAstarPayload());
  renderAstarResults(data);
}

async function commitAstarRoutes() {
  const res = await apiPost("/api/astar/commit", getAstarPayload());
  const toast = document.getElementById("commitToast");
  toast.classList.remove("hidden");
  if (res.ok) {
    toast.innerHTML = `✅ <strong>Closed-Loop Write-Back Complete:</strong> ${res.message} · Disrupted Flight SK <b>#${res.disrupted_flight_sk}</b> → New Rebooking SKs <b>[${res.rebooking_sks.join(", ")}]</b>`;
    await refreshDashboard();
  } else {
    toast.innerHTML = `⚠️ ${res.error || "Failed to commit"}`;
  }
}

function renderAstarResults(data) {
  const q = data.query;
  const cards = document.getElementById("astarResultsCards");
  document.getElementById("astarFormulaBox").textContent =
    `A* Evaluation (${q.search_time_ms} ms) | Origin ${q.origin} -> Dest ${q.dest} (Excluded carrier: ${q.airline})\n` +
    `Admissible Haversine Heuristic h(${q.origin}, ${q.dest}) = ${q.heuristic_h0_min} min | Layover Buffer = ${q.layover_buffer_min} min | Interline Penalty = ${q.interline_penalty_min} min`;

  if (!data.routes.length) {
    cards.innerHTML = `<div class="route-card">No loop-free alternate route found between ${q.origin} and ${q.dest}. Select two distinct airports.</div>`;
    document.getElementById("astarMap").innerHTML = `<svg viewBox="0 0 760 350" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">${baseUSMapSVG()}</svg>`;
    return;
  }

  cards.innerHTML = data.routes
    .map((r) => {
      const legDesc = r.legs
        .map((l) => `${l.airline} (${l.origin}→${l.dest}, ${l.duration_min}m + ${l.delay_penalty_min}m pen)`)
        .join("  ➜  ");
      return `
      <div class="route-card rank-${r.rank}">
        <div class="route-head">
          <div>Rank #${r.rank}: ${r.route_path.replaceAll(">", " → ")} <span style="font-size:12.5px;color:#c084fc">[${r.airline_path}]</span></div>
          <div style="font-weight:700;color:${r.time_saved_min >= 0 ? "#34d399" : "#f43f5e"}">
            ${r.time_saved_min >= 0 ? `Saves ${r.time_saved_min} min` : `${r.time_saved_min} min`}
          </div>
        </div>
        <div style="font-size:12px;color:#cbd5e1;margin-bottom:6px">${legDesc}</div>
        <div class="route-meta">
          <span>Legs: <strong>${r.num_legs}</strong></span>
          <span>Travel Time: <strong>${r.est_travel_min} min</strong></span>
          <span>Gold Delay Penalty: <strong>${r.est_delay_penalty_min} min</strong></span>
          <span>Total A* Cost f(n): <strong>${r.astar_cost} min</strong></span>
          <span>Distance: <strong>${r.total_distance_mi} mi</strong></span>
          <span>Nodes Expanded: <strong>${r.nodes_expanded}</strong></span>
        </div>
      </div>`;
    })
    .join("");

  // Draw self-contained SVG US Route Map
  const box = document.getElementById("astarMap");
  let bgNodes = "";
  if (META && META.airports) {
    META.airports.forEach((ap) => {
      const [x, y] = projectUS(ap.lat, ap.lon, ap.iata);
      bgNodes += `<circle cx="${x}" cy="${y}" r="3" fill="rgba(255,255,255,0.22)"/>
                  <text x="${x}" y="${y - 5}" text-anchor="middle" fill="rgba(255,255,255,0.35)" font-size="8.5">${ap.iata}</text>`;
    });
  }

  const [ox, oy] = projectUS(data.origin_coords.lat, data.origin_coords.lon, q.origin);
  const [dx, dy] = projectUS(data.dest_coords.lat, data.dest_coords.lon, q.dest);
  let paths = `<line x1="${ox}" y1="${oy}" x2="${dx}" y2="${dy}" stroke="#f43f5e" stroke-width="2" stroke-dasharray="6,6" opacity="0.8"/>`;

  [...data.routes].reverse().forEach((r) => {
    const color = RANK_COLORS[(r.rank - 1) % RANK_COLORS.length];
    const pts = r.waypoints.map((w) => projectUS(w.lat, w.lon, w.iata).join(",")).join(" ");
    paths += `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="${r.rank === 1 ? 4 : 2.5}" stroke-linecap="round" stroke-linejoin="round" opacity="${r.rank === 1 ? 1 : 0.8}"/>`;
    r.waypoints.forEach((w) => {
      const [wx, wy] = projectUS(w.lat, w.lon, w.iata);
      paths += `<circle cx="${wx}" cy="${wy}" r="6" fill="${color}" stroke="#08040f" stroke-width="1.5"/>
                <text x="${wx}" y="${wy - 9}" text-anchor="middle" fill="#ffffff" font-size="10.5" font-weight="700">${w.iata}</text>`;
    });
  });

  box.innerHTML = `<svg viewBox="0 0 760 350" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">${baseUSMapSVG()}${bgNodes}${paths}</svg>`;
}

/* ------------------------------------------------------------------ CANVAS 3: DELAY PREDICTOR */
async function runPrediction() {
  const payload = {
    airline: document.getElementById("predAirline").value,
    origin: document.getElementById("predOrigin").value,
    dest: document.getElementById("predDest").value,
    month: Number(document.getElementById("predMonth").value),
    day_of_week: Number(document.getElementById("predDow").value),
    dep_hour_local: Number(document.getElementById("predHour").value),
    origin_wind_kt: Number(document.getElementById("predOWind").value),
    origin_visibility_mi: Number(document.getElementById("predOVis").value),
    origin_precip_mm: Number(document.getElementById("predOPrecip").value),
    origin_temp_c: Number(document.getElementById("predOTemp").value),
    origin_extreme: document.getElementById("predOExt").checked,
    dest_wind_kt: Number(document.getElementById("predDWind").value),
    dest_visibility_mi: Number(document.getElementById("predDVis").value),
    dest_precip_mm: Number(document.getElementById("predDPrecip").value),
  };

  const res = await apiPost("/api/predict", payload);
  const bandColors = { Low: "#10b981", Medium: "#38bdf8", High: "#f59e0b", "Very High": "#f43f5e" };
  const color = bandColors[res.risk_band] || "#a855f7";

  const box = document.getElementById("predictOutputBox");
  box.innerHTML = `
    <div class="gauge-banner" style="border-color:${color}">
      <div style="font-size:12px;color:#cbd5e1;font-weight:600;letter-spacing:0.06em">PREDICTED DELAY / DISRUPTION PROBABILITY</div>
      <div class="gauge-pct" style="color:${color}">${res.predicted_delay_pct}%</div>
      <div style="font-size:14px;font-weight:600;color:${color}">Risk Band: ${res.risk_band} · Est. Arrival Delay when Disrupted: ~${res.est_arrival_delay_min} min</div>
      <div style="font-size:12.5px;color:#94a3b8;margin-top:6px">Route: <b>${res.airline} ${res.origin} → ${res.dest}</b> (${res.distance_mi} mi · Scheduled block ${res.crs_elapsed_min} min)</div>
    </div>

    <div class="wx-grid">
      <div class="wx-card">
        <h4>Origin (${res.origin}) NOAA Severity: <b>${res.origin_weather.severity_category}</b> (Score ${res.origin_weather.severity_score})</h4>
        <div class="wx-metrics">
          <span>Wind Band: <strong>${res.origin_weather.wind_band}</strong></span>
          <span>Vis Band: <strong>${res.origin_weather.visibility_band}</strong></span>
          <span>Precip Band: <strong>${res.origin_weather.precip_band}</strong></span>
        </div>
      </div>
      <div class="wx-card">
        <h4>Destination (${res.dest}) NOAA Severity: <b>${res.dest_weather.severity_category}</b> (Score ${res.dest_weather.severity_score})</h4>
        <div class="wx-metrics">
          <span>Wind Band: <strong>${res.dest_weather.wind_band}</strong></span>
          <span>Vis Band: <strong>${res.dest_weather.visibility_band}</strong></span>
          <span>Precip Band: <strong>${res.dest_weather.precip_band}</strong></span>
        </div>
      </div>
    </div>

    <div class="route-card" style="border-left-color:${color}">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <div>
          <strong>Automated Dispatch Recommendation:</strong><br/>
          <span style="font-size:12.5px;color:#cbd5e1">
            ${
              res.recommend_rebooking
                ? "⚠️ High delay/disruption risk detected! Pre-compute A* alternate passenger itineraries now."
                : "✅ Flight operates within normal on-time parameters. Standard monitoring recommended."
            }
          </span>
        </div>
        <button id="btnJumpAstar" class="btn-figma-purple">⚡ Send to A* Rebooking Canvas ↑</button>
      </div>
    </div>
  `;

  document.getElementById("btnJumpAstar").addEventListener("click", () => {
    document.getElementById("disruptedSelect").value = "";
    document.getElementById("astarOrigin").value = res.origin;
    document.getElementById("astarDest").value = res.dest;
    document.getElementById("astarAirline").value = res.airline;
    document.getElementById("astarDelayMin").value = Math.max(60, Math.round(res.est_arrival_delay_min));
    document.getElementById("canvas-astar").scrollIntoView({ behavior: "smooth" });
    runAstarSearch();
  });
}

/* ------------------------------------------------------------------ CANVAS 4: SPATIAL R-TREE & AUDIT */
async function runSpatialQuery() {
  const hub = document.getElementById("spatialHub").value || "EWR";
  const radius = document.getElementById("spatialRadius").value || 350;
  const res = await apiGet(`/api/spatial?hub=${encodeURIComponent(hub)}&radius_km=${encodeURIComponent(radius)}`);

  document.getElementById("spatialSqlBox").textContent =
    `-- Executed in ${res.query_time_ms} ms via ${res.engine}\n${res.sql}`;

  const tbody = document.querySelector("#spatialResultsTable tbody");
  tbody.innerHTML = res.neighbors.length
    ? res.neighbors
        .map(
          (n) => `
      <tr>
        <td><strong>${n.iata}</strong></td>
        <td>${n.name}</td>
        <td>${n.city}, ${n.state}</td>
        <td>${n.climate_region}</td>
        <td>${n.coastal_flag ? "Yes" : "No"}</td>
        <td><strong style="color:#34d399">${n.distance_km} km</strong></td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="6" style="color:#94a3b8">No alternate airports within ${radius} km of ${hub}. Increase radius slider.</td></tr>`;

  // Draw self-contained SVG Spatial Radius Map
  const box = document.getElementById("spatialMap");
  const h = res.hub;
  const [hx, hy] = projectUS(h.lat, h.lon, h.iata);
  const rPx = Math.max(18, (Number(radius) / 4300) * 635);

  let nodes = `<circle cx="${hx}" cy="${hy}" r="${rPx.toFixed(1)}" fill="rgba(152,85,255,0.14)" stroke="#a855f7" stroke-width="1.5" stroke-dasharray="4,4"/>`;
  if (META && META.airports) {
    META.airports.forEach((ap) => {
      const [x, y] = projectUS(ap.lat, ap.lon, ap.iata);
      nodes += `<circle cx="${x}" cy="${y}" r="3" fill="rgba(255,255,255,0.2)"/>`;
    });
  }
  res.neighbors.forEach((n) => {
    const [nx, ny] = projectUS(n.lat, n.lon, n.iata);
    nodes += `<line x1="${hx}" y1="${hy}" x2="${nx}" y2="${ny}" stroke="#10b981" stroke-width="1.8" stroke-dasharray="3,3"/>
              <circle cx="${nx}" cy="${ny}" r="5.5" fill="#10b981" stroke="#08040f" stroke-width="1.4"/>
              <text x="${nx}" y="${ny - 8}" text-anchor="middle" fill="#6ee7b7" font-size="9.5" font-weight="700">${n.iata}</text>`;
  });
  nodes += `<circle cx="${hx}" cy="${hy}" r="7.5" fill="#f43f5e" stroke="#ffffff" stroke-width="1.8"/>
            <text x="${hx}" y="${hy - 11}" text-anchor="middle" fill="#ffffff" font-size="11" font-weight="800">${h.iata}</text>`;

  box.innerHTML = `<svg viewBox="0 0 760 350" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">${baseUSMapSVG()}${nodes}</svg>`;
}

function renderWarehouseAudit(meta) {
  const c = meta.table_counts;
  const dq = meta.dq_report;
  const m = meta.model_metrics;
  document.getElementById("warehouseAuditBox").innerHTML = `
    <div class="wx-grid">
      <div class="wx-card">
        <h4>MySQL 8.0 &amp; Parquet Table Row Counts</h4>
        <div class="wx-metrics">
          <span>stg_airports: <strong>${c.stg_airports.toLocaleString()}</strong></span>
          <span>stg_weather: <strong>${c.stg_weather.toLocaleString()}</strong></span>
          <span>stg_flights: <strong>${c.stg_flights.toLocaleString()}</strong></span>
          <span>dim_date: <strong>${c.dim_date.toLocaleString()}</strong></span>
          <span>dim_airline: <strong>${c.dim_airline.toLocaleString()}</strong></span>
          <span>dim_airport: <strong>${c.dim_airport.toLocaleString()}</strong></span>
          <span>dim_location: <strong>${c.dim_location.toLocaleString()}</strong></span>
          <span>dim_weather_zone: <strong>${c.dim_weather_zone.toLocaleString()}</strong></span>
          <span>dim_weather_condition: <strong>${c.dim_weather_condition.toLocaleString()}</strong></span>
          <span>fact_flight_operations: <strong>${c.fact_flight_operations.toLocaleString()}</strong></span>
          <span>fact_delay_predictions: <strong>${c.fact_delay_predictions.toLocaleString()}</strong></span>
          <span>fact_rebooking_routes: <strong>${c.fact_rebooking_routes.toLocaleString()}</strong></span>
          <span>rebooking_route_legs: <strong>${c.rebooking_route_legs.toLocaleString()}</strong></span>
        </div>
      </div>
      <div class="wx-card">
        <h4>ETL Staging Data Quality &amp; AI Metrics</h4>
        <div class="wx-metrics">
          <span>Flight Dups Removed: <strong>${dq.stg_flights.duplicate_rows_removed}</strong></span>
          <span>Unmatched IATA Quarantine: <strong>${dq.stg_flights.rejected_unmatched_iata}</strong></span>
          <span>Weather Sentinels Nulled: <strong>${dq.stg_weather.sentinel_values_nulled}</strong></span>
          <span>Weather Hours Imputed: <strong>${dq.stg_weather.imputed_hours}</strong></span>
          <span>ML Train Period: <strong>${m.train_period}</strong></span>
          <span>ML Test Period: <strong>${m.test_period}</strong></span>
          <span>Test ROC-AUC: <strong>${m.roc_auc}</strong></span>
          <span>Test PR-AUC: <strong>${m.pr_auc}</strong> (base ${m.base_rate})</span>
        </div>
      </div>
    </div>
  `;
}
