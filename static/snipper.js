const fileInput = document.getElementById('catalogue-file');
const folderInput = document.getElementById('catalogue-folder');
const canvas = document.getElementById('catalogue-canvas');
const ctx = canvas.getContext('2d');
const empty = document.getElementById('canvas-empty');
const canCreateItems = document.body.dataset.canCreateItems === 'true';
const csrfToken = document.body.dataset.csrfToken;
let sourceImage = null;
let selection = null;
let dragStart = null;
let selectedBlob = null;
let scanItems = [];
let selectedFiles = [];

if (!canCreateItems) {
  document.querySelectorAll('#item-form input, #item-form button').forEach(control => {
    control.disabled = true;
  });
  document.getElementById('scan-status').textContent =
    'Your rank can scan items but cannot save them to the catalogue.';
}

function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!sourceImage) return;
  const scale = Math.min(canvas.width / sourceImage.width, canvas.height / sourceImage.height);
  const width = sourceImage.width * scale;
  const height = sourceImage.height * scale;
  const x = (canvas.width - width) / 2;
  const y = (canvas.height - height) / 2;
  canvas._map = { scale, x, y };
  ctx.drawImage(sourceImage, x, y, width, height);
  if (selection) {
    ctx.strokeStyle = '#d8aa54';
    ctx.lineWidth = 3;
    ctx.strokeRect(selection.x, selection.y, selection.w, selection.h);
    ctx.fillStyle = 'rgba(216,170,84,.16)';
    ctx.fillRect(selection.x, selection.y, selection.w, selection.h);
  }
}

function fit() {
  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = Math.max(320, rect.width * devicePixelRatio);
  canvas.height = Math.max(250, rect.height * devicePixelRatio);
  draw();
}

function loadFile(file) {
  if (!file) return;
  const img = new Image();
  img.onload = () => {
    sourceImage = img;
    selection = null;
    selectedBlob = null;
    empty.style.display = 'none';
    fit();
  };
  img.src = URL.createObjectURL(file);
}

function photoName(file) {
  return file.webkitRelativePath || file.name;
}

fileInput.addEventListener('change', () => {
  folderInput.value = '';
  selectedFiles = Array.from(fileInput.files || []);
  if (!selectedFiles.length) return;
  loadFile(selectedFiles[0]);
  document.getElementById('scan-status').textContent =
    selectedFiles.length > 1 ? `${selectedFiles.length} photos selected. The first is shown for manual cropping.` : '';
});

folderInput.addEventListener('change', () => {
  fileInput.value = '';
  selectedFiles = Array.from(folderInput.files || []).filter(file => file.type.startsWith('image/'));
  if (!selectedFiles.length) {
    document.getElementById('scan-status').textContent = 'No image files were found in that folder.';
    return;
  }
  loadFile(selectedFiles[0]);
  const folderName = photoName(selectedFiles[0]).split('/')[0];
  document.getElementById('scan-status').textContent =
    `${selectedFiles.length} photos selected from ${folderName}.`;
});

document.getElementById('load-repository-photos').addEventListener('click', async event => {
  const button = event.currentTarget;
  const status = document.getElementById('scan-status');
  button.disabled = true;
  try {
    const response = await fetch('/api/repository-photos');
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(data.error || `Could not load repository photos (HTTP ${response.status}).`);

    const files = await Promise.all(data.photos.map(async photo => {
      const photoResponse = await fetch(photo.url);
      if (!photoResponse.ok) throw Error(`Could not load ${photo.name} (HTTP ${photoResponse.status}).`);
      const blob = await photoResponse.blob();
      return new File([blob], photo.name, { type: blob.type });
    }));
    if (!files.length) throw Error('No repository photos were found.');

    fileInput.value = '';
    folderInput.value = '';
    selectedFiles = files;
    loadFile(selectedFiles[0]);
    status.textContent = `${files.length} photos loaded from Pawn Shop Items. Click Scan selected photos with OCR.`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

const wrap = document.getElementById('canvas-wrap');
wrap.addEventListener('dragover', event => event.preventDefault());
wrap.addEventListener('drop', event => {
  event.preventDefault();
  const files = Array.from(event.dataTransfer.files || []).filter(file => file.type.startsWith('image/'));
  if (!files.length) return;
  const transfer = new DataTransfer();
  files.forEach(file => transfer.items.add(file));
  fileInput.files = transfer.files;
  folderInput.value = '';
  selectedFiles = files;
  loadFile(files[0]);
  document.getElementById('scan-status').textContent =
    files.length > 1 ? `${files.length} photos selected. The first is shown for manual cropping.` : '';
});

function pos(event) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: (event.clientX - rect.left) * devicePixelRatio,
    y: (event.clientY - rect.top) * devicePixelRatio
  };
}

canvas.addEventListener('pointerdown', event => {
  if (!sourceImage) return;
  dragStart = pos(event);
  selection = null;
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener('pointermove', event => {
  if (!dragStart) return;
  const point = pos(event);
  selection = {
    x: Math.min(point.x, dragStart.x),
    y: Math.min(point.y, dragStart.y),
    w: Math.abs(point.x - dragStart.x),
    h: Math.abs(point.y - dragStart.y)
  };
  draw();
});

canvas.addEventListener('pointerup', () => {
  if (!dragStart) return;
  dragStart = null;
  if (!selection || selection.w < 5 || selection.h < 5) {
    selection = null;
    selectedBlob = null;
    draw();
    return;
  }
  const map = canvas._map;
  const sx = (selection.x - map.x) / map.scale;
  const sy = (selection.y - map.y) / map.scale;
  const sw = selection.w / map.scale;
  const sh = selection.h / map.scale;
  const crop = document.createElement('canvas');
  crop.width = sw;
  crop.height = sh;
  crop.getContext('2d').drawImage(sourceImage, sx, sy, sw, sh, 0, 0, sw, sh);
  crop.toBlob(blob => { selectedBlob = blob; }, 'image/jpeg', 0.9);
  draw();
});

document.getElementById('clear-crop').onclick = () => {
  selection = null;
  selectedBlob = null;
  draw();
};

const money = amount => new Intl.NumberFormat('en-NZ', {
  style: 'currency',
  currency: 'NZD'
}).format(Number(amount) || 0);

function calc() {
  const cost = Number(document.getElementById('item-cost').value) || 0;
  const markup = Number(document.getElementById('item-markup').value) || 0;
  document.getElementById('profit-value').textContent = money(cost * markup / 100);
  document.getElementById('sell-value').textContent = money(cost * (1 + markup / 100));
}

document.getElementById('item-cost').addEventListener('input', calc);
document.getElementById('item-markup').addEventListener('input', calc);

function blob64(blob) {
  return new Promise(resolve => {
    if (!blob) return resolve('');
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.readAsDataURL(blob);
  });
}

async function saveItem(item) {
  const form = new FormData();
  form.set('name', item.name);
  form.set('cost', item.cost);
  form.set('markup', item.markup);
  form.set('quantity', item.quantity || 1);
  if (item.image) form.set('image', item.image);
  const response = await fetch('/api/items', {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrfToken },
    body: form
  });
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Could not save item');
  return data;
}

document.getElementById('item-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = document.getElementById('add-item');
  button.disabled = true;
  try {
    const saved = await saveItem({
      name: document.getElementById('item-name').value,
      cost: document.getElementById('item-cost').value,
      markup: document.getElementById('item-markup').value,
      quantity: document.getElementById('item-quantity').value,
      image: await blob64(selectedBlob)
    });
    document.getElementById('item-name').value = '';
    document.getElementById('item-cost').value = '';
    document.getElementById('item-quantity').value = '1';
    selection = null;
    selectedBlob = null;
    draw();
    calc();
    document.getElementById('scan-status').textContent = saved.merged
      ? `Quantity updated to ${saved.quantity} in your catalogue.`
      : 'Item saved to your catalogue.';
  } catch (error) {
    document.getElementById('scan-status').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

document.getElementById('ocr-scan').addEventListener('click', async event => {
  const files = selectedFiles;
  const status = document.getElementById('scan-status');
  if (!files.length) {
    status.textContent = 'Upload or drop at least one catalogue photo first.';
    return;
  }

  const button = event.currentTarget;
  button.disabled = true;
  scanItems = [];
  const failures = [];
  for (let index = 0; index < files.length; index += 1) {
    const file = files[index];
    status.textContent = `Reading printed prices in photo ${index + 1} of ${files.length}: ${photoName(file)}`;
    const form = new FormData();
    form.append('image', file);
    try {
      const response = await fetch('/api/scan', { method: 'POST', body: form });
      const data = await response.json().catch(() => ({
        error: `The server returned HTTP ${response.status}.`
      }));
      if (!response.ok) throw Error(data.error || `Scan failed with HTTP ${response.status}.`);
      scanItems.push(...(data.items || []).map(item => ({ ...item, source: photoName(file) })));
    } catch (error) {
      failures.push(`${photoName(file)}: ${error.message}`);
    }
    renderResults();
  }
  const summary = `Scan complete. ${scanItems.length} item(s) detected in ${files.length} photo(s).`;
  status.textContent = failures.length ? `${summary} Could not scan: ${failures.join(' ')}` : summary;
  button.disabled = false;
});

function renderResults() {
  document.getElementById('result-count').textContent = `${scanItems.length} detected`;
  const root = document.getElementById('results-list');
  root.innerHTML = '';
  if (!scanItems.length) {
    root.innerHTML = '<div class="muted-empty">No readable items were found. Try a clearer screenshot.</div>';
    return;
  }

  scanItems.forEach(item => {
    const row = document.createElement('div');
    row.className = 'result-row';
    const image = document.createElement('img');
    image.src = `data:image/jpeg;base64,${item.image}`;
    const fields = document.createElement('div');
    fields.className = 'result-fields';
    const name = document.createElement('input');
    name.value = item.name;
    name.setAttribute('aria-label', 'Item name');
    const cost = document.createElement('input');
    cost.type = 'number';
    cost.step = '.01';
    cost.min = '.01';
    cost.value = item.cost;
    cost.setAttribute('aria-label', 'Printed price per item');
    const quantity = document.createElement('input');
    quantity.type = 'number';
    quantity.step = '1';
    quantity.min = '1';
    quantity.value = item.quantity || 1;
    quantity.setAttribute('aria-label', 'Quantity');
    const source = document.createElement('small');
    source.className = 'result-source';
    source.textContent = `From ${item.source}`;
    fields.append(name, cost, source, quantity);

    if (!canCreateItems) {
      const notice = document.createElement('small');
      notice.className = 'result-source';
      notice.textContent = 'Your rank can scan items but cannot save them.';
      row.append(image, fields, notice);
      root.append(row);
      return;
    }

    const save = document.createElement('button');
    save.className = 'btn primary';
    save.textContent = 'Save item';
    save.onclick = async () => {
      save.disabled = true;
      try {
        const saved = await saveItem({
          name: name.value,
          cost: cost.value,
          markup: item.markup,
          quantity: quantity.value,
          image: item.image
        });
        row.remove();
        document.getElementById('result-count').textContent =
          `${root.querySelectorAll('.result-row').length} remaining`;
        document.getElementById('scan-status').textContent = saved.merged
          ? `Quantity updated to ${saved.quantity}.`
          : `Saved ${saved.quantity} item(s) to the catalogue.`;
      } catch (error) {
        alert(error.message);
        save.disabled = false;
      }
    };
    row.append(image, fields, save);
    root.append(row);
  });
}

window.addEventListener('resize', fit);
fit();
calc();
