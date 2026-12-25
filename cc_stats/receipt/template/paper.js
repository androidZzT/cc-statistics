// 热敏纸质感：720×960 的黑白点阵 → 2160×2880 成品图。
// 全部逐像素算，不用 ctx.filter（Safari 没有）。
const DOT_W = 720, DOT_H = 960, SCALE = 3;
const OUT_W = DOT_W * SCALE, OUT_H = DOT_H * SCALE;
const PAPER_LEFT = 72, PAPER_RIGHT = 648; // 80mm 热敏纸的 576 点
const TEAR_TOP = 26, TEAR_BOTTOM = 932;
const COLORS = { desk: [247, 196, 46], paper: [251, 249, 243], ink: [36, 34, 42], stamp: [28, 62, 190] };

// 固定种子，同一份数据每次打出来都一样
function makeRandom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), state | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function clamp(value, low, high) { return Math.min(high, Math.max(low, value)); }

// 高斯模糊后的阶跃边缘，近似误差函数
function softStep(distance, sigma) {
  const x = distance / (sigma * Math.SQRT2);
  const t = 1 / (1 + 0.3275911 * Math.abs(x));
  const poly = ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t;
  const erf = (1 - poly * Math.exp(-x * x)) * Math.sign(x);
  return (1 + erf) / 2;
}

// 切纸刀锯齿：8 点一个齿，齿深 4 点
function toothDepth(x) {
  const pitch = 8 * SCALE;
  const phase = (((x - PAPER_LEFT * SCALE) % pitch) + pitch) % pitch;
  return Math.abs(phase - pitch / 2);
}

// 一条方向上的阴影强度：纸被挡住的部分模糊以后再错开一点
function shadowProfile(length, start, end, sigma, shift) {
  return Float32Array.from({ length }, (_, i) =>
    softStep(i - shift - start, sigma) * (1 - softStep(i - shift - end, sigma)));
}

// 点阵放大 3 倍后轻微晕开，像热敏头的点
function inkCoverage(dots) {
  const reach = 2, sigma = 0.8;
  const taps = Array.from({ length: 2 * reach + 1 }, (_, i) => Math.exp(-((i - reach) ** 2) / (2 * sigma * sigma)));
  const sum = taps.reduce((a, b) => a + b);
  const across = new Float32Array(OUT_W * DOT_H);
  const at = (value, limit) => clamp(Math.floor(value / SCALE), 0, limit - 1);
  for (let x = 0; x < OUT_W; x++) {
    taps.forEach((tap, i) => {
      const source = at(x + i - reach, DOT_W), weight = tap / sum;
      for (let y = 0; y < DOT_H; y++) across[y * OUT_W + x] += dots[y * DOT_W + source] * weight;
    });
  }
  const ink = new Float32Array(OUT_W * OUT_H);
  for (let y = 0; y < OUT_H; y++) {
    taps.forEach((tap, i) => {
      const source = at(y + i - reach, DOT_H) * OUT_W, weight = tap / sum, row = y * OUT_W;
      for (let x = 0; x < OUT_W; x++) ink[row + x] += across[source + x] * weight;
    });
  }
  return ink;
}

function noiseTable(random) {
  return Float32Array.from({ length: 1 << 16 }, () =>
    1.5 * Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(2 * Math.PI * random()));
}

// 打印头：个别点位老化偏淡（整卷纸同一列），走纸逐行深浅微动
function printHead(random) {
  const head = makeRandom(24);
  return {
    columns: Float32Array.from({ length: DOT_W }, () => (head() < 0.05 ? 0.9 : 1)),
    rows: Float32Array.from({ length: DOT_H }, () => 1 - 0.05 * random()),
  };
}

function columnShade(x) {
  const u = (x - PAPER_LEFT * SCALE) / ((PAPER_RIGHT - PAPER_LEFT) * SCALE);
  const left = clamp((0.10 - u) / 0.10, 0, 1), right = clamp((u - 0.86) / 0.14, 0, 1);
  return 1 - 0.055 * left * left - 0.085 * right * right;
}

/** dots：每点 0 或 1；number：第几联。首张上沿、末张下沿是撕口，中间上下连续。 */
function renderPaper(dots, number, total) {
  const canvas = document.createElement('canvas');
  canvas.width = OUT_W; canvas.height = OUT_H;
  const context = canvas.getContext('2d');
  const image = context.createImageData(OUT_W, OUT_H), out = image.data;
  const random = makeRandom(24 + number), noise = noiseTable(random), head = printHead(random);
  const ink = inkCoverage(dots);
  const far = 1e6, toothMiddle = 2 * SCALE;
  const left = PAPER_LEFT * SCALE, right = PAPER_RIGHT * SCALE;
  const top = number === 1 ? TEAR_TOP * SCALE : -far;
  const bottom = number === total ? TEAR_BOTTOM * SCALE : far;
  const wideX = shadowProfile(OUT_W, left, right, 34, 20), wideY = shadowProfile(OUT_H, top + toothMiddle, bottom - toothMiddle, 34, 24);
  const nearX = shadowProfile(OUT_W, left, right, 7, 8), nearY = shadowProfile(OUT_H, top + toothMiddle, bottom - toothMiddle, 7, 0);
  const shade = Float32Array.from({ length: OUT_W }, (_, x) => columnShade(x));
  const tooth = Float32Array.from({ length: OUT_W }, (_, x) => toothDepth(x));
  const { desk, paper, ink: black } = COLORS;

  for (let y = 0, i = 0; y < OUT_H; y++) {
    const wave = 1 - 0.012 * Math.sin((y / OUT_H) * Math.PI * 2 + number * 1.7);
    const lineInk = head.rows[(y / SCALE) | 0] * 0.96;
    const offset = (random() * 65536) | 0;
    for (let x = 0; x < OUT_W; x++, i += 4) {
      const inside = clamp(x - left + 0.5, 0, 1) * clamp(right - x - 0.5, 0, 1)
        * clamp(y - top - tooth[x] + 0.5, 0, 1) * clamp(bottom - tooth[x] - y + 0.5, 0, 1);
      const shadow = (1 - 0.34 * wideX[x] * wideY[y]) * (1 - 0.18 * nearX[x] * nearY[y]);
      const mark = ink[y * OUT_W + x] * head.columns[(x / SCALE) | 0] * lineInk;
      const light = shade[x] * wave, grain = noise[(offset + x * 7) & 65535];
      for (let c = 0; c < 3; c++) {
        const sheet = (paper[c] * light + grain) * (1 - mark) + black[c] * mark;
        out[i + c] = desk[c] * shadow * (1 - inside) + sheet * inside;
      }
      out[i + 3] = 255;
    }
  }
  context.putImageData(image, 0, 0);
  return canvas;
}

/** 蓝色印章：盖在成品图上，斜 11 度，油墨不匀。x、y 是印章中心的点阵坐标。 */
function pressStamp(canvas, text, x, y) {
  const width = 640, height = 420;
  const mould = document.createElement('canvas');
  mould.width = width; mould.height = height;
  const pen = mould.getContext('2d', { willReadFrequently: true });
  pen.translate(width / 2, height / 2);
  pen.rotate((-11 * Math.PI) / 180);
  pen.font = `600 96px "Hiragino Sans GB","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif`;
  pen.textAlign = 'center';
  const half = pen.measureText(text).width / 2 + 58;
  frame(pen, half, 100, 18, 14);
  frame(pen, half - 24, 76, 8, 4);
  pen.fillText(text, 0, 96 * 0.37);

  const context = canvas.getContext('2d', { willReadFrequently: true });
  const startX = Math.round(x * SCALE - width / 2), startY = Math.round(y * SCALE - height / 2);
  const mask = pen.getImageData(0, 0, width, height).data;
  const target = context.getImageData(startX, startY, width, height), out = target.data;
  const patchy = blotches(width, height, makeRandom(7));
  for (let i = 0; i < mask.length; i += 4) {
    const cover = (mask[i + 3] / 255) * clamp(0.62 + 0.55 * patchy[i / 4], 0, 0.93);
    for (let c = 0; c < 3; c++) out[i + c] *= 1 - cover + (cover * COLORS.stamp[c]) / 255;
  }
  context.putImageData(target, startX, startY);
}

function frame(pen, halfWidth, halfHeight, radius, line) {
  pen.lineWidth = line;
  pen.lineJoin = 'round';
  const w = halfWidth - line / 2, h = halfHeight - line / 2;
  pen.beginPath();
  pen.moveTo(-w + radius, -h);
  pen.arcTo(w, -h, w, h, radius); pen.arcTo(w, h, -w, h, radius);
  pen.arcTo(-w, h, -w, -h, radius); pen.arcTo(-w, -h, w, -h, radius);
  pen.closePath();
  pen.stroke();
}

// 5 像素一格的平滑随机斑
function blotches(width, height, random) {
  const cell = 5, columns = Math.ceil(width / cell) + 2, rows = Math.ceil(height / cell) + 2;
  const grid = Float32Array.from({ length: columns * rows }, random);
  const out = new Float32Array(width * height);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const gx = x / cell, gy = y / cell, cx = gx | 0, cy = gy | 0, fx = gx - cx, fy = gy - cy;
      const at = (dx, dy) => grid[(cy + dy) * columns + cx + dx];
      out[y * width + x] = (at(0, 0) * (1 - fx) + at(1, 0) * fx) * (1 - fy) + (at(0, 1) * (1 - fx) + at(1, 1) * fx) * fy;
    }
  }
  return out;
}
