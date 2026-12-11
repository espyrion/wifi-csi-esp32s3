// Слой движения поверх готового рендера дашборда.
// Каждая анимация несёт литеральный id и литеральные значения — только так их
// видит и правит визуальный редактор @animatorkit/editor (`npm run dev`).
// Версия animejs 5.0.1: loop/alternate/ease("out(3)") — актуальный синтаксис.
import { animate, stagger } from "animejs";

const $ = (id) => document.getElementById(id);

let lastStatus = "";
let lastLabel = "";
let lastMode = "";
let lastErr = false;
let recWas = null;
let pulse = null;

// 1. Появление интерфейса один раз при загрузке.
export function enter() {
  animate(".topbar > *", {
    id: "Bar in",
    opacity: { from: 0, to: 1 },
    y: { from: -12, to: 0 },
    duration: 420,
    delay: stagger(60),
    ease: "out(3)",
  });
  animate("main > .card", {
    id: "Cards in",
    opacity: { from: 0, to: 1 },
    y: { from: 18, to: 0 },
    duration: 560,
    delay: stagger(90),
    ease: "out(3)",
  });
}

// 2. Смена статуса канала: короткий «толчок» плашки.
export function status(text) {
  if (text === lastStatus) return;
  lastStatus = text;
  animate("#pill", {
    id: "Status swap",
    y: [{ to: -6 }, { to: 0 }],
    opacity: [{ to: 0.55 }, { to: 1 }],
    duration: 360,
    ease: "out(2)",
  });
}

// 3. Смена распознанного класса: плашка выдыхается, тег ключа проявляется.
export function label(text) {
  if (text === lastLabel) return;
  lastLabel = text;
  animate("#pill", {
    id: "Label pop",
    scale: [{ to: 1.045 }, { to: 1 }],
    duration: 520,
    ease: "out(3)",
  });
  animate("#pillTag", {
    id: "Tag swap",
    opacity: [{ to: 0 }, { to: 1 }],
    duration: 420,
    ease: "out(2)",
  });
}

// 4. Ошибка расчёта: плашку трясёт один раз на вход в ошибку.
export function error(on) {
  if (!on) {
    lastErr = false;
    return;
  }
  if (lastErr) return;
  lastErr = true;
  shake();
}

function shake() {
  animate("#pill", {
    id: "Error shake",
    x: [{ to: -5 }, { to: 5 }, { to: -3 }, { to: 0 }],
    duration: 440,
    ease: "inOut(2)",
  });
}

// 5. Запись: появление индикатора и плавная пульсация ● REC (вместо CSS-blink).
export function rec(on) {
  if (on === recWas) return;
  recWas = on;
  if (on) {
    recIn();
    startPulse();
  } else {
    stopPulse();
  }
}

function recIn() {
  animate("#recStat", {
    id: "Rec in",
    opacity: { from: 0, to: 1 },
    x: { from: -8, to: 0 },
    duration: 260,
    ease: "out(3)",
  });
}

function startPulse() {
  if (pulse) pulse.pause();
  pulse = animate("#recLed, #recStat .led", {
    id: "Rec pulse",
    scale: [{ to: 1.35 }, { to: 1 }],
    opacity: [{ to: 0.3 }, { to: 1 }],
    duration: 560,
    loop: true,
    alternate: true,
    ease: "inOut(2)",
  });
}

function stopPulse() {
  if (pulse) pulse.pause();
  pulse = null;
  animate("#recLed, #recStat .led", {
    id: "Rec settle",
    scale: { to: 1 },
    opacity: { to: 1 },
    duration: 180,
    ease: "out(2)",
  });
}

// 6. Переключение режима: подпись меняется с проявлением, бейдж коротко
//    подсвечивается — видно, что режим реально переключился.
export function mode(text) {
  if (text === lastMode) return;
  lastMode = text;
  animate("#modeText", {
    id: "Mode swap",
    opacity: [{ to: 0 }, { to: 1 }],
    duration: 320,
    ease: "linear",
  });
  animate("#modeBadge", {
    id: "Mode accent",
    scale: [{ to: 1.06 }, { to: 1 }],
    duration: 400,
    ease: "out(3)",
  });
}

// 7. Полоски вероятностей четырёх классов: ширина едет к новому значению,
//    ведущий класс получает класс .top (подсветка в CSS).
export function probs(pct, top) {
  animate("#pbRest", {
    id: "Prob rest",
    width: pct.rest.toFixed(1) + "%",
    duration: 420,
    ease: "out(2)",
  });
  animate("#pbSit", {
    id: "Prob sit",
    width: pct.sit_stand.toFixed(1) + "%",
    duration: 420,
    ease: "out(2)",
  });
  animate("#pbWalk", {
    id: "Prob walk",
    width: pct.walk.toFixed(1) + "%",
    duration: 420,
    ease: "out(2)",
  });
  animate("#pbWave", {
    id: "Prob wave",
    width: pct.wave.toFixed(1) + "%",
    duration: 420,
    ease: "out(2)",
  });
  document.querySelectorAll("#probs .prob").forEach((row) => {
    row.classList.toggle("top", row.dataset.k === top);
  });
}

// 8. Главная полоса уверенности: та же плавность, что у полосок классов.
export function conf(pct) {
  animate("#confFill", {
    id: "Conf fill",
    width: pct.toFixed(1) + "%",
    duration: 380,
    ease: "out(2)",
  });
}

// 9. Отклик кнопки «Сброс фона»: короткое нажатие и расходящееся кольцо.
export function reset() {
  animate("#resetBtn", {
    id: "Reset press",
    scale: [{ to: 0.94 }, { to: 1 }],
    duration: 320,
    ease: "out(3)",
  });
  animate("#resetBtn", {
    id: "Reset ring",
    boxShadow: [
      { to: "0 0 0 0 rgba(56,189,248,0)" },
      { to: "0 0 0 5px rgba(56,189,248,0.28)" },
      { to: "0 0 0 10px rgba(56,189,248,0)" },
    ],
    duration: 640,
    ease: "out(2)",
  });
}
