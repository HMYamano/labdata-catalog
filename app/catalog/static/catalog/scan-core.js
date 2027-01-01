// P6：フォルダの読み取り。通信はしない。HDDには書き込まない。

import { t } from './words.js';

export const MAX_DEPTH = 64; // リンクの循環への備え
const PROBE_INTERVAL_MS = 500;

// OSの管理ファイル（仕様書第3節）。小文字で比べる
const EXCLUDED = new Set([
  'system volume information', '$recycle.bin', 'recycler', 'thumbs.db', 'ehthumbs.db', 'desktop.ini',
  '.ds_store', '.spotlight-v100', '.trashes', '.fseventsd', '.temporaryitems', '.documentrevisions-v100',
]);

export const isExcluded = (name) => EXCLUDED.has(name.toLowerCase());

const REASONS = {
  NoModificationAllowedError: t('権限がない可能性があります'),
  NotAllowedError: t('権限がない可能性があります'),
  NotFoundError: t('見つかりません。パスが長すぎるか、途中で消えた可能性があります'),
  NotReadableError: t('読み取りに失敗しました'),
  InvalidName: t('名前に、正しくない文字が入っています'),
  DepthLimit: t('{0}階層より深いため、読みませんでした', MAX_DEPTH),
};

export const explainError = (name) => REASONS[name] || t('読めませんでした（{0}）', name);

const errorName = (err) => {
  const name = err && err.name ? String(err.name) : '';
  return /^[A-Za-z]{1,50}$/.test(name) ? name : 'Error';
};

// 選んだフォルダ自体が、まだ読めるか。読めなければ、HDDが外れたとみなす
async function rootIsAlive(root) {
  try {
    for await (const _ of root.entries()) break; // eslint-disable-line no-unused-vars
    return true;
  } catch {
    return false;
  }
}

// 結果の status：done（最後まで読んだ）、stopped（中止）、disconnected（途中で読めなくなった）
export async function scanFolder(root, { shouldStop = () => false, onProgress = () => {} } = {}) {
  const r = { status: 'done', files: [], folders: 0, bytes: 0, excluded: 0, unreadable: [] };
  let lastProbe = -Infinity;

  const failed = async (path, kind, err) => {
    r.unreadable.push({ path, kind, error: errorName(err) });
    if (performance.now() - lastProbe >= PROBE_INTERVAL_MS) {
      lastProbe = performance.now();
      if (!(await rootIsAlive(root))) r.status = 'disconnected';
    }
  };

  const stack = [{ handle: root, path: '', depth: 0 }];
  while (stack.length > 0 && r.status === 'done') {
    const dir = stack.pop();
    try {
      for await (const [name, child] of dir.handle.entries()) {
        if (shouldStop()) r.status = 'stopped';
        if (r.status !== 'done') break;
        if (isExcluded(name)) { r.excluded += 1; continue; }
        const path = dir.path === '' ? name : dir.path + '/' + name;
        const depth = dir.depth + 1;
        if (child.kind === 'directory') {
          r.folders += 1;
          if (depth >= MAX_DEPTH) r.unreadable.push({ path, kind: 'folder', error: 'DepthLimit' });
          else stack.push({ handle: child, path, depth });
        } else {
          try {
            const file = await child.getFile(); // 情報だけを取る。中身は読まない
            r.files.push([path, file.size, Math.trunc(file.lastModified)]);
            r.bytes += file.size;
          } catch (err) {
            await failed(path, 'file', err);
          }
        }
        onProgress(r);
      }
    } catch (err) {
      if (dir.path === '') r.status = 'disconnected';
      else await failed(dir.path, 'folder', err);
    }
  }
  if (shouldStop() && r.status === 'done' && stack.length > 0) r.status = 'stopped';
  if (r.status === 'done' && r.unreadable.length > 0 && !(await rootIsAlive(root))) r.status = 'disconnected';
  return r;
}

const NOT_LIST = t('スキャナーで作った一覧ではありません。「HDD一覧-」で始まるファイルを選んでください。');
const BROKEN_LIST = t('一覧ファイルが最後まで保存されていないか、壊れています。もう一度読み取ってください。');

// スキャナー（scanner/labdata_scan.py）が作った一覧ファイルを読む。結果の形は scanFolder と同じ
export async function parseList(file, { shouldStop = () => false, onProgress = () => {} } = {}) {
  const r = { status: 'done', files: [], folders: 0, bytes: 0, excluded: 0, unreadable: [], links: 0, created: 0, name: '' };
  let started = false;
  let end = null;
  const line = (text) => {
    if (text.trim() === '') return;
    let v;
    try { v = JSON.parse(text); } catch { throw new Error(started ? BROKEN_LIST : NOT_LIST); }
    if (!started) {
      if (!v || v.format !== 'labdata-list' || v.version !== 1) throw new Error(NOT_LIST);
      started = true;
      r.created = v.created;
      r.name = String(v.name || '');
    } else if (Array.isArray(v) && typeof v[0] === 'string') {
      r.files.push(v);
      r.bytes += v[1];
      onProgress(r);
    } else if (v && v.end === true) {
      end = v;
    } else if (v && typeof v.path === 'string') {
      r.unreadable.push(v);
    } else {
      throw new Error(BROKEN_LIST);
    }
  };
  const reader = file.stream().pipeThrough(new TextDecoderStream()).getReader();
  let rest = '';
  for (;;) {
    if (shouldStop()) {
      await reader.cancel();
      r.status = 'stopped';
      return r;
    }
    const { value, done } = await reader.read();
    if (done) break;
    const lines = (rest + value).split('\n');
    rest = lines.pop();
    lines.forEach(line);
  }
  line(rest);
  if (!started) throw new Error(NOT_LIST);
  if (!end || end.files !== r.files.length || end.unreadable !== r.unreadable.length) throw new Error(BROKEN_LIST);
  return Object.assign(r, { folders: end.folders, excluded: end.excluded, links: end.links });
}

// 一覧を、件数と文字数の両方で区切る
export function makeChunks(files, maxFiles = 2000, maxChars = 1000000) {
  const chunks = [];
  let chunk = [];
  let chars = 0;
  for (const f of files) {
    if (chunk.length > 0 && (chunk.length >= maxFiles || chars + f[0].length > maxChars)) {
      chunks.push(chunk);
      chunk = [];
      chars = 0;
    }
    chunk.push(f);
    chars += f[0].length;
  }
  if (chunk.length > 0) chunks.push(chunk);
  return chunks;
}
