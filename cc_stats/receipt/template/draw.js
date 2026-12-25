// 点阵画布上的基本笔画，以及从上到下的弹性排版。坐标单位是打印点。
const LEFT = PAPER_LEFT + 36, RIGHT = PAPER_RIGHT - 36, WIDTH = RIGHT - LEFT;
const CJK = '"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC","Source Han Sans SC","WenQuanYi Micro Hei"';
const MONO = `"JetBrains Mono","SF Mono",Menlo,Consolas,"DejaVu Sans Mono","Liberation Mono",${CJK},monospace`;
const SANS = `${CJK},sans-serif`;
const MIDDLE = 0.37; // 字面中线到基线的距离，占字号的比例

function createPen() {
  const canvas = document.createElement('canvas');
  canvas.width = DOT_W; canvas.height = DOT_H;
  const pen = canvas.getContext('2d', { willReadFrequently: true });
  pen.fillStyle = '#fff'; pen.fillRect(0, 0, DOT_W, DOT_H);
  pen.fillStyle = '#000';
  return pen;
}

// 压成 1 位黑白，和热敏头一样只有打点和不打点
function toDots(pen) {
  const { data } = pen.getImageData(0, 0, DOT_W, DOT_H);
  return Uint8Array.from({ length: DOT_W * DOT_H }, (_, i) => (data[i * 4] < 140 ? 1 : 0));
}

function setFont(pen, { size, weight = 500, family = MONO }) { pen.font = `${weight} ${size}px ${family}`; }

function measure(pen, text, style) {
  setFont(pen, style);
  return pen.measureText(text).width * (style.stretchX || 1);
}

/** 放不下先缩小字号，缩到 min 还放不下就省略中间（头尾最能认出是谁）。 */
function fit(pen, text, style, maxWidth, min = 18) {
  let size = style.size;
  while (size > min && measure(pen, text, { ...style, size }) > maxWidth) size -= 1;
  const fitted = { ...style, size };
  if (measure(pen, text, fitted) <= maxWidth) return { text, style: fitted };
  const letters = [...text];
  for (let keep = letters.length - 1; keep > 1; keep--) {
    const head = Math.ceil(keep / 2);
    const short = `${letters.slice(0, head).join('')}…${letters.slice(letters.length - (keep - head)).join('')}`;
    if (measure(pen, short, fitted) <= maxWidth) return { text: short, style: fitted };
  }
  return { text: '…', style: fitted };
}

// 等宽字逐个写：编程字体会把 -- 连成一条长横，照着抄命令就错了
function writeLetters(pen, text, { family = MONO }) {
  if (family !== MONO) { pen.fillText(text, 0, 0); return; }
  let x = 0;
  for (const letter of text) {
    pen.fillText(letter, x, 0);
    x += pen.measureText(letter).width;
  }
}

/** 以 middle 为中线写一行字，返回实际宽度。 */
function write(pen, text, x, middle, style) {
  const { size, align = 'left', stretchX = 1, stretchY = 1, color = '#000' } = style;
  const width = measure(pen, text, style);
  const start = align === 'right' ? x - width : align === 'center' ? x - width / 2 : x;
  pen.save();
  pen.fillStyle = color;
  pen.translate(start, middle + size * MIDDLE * stretchY);
  pen.scale(stretchX, stretchY);
  writeLetters(pen, text, style);
  pen.restore();
  return width;
}

function writeFitted(pen, text, x, middle, style, maxWidth, min) {
  const fitted = fit(pen, text, style, maxWidth, min);
  return write(pen, fitted.text, x, middle, fitted.style);
}

function box(pen, x, y, width, height, color = '#000') {
  pen.fillStyle = color;
  pen.fillRect(Math.round(x), Math.round(y), Math.round(width), Math.round(height));
  pen.fillStyle = '#000';
}

// 灰度网点。half：2 点棋盘格；light：四分之一黑
function halftone(pen, x, y, width, height, kind = 'half') {
  const x0 = Math.round(x), y0 = Math.round(y), w = Math.round(width), h = Math.round(height);
  for (let row = 0; row < h; row += 2) {
    const odd = (row / 2) % 2;
    if (kind === 'light' && odd) continue;
    for (let column = odd ? 0 : 2; column < w; column += 4) {
      pen.fillRect(x0 + column, y0 + row, Math.min(2, w - column), Math.min(2, h - row));
    }
  }
}

function fillBar(pen, x, y, width, height, kind) {
  if (kind === 'solid') box(pen, x, y, width, height);
  else halftone(pen, x, y, width, height, kind);
}

// 有用量就至少印一小截，长度取 3 点的整数倍
function barLength(ratio, full) { return ratio > 0 ? Math.max(6, Math.round((ratio * full) / 3) * 3) : 0; }

function dashes(pen, y) {
  const count = 56, step = (WIDTH - 6) / (count - 1); // 两端都落在线段上
  for (let i = 0; i < count; i++) box(pen, LEFT + i * step, y, 6, 3);
}

function leader(pen, from, to, middle, color) {
  for (let x = Math.ceil(from / 6) * 6; x + 3 <= to; x += 6) box(pen, x, middle + 1, 3, 3, color);
}

/** 标签……数值。太长时先缩数值，再缩标签，点线至少留一小段。 */
function leaderRow(pen, label, value, middle, { size = 28, left = LEFT, color = '#000' } = {}) {
  const room = RIGHT - left - 40;
  const number = fit(pen, value, { size, weight: 700, align: 'right', color }, room * 0.62, 20);
  const valueWidth = write(pen, number.text, RIGHT, middle, number.style);
  const labelWidth = writeFitted(pen, label, left, middle, { size, color }, room - valueWidth);
  leader(pen, left + labelWidth + 10, RIGHT - valueWidth - 10, middle, color);
}

function numberBox(pen, number, x, middle) {
  box(pen, x, middle - 19, 38, 38);
  write(pen, String(number), x + 19, middle, { size: 26, weight: 700, align: 'center', color: '#fff' });
}

function arrows(pen, x, middle) {
  for (let i = 0; i < 3; i++) {
    const start = x + i * 14.5;
    pen.beginPath();
    pen.moveTo(start, middle - 4); pen.lineTo(start + 8, middle); pen.lineTo(start, middle + 4);
    pen.closePath(); pen.fill();
  }
}

const CODE128 = ('212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 '
  + '113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 '
  + '212321 232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 '
  + '133121 313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 '
  + '111224 111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 '
  + '134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 '
  + '114113 114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112').split(' ');

/** Code 128-C 条形码，扫出来就是总数。digits 必须是双数位。 */
function barcode(pen, digits, y, height) {
  const codes = [105, ...digits.match(/../g).map(Number)];
  const check = codes.reduce((sum, code, i) => sum + code * Math.max(1, i), 0) % 103;
  const widths = [...codes, check, 106].map((code) => CODE128[code]).join('').split('').map(Number);
  const modules = widths.reduce((a, b) => a + b);
  const unit = Math.min(5, Math.floor(WIDTH / modules));
  let x = Math.round((DOT_W - modules * unit) / 2);
  widths.forEach((width, i) => {
    if (i % 2 === 0) box(pen, x, y, width * unit, height);
    x += width * unit;
  });
}

// ── 弹性排版 ──────────────────────────────────────────────
// 每一段给出 base 高度和可伸缩的 min / max，多出或缺少的高度按各段余量分摊。

function gap(base, max = base * 2, min = base * 0.4) { return { base, min, max }; }
function block(base, draw, { min = base, max = base } = {}) { return { base, min, max, draw }; }

/** 从 top 排到 bottom。返回超出的高度，0 表示放得下。 */
function stack(pen, parts, top, bottom) {
  const total = (key) => parts.reduce((sum, part) => sum + part[key], 0);
  const spare = bottom - top - total('base');
  const limit = spare >= 0 ? 'max' : 'min';
  const capacity = Math.abs(total(limit) - total('base'));
  const share = capacity ? Math.min(1, Math.abs(spare) / capacity) : 0;
  let y = top;
  parts.forEach((part) => {
    const height = part.base + (part[limit] - part.base) * share;
    if (part.draw) part.draw(Math.round(y), Math.round(height));
    y += height;
  });
  return Math.max(0, Math.round(y - bottom));
}
