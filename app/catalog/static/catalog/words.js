// 画面の言語（決定021）。もとの文は日本語。ほかの言語は lang-*.js に置く。訳がなければ日本語のまま出す。

import en from './lang-en.js';

const words = { en }[document.documentElement.lang] || {};

export const t = (text, ...values) => (words[text] ?? text).replace(/\{(\d)\}/g, (_, i) => values[i]);
