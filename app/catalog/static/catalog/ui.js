// どの画面でも使う、小さな動き。通信はしない。

import { t } from './words.js';

export const SAVED_SEARCH = 'labdata-search'; // 検索の画面に戻ったときのための控え（この窓の中だけ）

export async function copy(button, text) {
  const label = button.textContent;
  button.disabled = true;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = t('コピーしました');
  } catch {
    button.textContent = t('コピーできません');
  }
  setTimeout(() => { button.textContent = label; button.disabled = false; }, 1200);
}

document.addEventListener('click', (e) => {
  const button = e.target.closest('[data-copy]');
  if (button) copy(button, button.dataset.copy);
});

// 「/」で検索の欄へ
document.addEventListener('keydown', (e) => {
  if (e.key !== '/' || e.ctrlKey || e.altKey || e.metaKey || e.target.closest('input, select, textarea')) return;
  const box = document.getElementById('q');
  e.preventDefault();
  if (box) { box.focus(); box.select(); } else if (document.querySelector('nav a[href="/"]')) location.href = '/';
});

// 検索のあとなら、HDDの画面に「検索結果に戻る」を出す
const back = document.getElementById('back');
if (back && sessionStorage.getItem(SAVED_SEARCH)) back.hidden = false;

// ログアウトしたあとの人に、前の人の検索語を見せない
if (location.pathname === '/login') sessionStorage.removeItem(SAVED_SEARCH);
