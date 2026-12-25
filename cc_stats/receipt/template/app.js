// 网页部分：依次打印 8 张，提供单张保存和全部保存。
const receipt = JSON.parse(document.getElementById('receipt-data').textContent);
const list = document.getElementById('sheets');
const saveAll = document.getElementById('save-all');
const status = document.getElementById('status');
const SAVE_INTERVAL = 500; // 隔一会儿存一张，连着触发浏览器会丢掉后面几张

const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const fileName = (number) => `token-receipt-${receipt.year}-${String(number).padStart(2, '0')}.png`;

function createCard(number) {
  const card = document.createElement('li');
  const image = document.createElement('img');
  image.alt = `第 ${number} 联`;
  image.width = OUT_W; image.height = OUT_H;
  const save = document.createElement('a');
  save.className = 'save';
  save.textContent = `存第 ${number} 张`;
  save.download = fileName(number);
  card.append(image, save);
  list.append(card);
  return { card, image, save };
}

function toPng(canvas) {
  return new Promise((done, fail) => {
    canvas.toBlob((blob) => (blob ? done(blob) : fail(new Error('浏览器没有生成图片'))), 'image/png');
  });
}

async function showSheet({ card, image, save }, data, number) {
  const { canvas, overflow } = printSheet(data, receipt.year, number);
  const url = URL.createObjectURL(await toPng(canvas));
  canvas.width = canvas.height = 0; // 立刻还掉几十 MB 画布内存
  image.src = url;
  save.href = url;
  card.dataset.overflow = String(overflow);
  card.classList.add('ready');
}

async function main() {
  const cards = receipt.sheets.map((_, i) => createCard(i + 1));
  for (const [i, card] of cards.entries()) {
    status.textContent = `正在打印第 ${i + 1} 张，共 ${cards.length} 张`;
    await pause(0);
    await showSheet(card, receipt.sheets[i], i + 1);
  }
  status.textContent = '8 张都打好了，图片只在这台电脑上生成。';
  saveAll.disabled = false;
  saveAll.addEventListener('click', async () => {
    saveAll.disabled = true;
    for (const [i, { save }] of cards.entries()) {
      status.textContent = `正在存第 ${i + 1} 张，浏览器问能不能下载多个文件时请点允许`;
      save.click();
      await pause(SAVE_INTERVAL);
    }
    status.textContent = '8 张都存好了，在浏览器的下载文件夹里。';
    saveAll.disabled = false;
  });
  document.documentElement.dataset.ready = 'true';
}

main().catch((error) => {
  status.textContent = `小票没有打出来：${error.message}`;
  document.documentElement.dataset.ready = 'error';
});
