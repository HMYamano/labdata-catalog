// 画面で共通に使う処理。通信先は、このサーバーだけ。

import { t } from './words.js';

export const $ = (id) => document.getElementById(id);

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function api(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content,
      },
      body: JSON.stringify(body || {}),
    });
  } catch {
    throw new ApiError(t('サーバーにつながりません。'), 0);
  }
  let data = null;
  try { data = await response.json(); } catch { /* 下で扱う */ }
  if (!response.ok || data === null) {
    const message = response.status === 401 ? t('ログインの期限が切れました。もう一度ログインしてください。')
      : (data && data.error) || t('サーバーでエラーが起きました（{0}）。', response.status);
    throw new ApiError(message, response.status);
  }
  return data;
}

export const formatInt = (n) => Number(n).toLocaleString(document.documentElement.lang);

export function formatBytes(n) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return (i === 0 ? String(v) : v.toFixed(1)) + ' ' + units[i];
}

export function formatDate(ms) {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return t('不明');
  const p = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

// 文字は必ず textContent で入れる（ファイル名をHTMLとして解釈させない）
export function element(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (className) e.className = className;
  return e;
}

export function fillList(ul, items) {
  ul.replaceChildren(...items.map((t) => element('li', t)));
}

export function fillInfo(table, rows) {
  table.replaceChildren(...rows.map(([label, value]) => {
    const tr = element('tr');
    tr.append(element('th', label), element('td', value));
    return tr;
  }));
}
