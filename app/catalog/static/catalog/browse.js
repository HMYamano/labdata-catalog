// フォルダで見る（決定020）。フォルダの名前は本文で送り、URLにもブラウザの履歴にも残さない。

import { $, api, element, formatBytes, formatDate, formatInt } from './common.js';
import { t } from './words.js';

const visited = []; // 見た場所。ブラウザの履歴には、この中の番号だけを入れる
let latest = 0; // 古い応答が、新しい応答を上書きしないための番号
let here = null;
let answer = null;

function openButton(text, where, className) {
  const b = element('button', text, className);
  b.type = 'button';
  b.addEventListener('click', () => go(where));
  return b;
}

function line(first, size, date) {
  const tr = element('tr');
  const name = element('td');
  name.append(...first);
  const s = element('td', size, 'nowrap');
  const d = element('td', date, 'nowrap');
  if (size) s.dataset.label = t('大きさ');
  if (date) d.dataset.label = t('更新');
  tr.append(name, s, d);
  return tr;
}

const inside = (name) => (here.path ? here.path + '/' : '') + name;

function rows(r) {
  if (!r.scope) {
    return r.scopes.map((s) => line([openButton(s.name, { ...here, scope: s.id }, 'folder')], t('{0}件', formatInt(s.files)), ''));
  }
  const list = r.folders.map((f) => line([openButton(f.name, { ...here, path: inside(f.name) }, 'folder')], t('{0}件', formatInt(f.files)), ''));
  list.push(...r.unreadable.map((n) => line([element('span', n, 'path'), ' ', element('span', t('読めなかった場所'), 'badge warn')], '', '')));
  for (const f of r.files) {
    const b = element('button', t('パスをコピー'), 'copy');
    b.type = 'button';
    b.dataset.copy = f.path;
    const first = [element('span', f.name, 'file'), ' '];
    if (f.carried) first.push(element('span', t('前回の情報'), 'badge warn'), ' ');
    list.push(line([...first, b], formatBytes(f.size), formatDate(f.mtime)));
  }
  return list;
}

function crumbs(r) {
  const top = { hdd: here.hdd, scope: null, path: '' };
  const list = [[t('最初のフォルダ'), top]];
  if (r.scopes.length > 1 && r.scope) list.push([r.scope.name, { ...top, scope: here.scope }]);
  const parts = here.path ? here.path.split('/') : [];
  parts.forEach((name, i) => list.push([name, { ...here, path: parts.slice(0, i + 1).join('/') }]));
  const up = openButton(t('↑ 1つ上へ'), (list.at(-2) || list[0])[1], 'small');
  up.id = 'up';
  up.disabled = list.length < 2;
  $('crumbs').replaceChildren(up, ...list.flatMap(([name, where], i) => {
    const last = i === list.length - 1;
    const e = last ? element('strong', name) : openButton(name, where, 'link');
    return i ? [element('span', '›', 'meta'), e] : [e];
  }));
}

function summary(r) {
  if (!r.scope) return t('範囲に分けて登録されています。見たい範囲を選んでください。');
  const parts = [];
  if (r.folder_count) parts.push(t('フォルダ {0}個', formatInt(r.folder_count)));
  if (r.file_count) parts.push(t('ファイル {0}件', formatInt(r.file_count)));
  return t('{0}（{1} に確認した内容）', parts.join(t('、')) || t('何もありません'), formatDate(r.checked_at).slice(0, 10));
}

async function show(more, focus) {
  latest += 1;
  const id = latest;
  const offset = more ? answer.next : 0;
  $('more').disabled = true;
  if (!more) $('status').textContent = t('読み込んでいます。');
  let r;
  try {
    r = await api('/api/browse', { ...here, offset });
  } catch (e) {
    if (id !== latest) return;
    $('status').textContent = e.status === 404 ? t('このフォルダは見つかりません。一覧が更新された可能性があります。HDDを選び直してください。') : e.message;
    $('more').disabled = false;
    if (!more) { $('items').hidden = true; $('more').hidden = true; }
    return;
  }
  if (id !== latest) return;
  if (more && r.scan !== answer.scan) { show(false); return; } // 途中で一覧が更新された。はじめから出し直す
  answer = r;
  const list = rows(r);
  const body = $('items').tBodies[0];
  if (more) body.append(...list);
  else {
    body.replaceChildren(...list);
    $('opened').hidden = false;
    $('drive-name').textContent = r.hdd_name;
    $('drive-link').href = '/hdds/' + encodeURIComponent(r.hdd);
    for (const b of document.querySelectorAll('#drives button')) {
      if (b.dataset.hdd === r.hdd) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
    }
    crumbs(r);
  }
  $('items').hidden = body.rows.length === 0;
  $('status').textContent = summary(r);
  $('more').hidden = r.next === null;
  $('more').disabled = false;
  if (more) list[0]?.querySelector('button')?.focus();
  else if (focus) (body.querySelector('button.folder') || $('up')).focus();
}

function go(where) {
  here = where;
  visited.push(where);
  history.pushState(visited.length - 1, '');
  show(false, true);
}

window.addEventListener('popstate', (e) => {
  const where = visited[e.state];
  if (where) { here = where; show(false, true); } else location.reload(); // 読み込み直した前の番号は、もう使えない
});

if ($('drives')) {
  $('drives').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (b) go({ hdd: b.dataset.hdd, scope: null, path: '' });
  });
  $('more').addEventListener('click', () => show(true));
  $('narrow').addEventListener('input', () => {
    const words = $('narrow').value.normalize('NFKC').toLowerCase().split(/\s+/).filter(Boolean);
    let left = 0;
    for (const b of document.querySelectorAll('#drives button')) {
      const hit = words.every((w) => b.dataset.find.includes(w));
      b.parentElement.hidden = !hit;
      if (hit) left += 1;
    }
    $('no-drive').hidden = left > 0;
  });
  // キーボード：↑↓でフォルダを選び、Enterで開く。Backspaceで1つ上へ
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.target.closest('input, select, textarea')) return;
    if (e.key === 'Backspace' && $('up') && !$('up').disabled) { e.preventDefault(); $('up').click(); return; }
    const group = e.target.closest('#drives, #items');
    if (!group || !['ArrowDown', 'ArrowUp'].includes(e.key)) return;
    const list = [...group.querySelectorAll('button')].filter((b) => b.checkVisibility());
    const next = list[list.indexOf(e.target) + (e.key === 'ArrowDown' ? 1 : -1)];
    if (next) { e.preventDefault(); next.focus(); }
  });
  const start = document.querySelector('.browse').dataset.start;
  visited.push(start ? { hdd: start, scope: null, path: '' } : null);
  history.replaceState(0, '');
  if (start) { here = visited[0]; show(false); }
}
