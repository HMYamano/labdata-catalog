// P6、P8：一覧の登録と再スキャンの画面。「一覧を送る」を押すまで、ファイル名は送らない。

import { $, api, element, fillInfo, fillList, formatBytes, formatDate, formatInt } from './common.js';
import { explainError, makeChunks, parseList, scanFolder } from './scan-core.js';
import { t } from './words.js';

const STEPS = ['select', 'read', 'confirm', 'compare', 'done'];
const RETRIES = 4;
const MAX_LISTED = 200;
const code = $('code').textContent;

let scanId = null;
let result = null;
let verdict = null;
let stopRequested = false;
let busy = false; // 読み取りか送信の途中

function show(step) {
  for (const s of STEPS) $('step-' + s).hidden = s !== step;
  for (const li of $('steps').children) {
    if (li.dataset.step === step) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
  }
}
const status = (text) => { $('status').textContent = text; };

function error(text) {
  $('error').textContent = text || '';
  $('error').hidden = !text;
}

function backToStart(message, isError) {
  busy = false;
  scanId = null;
  result = null;
  status(isError ? '' : message);
  error(isError ? message : '');
  show('select');
}

async function cancelOnServer() {
  if (scanId === null) return;
  try { await api('/api/scans/' + scanId + '/cancel'); } catch { /* 放置した分は、サーバーが後で消す */ }
}

// 応答が届かないときだけ、同じ内容をもう一度送る。サーバーは同じ分を重複させない
async function send(path, body) {
  for (let i = 0; ; i += 1) {
    try {
      return await api(path, body);
    } catch (e) {
      if (i >= RETRIES || (e.status !== 0 && e.status < 500)) throw e;
      status(t('つながりません。もう一度送ります（{0}回目）。', i + 1));
      await new Promise((ok) => { setTimeout(ok, 1000 * 2 ** i); });
    }
  }
}

function updateScopeName() {
  $('new-scope').hidden = $('scope').value !== '';
  $('scope-name').required = $('scope').value === '';
}

const tailText = () => $('tail').value.normalize('NFKC').trim().toUpperCase();

function inputsAreGood() {
  error('');
  status('');
  if (!$('select').reportValidity()) return false;
  if (tailText() === code.slice(-4)) return true;
  error(t('外装のIDの末尾4文字が、画面のIDと合いません。HDDを取り違えていないか確かめてください。'));
  return false;
}

// 読み取りの番号をもらう。この時点では、ファイル名を送らない
async function begin(extra) {
  const scope = $('scope').value;
  const body = { hdd: code, id_tail: tailText(), ...extra };
  if ($('kind').value !== 'unknown') body.kind = $('kind').value;
  if (scope) body.scope_id = Number(scope); else body.scope_name = $('scope-name').value;
  scanId = (await api('/api/scans', body)).scan;
}

function startReading() {
  stopRequested = false;
  busy = true;
  status('');
  $('progress').textContent = '';
  $('stop').disabled = false;
  show('read');
}

function showProgress() {
  let last = 0;
  return (r) => {
    const now = performance.now();
    if (now - last < 250) return;
    last = now;
    $('progress').textContent = t('読み取っています：ファイル {0}件、フォルダ {1}個、読めなかった場所 {2}か所', formatInt(r.files.length), formatInt(r.folders), formatInt(r.unreadable.length));
  };
}

// デスクトップアプリ：このPCのスキャナーで読み、結果を受け取る（決定013）
async function readLocal() {
  if (!inputsAreGood()) return;
  $('local').disabled = true;
  try {
    const { job } = await api('/api/local/start', { hdd: code, id_tail: tailText() });
    status(t('開いた窓で、HDDかフォルダを選んでください。窓が見えないときは、この窓の後ろを確かめてください。'));
    let s;
    let asked = false;
    for (;;) {
      s = await api('/api/local/status', { job });
      if (s.state === 'reading' && !busy) startReading();
      if (s.state !== 'picking' && s.state !== 'reading') break;
      if (busy) {
        $('progress').textContent = t('読み取っています：ファイル {0}件、フォルダ {1}個、読めなかった場所 {2}か所', formatInt(s.files), formatInt(s.folders), formatInt(s.unreadable));
        if (stopRequested && !asked) {
          asked = true;
          await api('/api/local/stop', { job });
        }
      }
      await new Promise((ok) => { setTimeout(ok, 250); });
    }
    if (s.state === 'cancelled') backToStart(t('フォルダの選択を取り消しました。'));
    else if (s.state === 'stopped') backToStart(t('中止しました。一覧は送っていません。'));
    else if (s.state === 'failed') backToStart(s.error, true);
    else {
      if (!busy) startReading();
      const response = await fetch('/api/local/list', {
        method: 'POST',
        headers: { 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content },
        body: JSON.stringify({ job }),
      });
      if (!response.ok) throw new Error(t('読み取った一覧を受け取れませんでした。もう一度読み取ってください。'));
      result = await parseList(await response.blob());
      await begin({ scanned_at: result.created });
      busy = false;
      confirm(result.name);
    }
  } catch (e) {
    backToStart(e.message, true);
  } finally {
    $('local').disabled = false;
  }
}

// Web版の基本の方式：スキャナーが作った一覧ファイルを読む（決定012）
async function loadList() {
  if (!inputsAreGood()) return;
  const file = $('list-file').files[0];
  if (!file) {
    error(t('スキャナーで作った一覧ファイルを選んでください。'));
    return;
  }
  startReading();
  try {
    result = await parseList(file, { shouldStop: () => stopRequested, onProgress: showProgress() });
    if (result.status === 'stopped') {
      backToStart(t('中止しました。一覧は送っていません。'));
      return;
    }
    await begin({ scanned_at: result.created });
  } catch (e) {
    backToStart(e.message, true);
    return;
  }
  busy = false;
  confirm(result.name);
}

// 残してある方式：ブラウザで直接読む（決定001）
async function browse() {
  if (!inputsAreGood()) return;
  let root;
  status(t('開いた窓で、登録するフォルダを選び、窓の中の「フォルダーの選択」を押してください。そのあとEdgeの確認が出たら、「許可」を押してください。窓にファイルが出ないのは正常です。'));
  try {
    root = await window.showDirectoryPicker({ mode: 'read' });
  } catch (e) {
    if (e.name === 'AbortError') status(t('フォルダの選択が取り消されたか、Edgeで許可されませんでした。フォルダを選んだのにこの文が出るときは、Edgeのこのサイトの設定で、ファイルの表示が止められている可能性があります。'));
    else {
      status('');
      error(t('フォルダを開けませんでした。{0}', explainError(e.name)));
    }
    return;
  }
  try {
    await begin({});
  } catch (e) {
    status('');
    error(e.message);
    return;
  }

  startReading();
  result = await scanFolder(root, { shouldStop: () => stopRequested, onProgress: showProgress() });
  busy = false;
  if (result.status === 'stopped') {
    await cancelOnServer();
    backToStart(t('中止しました。一覧は送っていません。'));
  } else if (result.status === 'disconnected') {
    await cancelOnServer();
    backToStart(t('選んだフォルダを読めなくなりました。HDDの接続を確かめて、もう一度読み取ってください。一覧は送っていません。'), true);
  } else {
    confirm(root.name);
  }
}

function confirm(folderName) {
  fillInfo($('summary'), [
    [t('選んだフォルダ'), t('{0}（この名前は送りません）', folderName || t('（ドライブ全体）'))],
    [t('ファイル'), t('{0}件、合計 {1}', formatInt(result.files.length), formatBytes(result.bytes))],
    [t('フォルダ'), t('{0}個', formatInt(result.folders))],
    [t('除いたもの'), t('OSの管理ファイルなど {0}件', formatInt(result.excluded))
      + (result.links ? t('、別の場所へのリンク {0}件', formatInt(result.links)) : '')],
    ...(result.created ? [[t('HDDを読んだ日時'), formatDate(result.created)]] : []),
    [t('送る項目'), t('相対パス、サイズ、更新日時、読めなかった場所。ファイルの中身は送りません')],
  ]);
  const kind = $('kind');
  if (kind.value !== kind.dataset.now) {
    const row = $('summary').insertRow();
    row.append(element('th', t('区分の変更')), element('td', t(kind.value === 'backup'
      ? '登録と同時に「バックアップ用」に変わります。このHDD全体が、通常の検索結果から外れます'
      : '登録と同時に「通常」に変わります。このHDD全体が、通常の検索結果に出ます')));
  }
  const step = Math.max(1, Math.floor(result.files.length / 10));
  fillList($('examples'), result.files.filter((_, i) => i % step === 0).slice(0, 10).map((f) => f[0]));
  const places = result.unreadable;
  $('unreadable').hidden = places.length === 0;
  $('unreadable-ok').checked = false;
  fillList($('unreadable-list'), places.slice(0, MAX_LISTED).map((u) => t('{0}：{1}', u.path, explainError(u.error)))
    .concat(places.length > MAX_LISTED ? [t('ほか {0}か所', formatInt(places.length - MAX_LISTED))] : []));
  $('send').disabled = places.length > 0 || result.files.length === 0;
  status(result.files.length === 0 ? t('登録できるファイルがありません。') : '');
  show('confirm');
}

async function sendAll() {
  $('send').disabled = true;
  $('discard').disabled = true;
  busy = true;
  error('');
  const base = '/api/scans/' + scanId;
  try {
    const chunks = makeChunks(result.files);
    let sent = 0;
    for (let i = 0; i < chunks.length; i += 1) {
      await send(base + '/chunks', { index: i, files: chunks[i] });
      sent += chunks[i].length;
      status(t('送っています：{0} / {1}件', formatInt(sent), formatInt(result.files.length)));
    }
    status(t('全件が届いたかを確かめています。'));
    const preview = await send(base + '/finish', { chunks: chunks.length, total: sent, unreadable: result.unreadable });
    verdict = preview.verdict;
    if (verdict === 'first') await apply({});
    else compare(preview);
  } catch (e) {
    await cancelOnServer();
    backToStart(t('{0} 登録は変わっていません。もう一度読み取ってください。', e.message), true);
  } finally {
    busy = false;
    $('discard').disabled = false;
  }
}

function compare(p) {
  status('');
  fillInfo($('difference'), [
    [t('前回'), t('{0}件', formatInt(p.previous))],
    [t('追加'), t('{0}件', formatInt(p.added))],
    [t('変更'), t('{0}件', formatInt(p.changed))],
    [t('未検出'), t('{0}件（検索結果から外れます）', formatInt(p.missing))],
    [t('前回の情報を残す'), t('{0}件（読めなかった場所）', formatInt(p.carried))],
    [t('一致率'), (Math.floor(p.rate * 1000) / 10) + '%'],
  ]);
  $('low').hidden = p.verdict !== 'low';
  $('small').hidden = p.verdict !== 'small';
  $('low-tail').value = '';
  $('low-reason').value = '';
  $('small-ok').checked = false;
  fillList($('samples-old'), p.samples_old);
  fillList($('samples-new'), p.samples_new);
  updateApply();
  show('compare');
}

function updateApply() {
  $('apply').disabled = (verdict === 'low' && !($('low-tail').value && $('low-reason').value))
    || (verdict === 'small' && !$('small-ok').checked);
}

async function apply(body) {
  const r = await send('/api/scans/' + scanId + '/apply', body);
  status('');
  error('');
  $('done').textContent = t('{0}件を登録しました（{1}）。', formatInt(r.count), new Date(r.applied_at).toLocaleString(document.documentElement.lang));
  result = null;
  show('done');
}

$('select').addEventListener('submit', (e) => { e.preventDefault(); if ($('local')) readLocal(); else loadList(); });
if ($('browse')) $('browse').addEventListener('click', browse);
$('scope').addEventListener('change', updateScopeName);
$('stop').addEventListener('click', () => { stopRequested = true; $('stop').disabled = true; });
$('unreadable-ok').addEventListener('change', () => {
  $('send').disabled = !$('unreadable-ok').checked || result.files.length === 0;
});
$('send').addEventListener('click', sendAll);
$('discard').addEventListener('click', async () => {
  await cancelOnServer();
  backToStart(t('中止しました。一覧は送っていません。'));
});
for (const id of ['low-tail', 'low-reason', 'small-ok']) $(id).addEventListener('input', updateApply);
$('apply').addEventListener('click', async () => {
  $('apply').disabled = true;
  try {
    await apply({ id_tail: $('low-tail').value, reason: $('low-reason').value, samples_checked: $('small-ok').checked });
  } catch (e) {
    error(e.message);
    updateApply();
  }
});
$('cancel').addEventListener('click', async () => {
  await cancelOnServer();
  backToStart(t('更新を中止しました。前回の一覧はそのまま残っています。'));
});
window.addEventListener('beforeunload', (e) => { if (busy) e.preventDefault(); });

updateScopeName();
if ($('browse') && (!window.isSecureContext || typeof window.showDirectoryPicker !== 'function')) {
  $('browse').disabled = true;
  $('no-picker').hidden = false;
}
