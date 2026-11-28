const $ = id => document.getElementById(id);
let dataset = null;
let activeTab = 'pnl';
let busy = false;
const inputs = [...document.querySelectorAll('input[type=file]')];
const dollars = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', minimumFractionDigits: 2});
const quantity = new Intl.NumberFormat('en-US', {maximumFractionDigits: 8});
const headings = {
  pnl: [['ticker','Ticker'],['buys','Buys'],['sells','Sells'],['quantity_bought','Qty bought'],['quantity_sold','Qty sold'],['realized_pnl_usd','Realized P&L'],['fees_usd','Fees'],['open_quantity','Open qty']],
  ledger: [['trade_id','Trade ID'],['executed_at_utc','Executed · UTC'],['ticker','Ticker'],['side','Side'],['quantity','Quantity'],['price_usd','Price · USD'],['fee_usd','Fee · USD'],['broker','Broker'],['price','Original price'],['currency','Currency'],['fx_rate','FX rate'],['fx_date','FX date'],['fee','Original fee'],['source_file','Source file'],['source_row','Source row']],
  anomalies: [['source_file','Source file'],['source_row','Row / fill'],['reason','Reason'],['raw','Original record']]
};
const numericFields = new Set(['buys','sells','quantity_bought','quantity_sold','realized_pnl_usd','fees_usd','open_quantity','quantity','price_usd','fee_usd','price','fx_rate','fee','source_row']);

function message(text, error = false) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
}
function refreshControls() {
  $('run').disabled = busy || !inputs.every(input => input.files.length === 1);
  $('run').textContent = busy ? 'Processing…' : 'Build ledger';
  $('demo').disabled = busy;
  inputs.forEach(input => input.disabled = busy);
}
function download(name) {
  if (!dataset) return;
  const url = URL.createObjectURL(new Blob([dataset.files[name]], {type: 'text/csv;charset=utf-8'}));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function textElement(tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  return element;
}
function renderTable() {
  if (!dataset) return;
  const columns = headings[activeTab];
  const query = $('search').value.trim().toLowerCase();
  const allRows = dataset.tables[activeTab];
  const matches = allRows.filter(row => Object.values(row).some(value => String(value).toLowerCase().includes(query)));
  const visible = matches.slice(0, 500);
  const head = document.createElement('tr');
  columns.forEach(([key, label]) => head.append(textElement('th', label, numericFields.has(key) ? 'numeric' : '')));
  $('table-head').replaceChildren(head);
  const fragment = document.createDocumentFragment();
  visible.forEach(row => {
    const tr = document.createElement('tr');
    columns.forEach(([key]) => {
      const td = document.createElement('td');
      if (numericFields.has(key)) td.classList.add('numeric');
      let value = row[key] ?? '';
      if (key === 'ticker' && activeTab === 'pnl') {
        const ticker = textElement('span', '', 'ticker-cell');
        ticker.append(textElement('span', value.slice(0, 2), 'ticker-symbol'), document.createTextNode(value));
        td.append(ticker);
      } else if (key === 'side') {
        td.append(textElement('span', value, value === 'SELL' ? 'side sell' : 'side'));
      } else if (key === 'reason') {
        td.append(textElement('span', value, 'reason'));
      } else {
        if (key === 'executed_at_utc') value = value.replace('T', ' ').replace('Z', '');
        if (['realized_pnl_usd','fees_usd'].includes(key)) value = dollars.format(Number(value));
        if (['quantity_bought','quantity_sold','open_quantity','quantity'].includes(key)) value = quantity.format(Number(value));
        td.textContent = value;
      }
      if (key === 'realized_pnl_usd') td.classList.add(Number(row[key]) < 0 ? 'negative' : 'positive');
      if (key === 'raw') td.classList.add('raw-cell');
      tr.append(td);
    });
    fragment.append(tr);
  });
  if (!visible.length) {
    const tr = document.createElement('tr');
    const td = textElement('td', allRows.length ? 'No matching results.' : 'No rows in this report.', 'empty');
    td.colSpan = columns.length;
    tr.append(td);
    fragment.append(tr);
  }
  $('table-body').replaceChildren(fragment);
  $('row-count').textContent = matches.length > 500 ? `Showing 500 of ${matches.length} matching rows · download CSV for all rows` : `${matches.length} of ${allRows.length} rows`;
  $('download-current').textContent = `Download ${activeTab}.csv`;
  $('download-current').disabled = false;
}
function showResults(result, label) {
  dataset = result;
  const {ledger, pnl, anomalies} = result.tables;
  $('trade-count').textContent = ledger.length;
  const brokerCount = new Set(ledger.map(row => row.broker)).size;
  $('broker-count').textContent = `Across ${brokerCount} broker${brokerCount === 1 ? '' : 's'}`;
  const total = pnl.reduce((sum, row) => sum + Number(row.realized_pnl_usd), 0);
  $('pnl-total').textContent = dollars.format(total);
  $('pnl-total').classList.toggle('negative', total < 0);
  $('ticker-count').textContent = pnl.length;
  $('issue-count').textContent = anomalies.length;
  $('dataset-label').textContent = label;
  ['ledger','pnl','anomalies'].forEach(key => $(key + '-badge').textContent = result.tables[key].length);
  const dates = ledger.map(row => row.executed_at_utc.slice(0,10)).sort();
  const formatDate = value => new Date(value + 'T00:00:00Z').toLocaleDateString('en-GB', {day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
  $('date-range').textContent = dates.length ? `${formatDate(dates[0])} – ${formatDate(dates.at(-1))}` : 'No valid trades';
  $('search').value = '';
  document.querySelectorAll('[data-download]').forEach(button => button.disabled = false);
  renderTable();
}
async function loadSample() {
  try {
    const response = await fetch('/sample.json');
    if (!response.ok) throw new Error('Sample data could not be loaded. Please try again.');
    showResults(await response.json(), 'Sample data');
    message('Showing the supplied take-home dataset. Upload your own exports to calculate a new ledger.');
  } catch (error) { message(error.message, true); }
}
inputs.forEach(input => input.addEventListener('change', () => {
  const file = input.files[0];
  const card = input.closest('.file-card');
  card.classList.toggle('selected', Boolean(file));
  card.querySelector('.file-info > span').textContent = file ? file.name : input.dataset.name;
  card.querySelector('.choose').textContent = file ? 'Change' : 'Choose file';
  refreshControls();
}));
document.querySelectorAll('[data-tab]').forEach(button => {
  button.addEventListener('click', () => {
    activeTab = button.dataset.tab;
    document.querySelectorAll('[data-tab]').forEach(tab => {
      const selected = tab === button;
      tab.classList.toggle('active', selected);
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
    });
    $('table-content').setAttribute('aria-labelledby', button.id);
    $('search').value = '';
    renderTable();
  });
  button.addEventListener('keydown', event => {
    if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    event.preventDefault();
    const tabs = [...document.querySelectorAll('[data-tab]')];
    const index = tabs.indexOf(button);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    tabs[next].click();
    tabs[next].focus();
  });
});
$('search').addEventListener('input', renderTable);
$('demo').addEventListener('click', loadSample);
$('download-current').addEventListener('click', () => download(activeTab + '.csv'));
document.querySelectorAll('[data-download]').forEach(button => button.addEventListener('click', () => download(button.dataset.download)));
$('upload-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (busy || !inputs.every(input => input.files.length)) return;
  if (inputs.some(input => input.files[0].size > 500_000)) {
    message('Each export must be 500 KB or smaller.', true);
    return;
  }
  busy = true;
  refreshControls();
  message('Reading exports and fetching historical ECB exchange rates…');
  try {
    const files = {};
    for (const input of inputs) {
      const bytes = new Uint8Array(await input.files[0].arrayBuffer());
      let binary = '';
      for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      files[input.dataset.name] = btoa(binary);
    }
    const response = await fetch('/api/ledger', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({files}),signal:AbortSignal.timeout(65000)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Could not build the ledger.');
    showResults(result, 'Your uploaded exports');
    message(`Ledger ready. ${result.tables.ledger.length} trades kept; ${result.tables.anomalies.length} data issues reported.`);
  } catch (error) {
    message(error.name === 'TimeoutError' ? 'The request timed out. Please try again.' : error.message, true);
  } finally {
    busy = false;
    refreshControls();
  }
});
loadSample();
