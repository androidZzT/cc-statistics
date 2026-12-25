// 8 张小票的版式。字和数字都由程序那边写好，这里只决定放在哪。
const TOP = 52, FOOTER = 911;
const SHEET_COUNT = 8;
const TOOL_FILLS = ['solid', 'half', 'light'];

function heading(pen, data, year, number) {
  const first = data.kind === 'cover' ? '本机 · AI 编程工具' : `${year} Token 账单`;
  return [
    block(30, (y) => {
      write(pen, first, LEFT, y + 15, { size: 22 });
      write(pen, `第 ${number} 联 / 共 ${SHEET_COUNT} 联`, RIGHT, y + 15, { size: 22, align: 'right' });
    }),
  ];
}

function titleParts(pen, data) {
  const style = { size: 54, weight: 600, family: SANS, stretchY: 1.3 };
  return [
    gap(24, 30, 18),
    block(76, (y) => writeFitted(pen, data.title, LEFT, y + 38, style, WIDTH, 36)),
    ...(data.note ? [gap(18, 24, 10), ...noteParts(pen, data.note)] : []),
  ];
}

function noteParts(pen, lines) {
  return lines.map((line) => block(41, (y) => writeFitted(pen, line, LEFT, y + 20, { size: 27 }, WIDTH)));
}

function rule(pen, around = 14, stretch = around * 1.8) {
  return [gap(around, stretch), block(3, (y) => dashes(pen, y)), gap(around, stretch)];
}

function doubleRule(pen, around = 13, stretch = around * 1.8) {
  return [
    gap(around, stretch),
    block(9, (y) => { box(pen, LEFT, y, WIDTH, 3); box(pen, LEFT, y + 6, WIDTH, 3); }),
    gap(around, stretch),
  ];
}

function rows(pen, items, height = 46) {
  return items.map(([label, value]) =>
    block(height, (y, h) => leaderRow(pen, label, value, y + h / 2), { min: 38, max: 54 }));
}

function nextSheet(pen, text = '接下一联', middle = FOOTER) {
  const width = measure(pen, text, { size: 24, weight: 600 });
  const start = (DOT_W - width - 52) / 2;
  write(pen, text, start, middle, { size: 24, weight: 600 });
  arrows(pen, start + width + 16, middle);
}

// 只有一两行时把条形画厚一点，免得整张空着
function roomy(total, items, usual) { return clamp(total / items.length, usual, 150); }

// 大数字：高度固定，宽度跟着位数走，短的不会小得可怜，长的不会出界
function bigNumber(pen, text, y, height, { max, align }) {
  const style = { size: max, weight: 800, align };
  const fitted = fit(pen, text, style, WIDTH, 24);
  const isWord = /[\u4e00-\u9fff]/.test(text);
  const stretchY = isWord ? 1.2 : clamp(height / (fitted.style.size * 0.73), 1, 2.6);
  write(pen, fitted.text, align === 'right' ? RIGHT : LEFT, y + height / 2, { ...fitted.style, stretchY });
}

const SHEETS = {
  cover(pen, data) {
    const title = { size: 78, weight: 600, family: SANS, stretchY: 1.3 };
    const parts = [
      gap(20),
      ...data.title.map((line) => block(110, (y) => writeFitted(pen, line, LEFT, y + 55, title, WIDTH, 50))),
      gap(12), block(45, (y) => writeFitted(pen, data.sub, LEFT, y + 22, { size: 30 }, WIDTH)),
      ...rule(pen, 11), ...rows(pen, data.rows), ...doubleRule(pen, 11),
      block(40, (y) => write(pen, '合计 TOKEN', LEFT, y + 20, { size: 28 })), gap(14),
      block(94, (y, h) => bigNumber(pen, data.total, y, h, { max: 92, align: 'left' })), gap(18),
      ...doubleRule(pen, 8), gap(4), block(57, (y, h) => barcode(pen, data.barcode, y, h), { min: 46, max: 64 }),
    ];
    return {
      parts, bottom: 866,
      footer() {
        nextSheet(pen, '向左滑，看明细', 894);
        write(pen, data.printed, DOT_W / 2, 932, { size: 20, align: 'center' });
      },
    };
  },

  tools(pen, data) {
    const bold = { size: 29, weight: 700 }, nameWidth = 196;
    const widest = Math.max(...data.rows.map((row) => measure(pen, row.amount, bold)));
    const amountWidth = Math.min(142, widest);
    const callsRight = Math.min(LEFT + 351, RIGHT - amountWidth - 24); // 两列数字之间至少空 24 点
    const cells = (y, name, calls, amount, style) => {
      writeFitted(pen, name, LEFT, y, style, nameWidth);
      writeFitted(pen, calls, callsRight, y, { ...style, align: 'right' }, callsRight - LEFT - nameWidth - 12);
      writeFitted(pen, amount, RIGHT, y, { ...style, align: 'right' }, 142);
    };
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      block(30, (y) => cells(y + 15, '工具', '调用次数', data.unit, { size: 23 })), ...rule(pen),
      ...data.rows.flatMap((row, i) => [
        gap(7, 20), block(44, (y) => cells(y + 22, row.name, row.calls, row.amount, bold)), gap(8, 14),
        block(36, (y, h) => fillBar(pen, LEFT, y, barLength(row.ratio, WIDTH), h, TOOL_FILLS[i]), { min: 24, max: roomy(190, data.rows, 64) }), gap(10, 24),
      ]),
      ...doubleRule(pen),
      block(84, (y, h) => {
        const width = write(pen, '合计', LEFT, y + h / 2, { size: 34, weight: 700 });
        writeFitted(pen, data.total, RIGHT, y + h / 2, { size: 58, weight: 700, align: 'right', stretchY: 1.3 }, WIDTH - width - 24, 30);
      }),
      ...doubleRule(pen),
    ];
    return { parts, bottom: 880, footer: () => nextSheet(pen) };
  },

  months(pen, data) {
    const style = { size: 27, weight: 700, align: 'right' };
    const valueWidth = Math.max(76, ...data.rows.map((row) => measure(pen, row.amount, style)));
    const full = Math.floor((WIDTH - 82 - valueWidth - 18) / 3) * 3;
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      ...data.rows.map((row) => block(47, (y, h) => {
        const middle = y + h / 2, thick = Math.round(h * 0.64);
        write(pen, row.label, LEFT, middle, { size: 27 });
        fillBar(pen, LEFT + 82, middle - thick / 2, barLength(row.ratio, full), thick, row.peak ? 'solid' : 'half');
        write(pen, row.amount, RIGHT, middle, style);
      }, { min: 34, max: roomy(420, data.rows, 56) })),
      ...rule(pen), block(33, (y) => write(pen, data.unit, LEFT, y + 16, { size: 22 })),
    ];
    return { parts, bottom: 880, footer: () => nextSheet(pen) };
  },

  mix(pen, data) {
    const cell = (kind, x, y) => {
      if (kind === 0) box(pen, x + 3, y + 3, 3, 3);
      if (kind === 1) halftone(pen, x, y, 9, 9);
      if (kind === 2) { box(pen, x, y, 9, 9); box(pen, x + 2, y + 2, 5, 5, '#fff'); }
      if (kind === 3) box(pen, x, y, 9, 9);
    };
    const kinds = data.cells.flatMap((count, kind) => Array(count).fill(kind));
    const swatch = [
      (x, y) => box(pen, x + 7, y + 7, 7, 7),
      (x, y) => halftone(pen, x, y, 21, 21),
      (x, y) => { box(pen, x, y, 21, 21); box(pen, x + 2, y + 2, 17, 17, '#fff'); },
      (x, y) => box(pen, x, y, 21, 21, '#fff'),
    ];
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      block(200, (y) => kinds.forEach((kind, i) => cell(kind, LEFT + 2 + (i % 50) * 10, y + Math.floor(i / 50) * 10))),
      gap(8, 16), block(33, (y) => write(pen, data.caption, DOT_W / 2, y + 16, { size: 22, align: 'center' })), ...rule(pen),
      ...data.legend.map(([label, value], i) => block(40, (y, h) => {
        const last = i === data.legend.length - 1, middle = y + h / 2;
        if (last) box(pen, LEFT - 10, y, WIDTH + 20, h);
        swatch[i](LEFT, Math.round(middle - 10));
        leaderRow(pen, label, value, middle, { left: LEFT + 35, color: last ? '#fff' : '#000' });
      }, { min: 36, max: 52 })),
    ];
    return { parts, bottom: 872, footer: () => nextSheet(pen) };
  },

  models(pen, data) {
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      ...data.rows.flatMap((row, i) => [
        gap(8, 20),
        block(42, (y) => {
          numberBox(pen, i + 1, LEFT, y + 21);
          const style = { size: 29, weight: 700 };
          const width = write(pen, row.amount, RIGHT, y + 21, { ...style, align: 'right' });
          writeFitted(pen, row.name, LEFT + 53, y + 21, style, WIDTH - 53 - width - 18, 19);
        }),
        gap(8, 13),
        block(27, (y, h) => fillBar(pen, LEFT, y, barLength(row.ratio, WIDTH), h, i ? 'half' : 'solid'), { min: 20, max: roomy(240, data.rows, 48) }),
        gap(11, 24),
      ]),
      ...rule(pen),
    ];
    return { parts, bottom: 880, footer: () => nextSheet(pen) };
  },

  hours(pen, data) {
    const pitch = 21, start = LEFT + (WIDTH - 24 * pitch + 3) / 2;
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      block(213, (y, h) => data.ratios.forEach((ratio, hour) => {
        const height = barLength(ratio, h), kind = hour < 6 || hour === data.peak ? 'solid' : 'half';
        fillBar(pen, start + hour * pitch, y + h - height, 18, height, kind);
      }), { min: 150, max: 300 }),
      gap(8),
      block(30, (y) => data.axis.forEach((hour) =>
        write(pen, String(hour), start + hour * pitch + 9, y + 15, { size: 22, align: 'center' }))),
      ...rule(pen), ...rows(pen, data.rows),
    ];
    return { parts, bottom: 880, footer: () => nextSheet(pen) };
  },

  bill(pen, data) {
    let stampY = 0;
    const row = ([label, when, cost]) => block(46, (y, h) => {
      const middle = y + h / 2, bold = { size: 28, weight: 700, align: 'right' };
      write(pen, label, LEFT, middle, { size: 28 });
      const width = writeFitted(pen, cost, RIGHT, middle, bold, 150);
      write(pen, when, Math.min(LEFT + 330, RIGHT - width - 24), middle, bold);
    }, { max: 54 });
    const parts = [
      ...titleParts(pen, data), ...rule(pen), ...rows(pen, data.rows), ...doubleRule(pen),
      ...data.label.map((line, i) => block(38, (y) => {
        if (i) stampY = y + 14;
        write(pen, line, LEFT, y + 19, { size: 28 });
      })),
      gap(28, 40),
      block(118, (y, h) => bigNumber(pen, data.pay, y, h, { max: 118, align: 'right' })), gap(22, 30),
      ...doubleRule(pen), ...data.table.map(row),
    ];
    return {
      parts, bottom: 880, footer: () => nextSheet(pen),
      finish: (canvas) => pressStamp(canvas, data.stamp, 526, stampY),
    };
  },

  notes(pen, data) {
    const center = (text, y, style) => writeFitted(pen, text, DOT_W / 2, y, { ...style, align: 'center' }, WIDTH);
    const parts = [
      ...titleParts(pen, data), ...rule(pen),
      ...data.rules.flatMap((lines, i) => [
        gap(5, 13),
        ...lines.map((line, n) => block(41, (y) => {
          if (n === 0) numberBox(pen, i + 1, LEFT, y + 20);
          writeFitted(pen, line, LEFT + 53, y + 20, { size: 28 }, WIDTH - 53);
        })),
        gap(6, 13),
      ]),
      ...(data.notices.length ? [gap(4, 8)] : []),
      ...data.notices.map((line) => block(34, (y) => center(line, y + 17, { size: 24, weight: 700 }))),
      ...doubleRule(pen), block(46, (y) => center(data.footer, y + 23, { size: 32, weight: 700 })), gap(8, 16),
      block(66, (y, h) => barcode(pen, data.barcode, y, h), { min: 44, max: 84 }), gap(6, 10),
      block(32, (y) => spaced(pen, data.number, y + 16, { size: 24 }, 5)), gap(10, 22),
      block(42, (y) => center(data.cta, y + 21, { size: 29, weight: 700 })),
      block(36, (y) => center(data.command, y + 18, { size: 24 })),
    ];
    return { parts, bottom: 906 };
  },
};

// 字距拉开的数字，逐字写（旧 Safari 没有 letterSpacing）
function spaced(pen, text, middle, style, spacing) {
  const letters = [...text];
  const width = measure(pen, text, style) + spacing * (letters.length - 1);
  let x = (DOT_W - width) / 2;
  letters.forEach((letter) => { x += write(pen, letter, x, middle, style) + spacing; });
}

/** 画出一张成品图。overflow 大于 0 说明内容没放下。 */
function printSheet(data, year, number) {
  const pen = createPen();
  const { parts, bottom, footer, finish } = SHEETS[data.kind](pen, data);
  const overflow = stack(pen, [...heading(pen, data, year, number), ...parts], TOP, bottom);
  if (footer) footer();
  const canvas = renderPaper(toDots(pen), number, SHEET_COUNT);
  if (finish) finish(canvas);
  return { canvas, overflow };
}
