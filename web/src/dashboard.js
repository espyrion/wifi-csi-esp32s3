import * as motion from "./motion.js";


(async () => {
"use strict";
const $ = (id) => document.getElementById(id);
const M = await (await fetch("/meta")).json();
const TONES = { idle: "#38bdf8", move: "#f97316", class: "#10b981", wait: "#a1a1aa" };
const FG = "#fafafa", MUTED = "#71717a", GRID = "#27272a", BG = "#09090b";
// подписи ESP32-S3 под блоками TX/RX: не темнее #A1A1AA, чтобы читались с зала
const SUBTLE = "#c7c7cf";
// русские названия классов 1D-CNN (мелкий тег рядом — оригинальный ключ модели)
const CLASS_RU = { rest: "ПОКОЙ", sit_stand: "ПРИСЕДАНИЯ", walk: "ХОДЬБА", wave: "ВЗМАХИ" };

let S = null;                 // последний кадр SSE
let tone = "wait";
let act = 0, actTarget = 0, phase = 0, lastT = performance.now();

function ru(v, nd = 1) {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  return v.toFixed(nd).replace(".", ",");
}
function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
function rgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")";
}
function fit(cv) {
  const r = cv.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.max(2, Math.round(r.width)), h = Math.max(2, Math.round(r.height));
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}
function frame(ctx, w, h) {                     // тёмный фон вместо белого
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, w, h);
}

/* ---------------------------------------------------------------- спектр */
const COLS = M.heat_cols;
let ROWS = 64;
let heatFilled = 0;          // сколько колонок уже реально заполнено (для «буфер N с»)
let heatAcc = 0;             // дробная часть: колонки идут по времени, а не по кадрам
const heatBuf = document.createElement("canvas");
const hb = heatBuf.getContext("2d", { willReadFrequently: true });
let hImg = null;
function resetHeat(n) {
  ROWS = Math.max(2, Math.min(256, n | 0));
  heatBuf.width = COLS; heatBuf.height = ROWS;
  hb.fillStyle = BG; hb.fillRect(0, 0, COLS, ROWS);
  hImg = hb.getImageData(0, 0, COLS, ROWS);
  heatFilled = 0; heatAcc = 0;
}
resetHeat(64);

const RAMP = [[10, 15, 22], [14, 42, 58], [21, 94, 117], [14, 165, 233], [186, 230, 253]];
const LUT = new Uint8Array(256 * 3);
for (let i = 0; i < 256; i++) {
  const t = i / 255 * (RAMP.length - 1), k = Math.min(RAMP.length - 2, Math.floor(t)), f = t - k;
  for (let c = 0; c < 3; c++) LUT[i * 3 + c] = Math.round(RAMP[k][c] + (RAMP[k + 1][c] - RAMP[k][c]) * f);
}
function pushHeat(col, vmin, vmax, dtMs) {
  // Водопад должен проходить всю ширину ровно за M.history секунд: при 18 кадрах
  // в секунду один пиксель на кадр растягивал 480 колонок на 27 с и подписи
  // «−10 с / сейчас» врали. Поэтому сдвигаем столько колонок, сколько прошло
  // времени; если времени накопилось меньше пикселя — ждём следующий кадр.
  const rate = COLS / Math.max(0.5, M.history);          // колонок в секунду
  heatAcc += Math.max(0, Math.min(500, dtMs || 0)) / 1000 * rate;
  let steps = Math.min(6, Math.floor(heatAcc));
  if (steps <= 0) return;
  heatAcc -= steps;
  heatFilled = Math.min(COLS, heatFilled + steps);

  const d = hImg.data, n = col.length;
  const span = Math.max(1e-6, vmax - vmin), last = (COLS - 1) * 4;
  const px = new Uint8Array(n * 3);
  for (let i = 0; i < n; i++) {
    const k = Math.round(clamp((col[i] - vmin) / span, 0, 1) * 255);
    px[i * 3] = LUT[k * 3]; px[i * 3 + 1] = LUT[k * 3 + 1]; px[i * 3 + 2] = LUT[k * 3 + 2];
  }
  for (let s = 0; s < steps; s++) {
    d.copyWithin(0, 4);                          // сдвиг всей карты на 1 px влево
    for (let i = 0; i < n; i++) {
      const row = ROWS - 1 - Math.round(i * (ROWS - 1) / Math.max(1, n - 1));
      const p = last + row * COLS * 4;
      d[p] = px[i * 3]; d[p + 1] = px[i * 3 + 1]; d[p + 2] = px[i * 3 + 2]; d[p + 3] = 255;
    }
  }
  hb.putImageData(hImg, 0, 0);
}
function drawHeat() {
  const { ctx, w, h } = fit($("heat"));
  frame(ctx, w, h);
  const L = 26, R = 14, T = 8, B = 18;
  const pw = Math.max(2, w - L - R), ph = Math.max(2, h - T - B);
  if (S && S.n_sub) {
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(heatBuf, 0, 0, COLS, ROWS, L, T, pw, ph);
  }
  // первые секунды буфер неполный: на пустой левой части — тёмная сетка и
  // приглушённая подпись, чтобы график не выглядел обрезанным
  const filled = (S && S.n_sub) ? heatFilled / COLS : 0;
  const ex = L + pw * (1 - filled);
  if (ex > L + 2) {
    ctx.save();
    ctx.strokeStyle = "rgba(39,39,42,.75)"; ctx.lineWidth = 1;
    const stepX = pw * (M.history / COLS);              // одна колонка, px
    for (let x = ex; x > L + 1; x -= Math.max(4, stepX * 8)) {
      ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, T);
      ctx.lineTo(Math.round(x) + 0.5, T + ph); ctx.stroke();
    }
    for (let i = 1; i < 4; i++) {
      const y = Math.round(T + ph * i / 4) + 0.5;
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(ex, y); ctx.stroke();
    }
    ctx.restore();
    if (ex - L > 96) {
      ctx.font = "11px Inter, system-ui, sans-serif";
      ctx.fillStyle = "rgba(161,161,170,.42)";
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText("буфер " + ru(M.history, 0) + " с", L + 12, T + ph / 2);
    }
  }
  ctx.strokeStyle = GRID; ctx.lineWidth = 1;
  ctx.strokeRect(L + 0.5, T + 0.5, pw - 1, ph - 1);
  ctx.font = "10.5px Inter, system-ui, sans-serif";
  ctx.fillStyle = MUTED;
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  const top = ROWS - 1;
  for (const v of [top, Math.round(top * 0.75), Math.round(top * 0.5),
                   Math.round(top * 0.25), 0]) {
    ctx.fillText(String(v), L - 7, T + ph - (v / top) * ph);
  }
  ctx.textBaseline = "top";
  const hist = M.history;
  ctx.textAlign = "left"; ctx.fillText("−" + ru(hist, 0) + " с", L, T + ph + 4);
  ctx.textAlign = "center"; ctx.fillText("−" + ru(hist / 2, 0) + " с", L + pw / 2, T + ph + 4);
  ctx.textAlign = "right"; ctx.fillText("сейчас", L + pw - 2, T + ph + 4);
}

/* ------------------------------------------------------------ радиолуч */
function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}
function board(ctx, x, y, w, h, title, sub, accent) {
  ctx.fillStyle = "#18181b";
  roundRect(ctx, x, y, w, h, 10); ctx.fill();
  ctx.strokeStyle = GRID; ctx.lineWidth = 1; ctx.stroke();
  ctx.fillStyle = FG; ctx.font = "600 14px Inter, system-ui, sans-serif";
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(title, x + w / 2, y + h * 0.40);
  ctx.fillStyle = SUBTLE; ctx.font = "10.5px Inter, system-ui, sans-serif";
  ctx.fillText(sub, x + w / 2, y + h * 0.66);
  ctx.save();
  ctx.shadowColor = accent; ctx.shadowBlur = 8;
  ctx.fillStyle = accent;
  ctx.beginPath(); ctx.arc(x + w - 9, y + 9, 3, 0, Math.PI * 2); ctx.fill();
  ctx.restore();
}
function drawBeam() {
  const cv = $("beam");
  const { ctx, w, h } = fit(cv);
  frame(ctx, w, h);
  const accent = TONES[tone] || TONES.wait;
  const cy = h * 0.50, bw = Math.min(84, Math.max(56, w * 0.13)), bh = Math.min(58, h * 0.34);
  const bx0 = 16, bx1 = w - 16 - bw;
  const x0 = bx0 + bw + 10, x1 = bx1 - 10;
  const a = act;
  const S0 = h * 0.40;                            // вертикальный масштаб волны

  if (x1 - x0 > 40) {
    const baseY = cy;
    const cycles = 2.1 + 3.1 * a;
    const bend = 0.42 * a * Math.sin(2 * phase);
    const wob = 1 + 0.10 * a * Math.sin(3.1 * phase);
    const ampY = (0.16 + 0.44 * a) * (1 + 0.06 * Math.sin(1.7 * phase));
    const waves = [
      { k: 1.00, lw: 2.4, al: 1.00, ph: 0.0, dy: 0.00 },
      { k: 0.86, lw: 2.0, al: 0.28, ph: 0.95, dy: 0.05 },
      { k: 0.72, lw: 1.8, al: 0.14, ph: -0.95, dy: -0.05 }
    ];
    const N = 200;
    for (const wv of waves) {
      ctx.beginPath();
      for (let i = 0; i <= N; i++) {
        const u = i / N;
        const env = Math.pow(Math.sin(Math.PI * u), 0.55);
        let mid = ampY * env * Math.sin(2 * Math.PI * cycles * u * wob + phase + wv.ph) * wv.k;
        mid += bend * Math.exp(-Math.pow((u - 0.5) / 0.21, 2)) * wv.k;
        const px = x0 + u * (x1 - x0);
        const py = baseY + wv.dy * h + mid * S0;
        i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
      }
      ctx.lineCap = "round";
      if (wv.al > 0.5) {                          // мягкое свечение под основной
        ctx.save();
        ctx.shadowColor = rgba(accent, 0.85);
        ctx.shadowBlur = 16;
        ctx.strokeStyle = rgba(accent, 0.35);
        ctx.lineWidth = 7;
        ctx.stroke();
        ctx.restore();
      }
      ctx.strokeStyle = rgba(accent, wv.al);
      ctx.lineWidth = wv.lw;
      ctx.stroke();
    }
  }
  board(ctx, bx0, cy - bh / 2, bw, bh, "TX", "ESP32-S3", accent);
  board(ctx, bx1, cy - bh / 2, bw, bh, "RX", "ESP32-S3", accent);
}

/* ---------------------------------------------------------- сейсмограф */
function drawSeis() {
  const { ctx, w, h } = fit($("seis"));
  frame(ctx, w, h);
  const accent = TONES[tone] || TONES.wait;
  const L = 46, R = 16, T = 12, B = 20;
  const pw = Math.max(2, w - L - R), ph = Math.max(2, h - T - B);
  const hist = Math.max(1, (S && S.history) || M.history);
  const raw = Math.max(1e-6, (S && S.ylim) || 4);
  // «круглый» верх: 4 деления на целые значения (0/4/8/12/16 вместо 0/3,6/7,3/…)
  const STEPS = [1, 2, 3, 4, 5, 10, 20, 50];
  let stepY = STEPS[STEPS.length - 1];
  for (const st of STEPS) { if (st * 4 >= raw) { stepY = st; break; } }
  const ymax = stepY * 4;

  ctx.font = "10.5px Inter, system-ui, sans-serif";
  ctx.strokeStyle = GRID; ctx.lineWidth = 1;
  // горизонтали + подписи
  ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.fillStyle = MUTED;
  for (let i = 0; i <= 4; i++) {
    const v = stepY * i, y = Math.round(T + ph - (v / ymax) * ph) + 0.5;
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
    ctx.fillText(Number.isInteger(v) ? String(v) : ru(v, 1), L - 8, y);
  }
  // вертикали + подписи
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (let i = 0; i <= 4; i++) {
    const x = Math.round(L + pw * i / 4) + 0.5;
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    if (i === 4) {
      // «сейчас» прижимаем к правому краю с отступом, а не центрируем за границей
      ctx.textAlign = "right";
      ctx.fillText("сейчас", L + pw - 2, T + ph + 4);
      ctx.textAlign = "center";
    } else if (i % 2 === 0) {
      const sec = -hist + hist * i / 4;
      ctx.fillText("−" + ru(Math.abs(sec), 0) + " с", x, T + ph + 4);
    }
  }
  // пустая левая часть, пока буфер не набрал history: тёмная сетка + подпись
  const sSpan = Math.max(0, (S && S.seis_span) || 0);
  const sx = L + pw * (1 - Math.min(1, sSpan / hist));
  if (sx > L + 3) {
    ctx.save();
    ctx.strokeStyle = "rgba(39,39,42,.75)"; ctx.lineWidth = 1;
    for (let x = Math.round(sx) + 0.5; x > L + 1; x -= Math.max(6, pw / 40)) {
      ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    }
    ctx.restore();
    if (sx - L > 110) {
      ctx.font = "11px Inter, system-ui, sans-serif";
      ctx.fillStyle = "rgba(161,161,170,.42)";
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.fillText("буфер " + ru(hist, 0) + " с", L + 12, T + ph / 2);
    }
  }
  // порог
  const thr = (S && S.thr) || null;
  if (thr && thr < ymax) {
    const y = Math.round(T + ph - (thr / ymax) * ph) + 0.5;
    ctx.save();
    ctx.setLineDash([5, 5]);
    ctx.strokeStyle = "rgba(249,115,22,.55)";
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
    ctx.restore();
    ctx.textAlign = "right"; ctx.textBaseline = "bottom";
    ctx.fillStyle = "rgba(249,115,22,.85)";
    ctx.fillText("порог " + ru(thr, 1) + "×", L + pw - 6, y - 4);
  }
  // линия активности
  const ys = S && S.seis ? S.seis : [];
  if (ys.length >= 2) {
    const span = Math.max(1e-6, (S.seis_span) || 0);
    const pts = [];
    for (let i = 0; i < ys.length; i++) {
      const t = -span + span * i / (ys.length - 1);        // секунды от «сейчас»
      const x = L + pw * (1 + t / hist);
      const y = T + ph - clamp(ys[i] / ymax, 0, 1.02) * ph;
      pts.push([x, y]);
    }
    const g = ctx.createLinearGradient(0, T, 0, T + ph);
    g.addColorStop(0, rgba(accent, 0.30));
    g.addColorStop(1, rgba(accent, 0.0));
    ctx.beginPath();
    ctx.moveTo(pts[0][0], T + ph);
    for (const p of pts) ctx.lineTo(p[0], p[1]);
    ctx.lineTo(pts[pts.length - 1][0], T + ph);
    ctx.closePath();
    ctx.fillStyle = g; ctx.fill();

    ctx.beginPath();
    pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
    ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.lineJoin = "round";
    ctx.stroke();
  }
  ctx.strokeStyle = GRID;
  ctx.strokeRect(L + 0.5, T + 0.5, pw - 1, ph - 1);
}

/* --------------------------------------------------------------- кадры */
let nSub = 0, recOn = false, lastFile = "", recBusy = false, modeBusy = false;
let resetBusy = false, lastHeatMs = 0, lastConf = -1;
let lastProbs = { rest: 0, sit_stand: 0, walk: 0, wave: 0, top: "" };
let viewMode = M.mode === "model" ? "model" : "sensor";

function mmss(sec) {
  sec = Math.max(0, Math.floor(sec));
  return String(Math.floor(sec / 60)).padStart(2, "0") + ":" +
         String(sec % 60).padStart(2, "0");
}
function paintMode() {
  document.querySelectorAll("#modeSeg button").forEach((b) => {
    b.classList.toggle("on", b.dataset.mode === viewMode);
  });
}
async function postJSON(url, obj) {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(obj || {})
  });
  let data = {};
  try { data = await r.json(); } catch (e) { /* пустой ответ */ }
  return { status: r.status, data: data || {} };
}
function paintRec(sec, rows) {
  $("recBtn").classList.toggle("rec", recOn);
  $("recTxt").textContent = recOn ? "Стоп" : "Запись";
  $("recBtn").title = recOn ? "остановить и сохранить CSV" : "начать запись потока в CSV";
  $("recLed").hidden = !recOn;
  $("recStat").hidden = !recOn;
  $("recLabel").disabled = recOn;
  if (recOn) {
    $("recTime").textContent = mmss(sec);
    $("recRows").textContent = "· " + (rows || 0) + " пак.";
  }
  $("dlBtn").disabled = recOn || !lastFile;
}

async function toggleRec() {
  if (recBusy) return;
  recBusy = true;
  $("recBtn").disabled = true;
  try {
    if (recOn) {
      const { status, data } = await postJSON("/api/record/stop");
      if (status !== 200 || !data.ok) throw new Error(data.error || ("HTTP " + status));
      recOn = false;
      lastFile = data.file || "";
      $("sub").textContent = "записано " + (data.rows || 0) + " пакетов за " +
        ru(data.sec || 0, 1) + " с · " + lastFile;
    } else {
      const { status, data } = await postJSON("/api/record/start",
                                             { label: $("recLabel").value });
      if (status !== 200 || !data.ok) throw new Error(data.error || ("HTTP " + status));
      recOn = true;
      lastFile = "";
      $("sub").textContent = "запись → " + data.file;
    }
  } catch (e) {
    $("sub").textContent = "ошибка записи: " + e.message;
  } finally {
    recBusy = false;
    $("recBtn").disabled = false;
    paintRec(0, 0);
  }
}

async function resetCalib() {
  if (resetBusy) return;
  resetBusy = true;
  $("resetBtn").disabled = true;
  motion.reset();                       // отклик кнопки: нажатие + кольцо
  try {
    const { status, data } = await postJSON("/api/recalibrate");
    if (status !== 200 || !data.ok) throw new Error(data.error || ("HTTP " + status));
    $("sub").textContent = "фон сброшен · калибровка заново " +
      ru(data.calib_s || 0, 0) + " с, поток не прерывается";
    lastProbs = { rest: 0, sit_stand: 0, walk: 0, wave: 0, top: "" };
    lastConf = -1;
  } catch (e) {
    $("sub").textContent = "сброс фона не удался: " + e.message;
  } finally {
    setTimeout(() => { $("resetBtn").disabled = false; resetBusy = false; }, 900);
  }
}

function onFrame(f) {
  S = f;
  if (f.tone !== tone) { tone = f.tone; document.body.className = "tone-" + tone; }
  // крупная плашка — русское название класса; оригинальный ключ модели — мелким тегом
  const classified = f.mode === "model" && !!CLASS_RU[f.label];
  $("pill").textContent = classified ? CLASS_RU[f.label] : f.status;
  motion.status($("pill").textContent);
  motion.error(!!f.err);
  $("pillTag").hidden = !classified;
  if (classified) $("pillTag").textContent = f.label;
  if (f.label) motion.label(f.label);
  $("sub").textContent = f.err ? "ошибка: " + f.err : (f.sub || "");
  $("idx").textContent = "индекс " + ru(f.ratio, 1) + "×";
  $("live").textContent = (M.source === "replay" ? "REPLAY · " : "В ЭФИРЕ · ") +
    (f.pps > 0 ? ru(f.pps, 0) : "—") + " п/с";
  $("dot").className = "dot on";
  $("doneBadge").hidden = !f.done;

  // переключатель режима: доступен, когда модель загружена
  $("modeSeg").hidden = !f.model_available;
  if (f.model_available && f.mode && f.mode !== viewMode) {
    viewMode = f.mode;
    paintMode();
  }
  $("modeText").textContent = viewMode === "model" ? M.mode_label : "Сенсор";
  motion.mode($("modeText").textContent);

  const showConf = f.mode === "model" && !!f.label;
  $("conf").hidden = !showConf;
  if (showConf) {
    const pct = clamp(f.conf * 100, 0, 100);
    if (pct === 100 || Math.abs(pct - lastConf) >= 0.4) {
      lastConf = pct;
      motion.conf(pct);
    }
    $("confVal").textContent = ru(pct, 1) + " %";
  }

  // вероятности всех классов: видно, насколько модель уверена и кто второй
  const showProbs = f.mode === "model" && f.probs && Object.keys(f.probs).length > 0;
  $("probs").hidden = !showProbs;
  if (showProbs) {
    const p = {
      rest: clamp((f.probs.rest || 0) * 100, 0, 100),
      sit_stand: clamp((f.probs.sit_stand || 0) * 100, 0, 100),
      walk: clamp((f.probs.walk || 0) * 100, 0, 100),
      wave: clamp((f.probs.wave || 0) * 100, 0, 100)
    };
    let moved = p.top !== f.label;
    for (const k of ["rest", "sit_stand", "walk", "wave"]) {
      if (Math.abs(p[k] - lastProbs[k]) >= 0.4) moved = true;
    }
    if (moved) {
      lastProbs = Object.assign(p, { top: f.label || "" });
      motion.probs(p, f.label);
      $("pvRest").textContent = ru(p.rest, 1) + " %";
      $("pvSit").textContent = ru(p.sit_stand, 1) + " %";
      $("pvWalk").textContent = ru(p.walk, 1) + " %";
      $("pvWave").textContent = ru(p.wave, 1) + " %";
    }
  }

  // раскладка поднесущих может отличаться от 64 (обученная модель / другой тракт)
  if (f.n_sub && f.n_sub !== nSub) {
    nSub = f.n_sub;
    resetHeat(nSub);
    const t = document.querySelector("main > section:nth-of-type(2) .card-title");
    if (t) t.textContent = "Спектр " + nSub + " поднесущих OFDM";
    $("heatHint").textContent = nSub + " × " + ru(M.history, 0) + " с";
  }
  if (f.col && f.col.length) {
    const now = performance.now();
    const dtr = lastHeatMs ? now - lastHeatMs : 60;
    lastHeatMs = now;
    pushHeat(f.col, f.vmin, f.vmax, dtr);   // колонки по времени, а не по кадрам
  }

  // состояние записи приходит в каждом кадре SSE
  if (f.rec !== undefined) {
    recOn = !!f.rec;
    if (f.last_file && !recOn) lastFile = f.last_file;
    paintRec(f.rec_sec || 0, f.rec_rows || 0);
    motion.rec(recOn);
    if (recOn && f.rec_skipped) {
      $("recRows").textContent = "· " + (f.rec_rows || 0) + " пак. · пропуск " +
        f.rec_skipped;
    }
  }
  actTarget = clamp((f.ratio - 1) / 2.0, 0, 1);
}

function loop(t) {
  const dt = Math.min(0.05, Math.max(0, (t - lastT) / 1000));
  lastT = t;
  act += (actTarget - act) * Math.min(1, dt * 6);
  phase += dt * (3.4 + 9.5 * act);
  drawBeam();
  drawHeat();
  drawSeis();
  requestAnimationFrame(loop);
}

/* ---------------------------------------------------------------- старт */
$("modeText").textContent = M.mode_label;
$("srcBadge").textContent = (M.source === "replay" ? "replay " : "порт ") + M.source_text;
$("histTxt").textContent = ru(M.history, 0);
$("heatHint").textContent = "128 × " + ru(M.history, 0) + " с";
if (M.threshold) { $("thrTxt").textContent = ru(M.threshold, 1); } else { $("thrHint").hidden = true; }

$("modeSeg").hidden = !M.model_available;
paintMode();
paintRec(0, 0);

$("resetBtn").addEventListener("click", resetCalib);
$("recBtn").addEventListener("click", toggleRec);
$("dlBtn").addEventListener("click", () => {
  if (!lastFile) return;
  window.location.href = "/api/record/download?t=" + Date.now();
});
$("modeSeg").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button[data-mode]");
  if (!b || modeBusy || b.dataset.mode === viewMode) return;
  modeBusy = true;
  try {
    const { status, data } = await postJSON("/api/mode", { mode: b.dataset.mode });
    if (status === 200 && data.ok) {
      viewMode = data.mode;
      $("modeText").textContent = viewMode === "model" ? M.mode_label : "Сенсор";
      paintMode();
    } else {
      $("sub").textContent = "режим 1D-CNN ещё не готов: " + (data.error || "нет окна");
    }
  } finally {
    modeBusy = false;
  }
});

motion.enter();

const es = new EventSource("/events");
es.onmessage = (ev) => { try { onFrame(JSON.parse(ev.data)); } catch (e) { /* битый кадр пропускаем */ } };
es.onerror = () => { if (!S) $("live").textContent = "ПЕРЕПОДКЛЮЧЕНИЕ…"; };
requestAnimationFrame(loop);
})();
