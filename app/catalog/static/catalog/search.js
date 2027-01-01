// P7：検索画面。検索語は本文で送り、URLや履歴に残さない。

import { $, api, element, formatBytes, formatDate, formatInt } from './common.js';
import { SAVED_SEARCH } from './ui.js';
import { t } from './words.js';

const BADGES = { available: 'ok', loaned: 'info', missing: 'error', broken: 'error', preparing: 'warn' };
const WHOLE = ['全体', 'Whole drive']; // 分けずに登録したときの範囲名
const FIELDS = ['q', 'hdd-name', 'hdd', 'owner'];

let latest = 0; // 古い応答が、新しい応答を上書きしないための番号
let current = null;
let shown = 0;

function copyButton(text, label) {
  const b = element('button', label, 'copy');
  b.type = 'button';
  b.dataset.copy = text;
  return b;
}

function hddLink(code) {
  const a = element('a', code, 'code');
  a.href = '/hdds/' + encodeURIComponent(code);
  return a;
}

// 状態と区分の印。ふつうの状態（利用可、通常）は、目立たせない
function badges(r) {
  const list = [];
  if (r.status !== 'available') list.push(element('span', r.status_label, 'badge ' + (BADGES[r.status] || '')));
  if (r.kind !== 'normal') list.push(element('span', r.kind === 'backup' ? t('バックアップ') : t('区分は未確認'), 'badge'));
  return list.flatMap((b) => [b, ' ']);
}

function place(r) {
  if (r.status === 'loaned') return r.due ? t('{0}さんの手元（返却予定 {1}）', r.holder, r.due) : t('{0}さんの手元', r.holder);
  if (r.status === 'missing') return t('所在不明（元の場所：{0}）', r.location || t('未記入'));
  return r.location || t('保管場所は未記入');
}

function row(r) {
  const tr = element('tr');
  tr.tabIndex = -1;
  const file = element('td');
  file.append(element('strong', r.path.slice(r.path.lastIndexOf('/') + 1), 'file'), ' ');
  if (r.carried) file.append(element('span', t('前回の情報'), 'badge warn'), ' ');
  const path = element('div', r.path, 'path');
  path.append(' ', copyButton(r.path, t('パスをコピー')));
  file.append(path);
  const hdd = element('td');
  const name = element('div');
  name.append(element('strong', r.hdd_name), ' ', ...badges(r));
  hdd.append(name, hddLink(r.hdd), ' ', copyButton(r.hdd, t('IDをコピー')));
  if (!WHOLE.includes(r.scope)) hdd.append(element('div', t('範囲：{0}', r.scope), 'path')); // 分けて登録したときだけ出す
  const where = element('td');
  where.append(element('strong', r.owner), element('div', place(r)));
  const info = element('td');
  info.append(element('div', formatBytes(r.size)), element('div', t('更新 {0}', formatDate(r.mtime)), 'meta'),
    element('div', t('HDDの確認 {0}', formatDate(r.checked_at).slice(0, 10)), 'meta'));
  tr.append(file, hdd, where, info);
  return tr;
}

// 一致した所に色を付ける。文字の並び（DOM）は変えず、ブラウザの機能だけを使う。使えないブラウザでは何もしない
function paint(q) {
  if (!globalThis.Highlight || !CSS.highlights) return;
  const fold = (c) => c.normalize('NFKC').toLowerCase();
  const terms = fold(q).split(/\s+/).filter(Boolean);
  const ranges = [];
  for (const e of document.querySelectorAll('#results .file, #results td:first-child .path')) {
    const node = e.firstChild;
    let text = '';
    const at = [];
    let i = 0;
    for (const c of node.data) {
      const f = fold(c);
      for (let k = 0; k < f.length; k += 1) at.push([i, i + c.length]);
      text += f;
      i += c.length;
    }
    for (const t of terms) {
      for (let p = text.indexOf(t); p >= 0; p = text.indexOf(t, p + t.length)) {
        const range = new Range();
        range.setStart(node, at[p][0]);
        range.setEnd(node, at[p + t.length - 1][1]);
        ranges.push(range);
      }
    }
  }
  CSS.highlights.set('hit', new Highlight(...ranges));
}

const count = (n, over) => t(over ? '{0}件以上' : '{0}件', formatInt(n));

function showCounts(r) {
  const searched = current.q.trim() !== '';
  if (!searched) $('status').textContent = t('検索語を入力してください。');
  else if (r.count === 0) $('status').textContent = r.backup ? t('バックアップ以外に一致なし') : t('登録範囲に一致なし');
  else $('status').textContent = t('{0}（{1}件を表示）', count(r.count, r.over), formatInt(shown));
  $('backup-note').textContent = r.backup ? t(current.backup || current.hdd.trim() ? 'うちバックアップ{0}' : 'ほかにバックアップ{0}', count(r.backup, r.backup_over)) : '';
  $('backup-toggle').hidden = !r.backup || current.hdd.trim() !== '';
  $('backup-toggle').textContent = current.backup ? t('バックアップを隠す') : t('バックアップも表示');
}

async function run(more) {
  if (!more) {
    const owner = $('owner').value;
    current = { q: $('q').value, hdd_name: $('hdd-name').value, hdd: $('hdd').value, owner: owner ? Number(owner) : null,
      backup: $('backup').checked };
    shown = 0;
  }
  latest += 1;
  const id = latest;
  $('status').textContent = t('検索しています。');
  $('more').disabled = true;
  let r;
  try {
    r = await api('/api/search', { ...current, offset: shown });
  } catch (e) {
    if (id === latest) {
      $('status').textContent = e.message;
      $('more').disabled = false;
    }
    return;
  }
  if (id !== latest) return;

  const rows = r.rows.map(row);
  if (shown === 0) {
    $('results').tBodies[0].replaceChildren(...rows);
    $('hdds').replaceChildren(...r.hdds.map((h) => {
      const li = element('li', t('HDD：{0}', h.name) + ' ');
      li.append(hddLink(h.code), ' ', ...badges(h), element('div', t('担当 {0}、{1}', h.owner, place(h)), 'meta'));
      return li;
    }));
    if (rows.length) rows[0].tabIndex = 0;
  } else {
    $('results').tBodies[0].append(...rows);
  }
  shown += rows.length;
  $('results').hidden = shown === 0;
  $('results-card').hidden = shown === 0;
  $('tips').hidden = current.q.trim() !== '';
  $('more').hidden = rows.length < 50 || (!r.over && shown >= r.count);
  $('more').disabled = false;
  paint(current.q);
  showCounts(r);
  save();
}

// HDDの画面から戻ったときに、同じ結果を出すための控え。この窓の中だけに置き、ログアウトで消す
function save() {
  const values = Object.fromEntries(FIELDS.map((id) => [id, $(id).value]));
  sessionStorage.setItem(SAVED_SEARCH, JSON.stringify({ ...values, backup: $('backup').checked }));
}

function restore() {
  const back = location.hash === '#back' || performance.getEntriesByType('navigation')[0]?.type === 'back_forward';
  const saved = back && sessionStorage.getItem(SAVED_SEARCH);
  if (!saved) return;
  const values = JSON.parse(saved);
  for (const id of FIELDS) $(id).value = values[id] || '';
  $('backup').checked = values.backup === true;
  if (values['hdd-name'] || values.hdd || values.owner) document.querySelector('.options details').open = true;
  run(false);
}

function move(to) {
  for (const tr of $('results').tBodies[0].rows) tr.tabIndex = tr === to ? 0 : -1;
  to.focus();
}

$('search').addEventListener('submit', (e) => { e.preventDefault(); run(false); });
$('more').addEventListener('click', () => run(true));
$('backup').addEventListener('change', () => { if ($('q').value.trim()) run(false); });
$('backup-toggle').addEventListener('click', () => { $('backup').checked = !$('backup').checked; run(false); });
$('clear').addEventListener('click', () => {
  for (const id of ['hdd-name', 'hdd', 'owner']) $(id).value = '';
  run(false);
});

// キーボード：検索の欄から↓で結果へ。結果の中は↑↓で移動し、EnterでそのHDDを開く
$('q').addEventListener('keydown', (e) => {
  const first = $('results').tBodies[0].rows[0];
  if (e.key !== 'ArrowDown' || e.isComposing || !first) return;
  e.preventDefault();
  move(first);
});
$('results').addEventListener('keydown', (e) => {
  const tr = e.target;
  if (tr.tagName !== 'TR') return;
  if (e.key === 'Enter') tr.querySelector('a.code').click();
  else if (e.key === 'ArrowDown' && tr.nextElementSibling) move(tr.nextElementSibling);
  else if (e.key === 'ArrowUp' && tr.previousElementSibling) move(tr.previousElementSibling);
  else if (e.key === 'ArrowUp') $('q').focus();
  else return;
  e.preventDefault();
});

restore();
