// Interface language. The German text in the code is the key; other languages come from a
// catalogue (pathifier_lang_<lang>.js, loaded only when needed). Missing entries stay German.
//
//   tr("Alle zeigen")             plain text
//   tr`${n} Touren`               text with values: key "{0} Touren"
//   tpl(`<div>Zeitraum</div>`)    a Vue template: texts, attributes and quoted literals
//
// The language is fixed for the lifetime of a page (<html lang>, set by app/i18n.py), so tr()
// also works in module constants. Two meanings of one German word: tr("Ziel§goal") - the
// part from § on only tells the keys apart.

const html = typeof document === "undefined" ? null : document.documentElement;
export const LANG = (html?.lang || globalThis.PF_LANG || "de").slice(0, 2);
export const LOCALE = { de: "de-DE", en: "en-GB" }[LANG] ?? "en-GB";

const CATALOGUE = LANG === "de" ? {} : (await import("/static/js/pathifier_lang_en.js")).default;

const german = (key) => key.replace(/§\w+$/, "");
const has = (key) => Object.hasOwn(CATALOGUE, key);
const fill = (text, values) => text.replace(/\{(\d+)\}/g, (m, i) => (i in values ? String(values[i]) : m));

export function tr(text, ...values) {
  if (Array.isArray(text)) {
    const key = text.reduce((out, part, i) => `${out}{${i - 1}}${part}`);
    return fill(has(key) ? CATALOGUE[key] : german(key), values);
  }
  if (typeof text !== "string") return text;
  const out = has(text) ? CATALOGUE[text] : german(text);
  return values.length ? fill(out, values) : out;
}

// decimal sign: `v.toFixed(1).replace(".", DEC)`
export const DEC = LANG === "de" ? "," : ".";

// month of a short date: 03.05.2026, but 03 May 2026 (03/05 reads as March in half the world)
export const SHORT_MONTH = LANG === "de" ? "2-digit" : "short";

// ---- Vue templates -------------------------------------------------------------------

const norm = (s) => s.replace(/\s+/g, " ").trim();
const LITERAL = /'((?:[^'\\]|\\.)*)'|`((?:[^`\\]|\\.)*)`/g;

// expression in a directive or {{ }}: quoted literals; `${a} km` has the key "${a} km"
function expression(code, lookup) {
  return code.replace(LITERAL, (whole, quoted, template) => {
    const text = quoted ?? template;
    const out = lookup(text);
    if (out != null) {
      const q = quoted != null ? "'" : "`";
      return q + (quoted != null ? out.replace(/'/g, "\\'") : out).replace(/"/g, "&quot;") + q;
    }
    if (template == null) return whole;
    return "`" + template.replace(/\$\{([^{}]*)\}/g, (m, e) => "${" + expression(e, lookup) + "}") + "`";
  });
}

function textNode(text, lookup) {
  const key = norm(text);
  if (!key) return text;
  const out = lookup(key);
  if (out != null) {
    const lead = /^\s*/.exec(text)[0], tail = /\s*$/.exec(text)[0];
    return lead + out + tail;
  }
  return text.replace(/\{\{([\s\S]*?)\}\}/g, (m, e) => `{{${expression(e, lookup)}}}`);
}

const TAG = /<!--[\s\S]*?-->|<\/?[a-zA-Z][^\s/>]*(?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>"']+))?|\s*\/(?!>))*\s*\/?>/g;
const ATTR = /(\s)([^\s=>/"]+)(\s*=\s*)"([^"]*)"/g;

// never text, whatever the catalogue says
const SKIP = new Set(["class", "style", "icon", "name", "type", "color", "size", "ref", "key", "align", "anchor", "self"]);

function tag(source, lookup) {
  if (source.startsWith("<!--") || source.startsWith("</")) return source;
  return source.replace(ATTR, (whole, space, name, eq, value) => {
    if (SKIP.has(name.replace(/^:/, ""))) return whole;
    const dynamic = /^[:@#]|^v-/.test(name);
    if (dynamic) return `${space}${name}${eq}"${expression(value, lookup)}"`;
    const out = lookup(norm(value));
    return out == null ? whole : `${space}${name}${eq}"${out.replace(/"/g, "&quot;")}"`;
  });
}

// every text of a template goes through `lookup(key)` -> translation or null (keep)
export function mapTemplate(source, lookup) {
  let out = "", at = 0;
  for (const m of source.matchAll(TAG)) {
    out += textNode(source.slice(at, m.index), lookup) + tag(m[0], lookup);
    at = m.index + m[0].length;
  }
  return out + textNode(source.slice(at), lookup);
}

export function tpl(source) {
  return LANG === "de" ? source : mapTemplate(source, (key) => (has(key) ? CATALOGUE[key] : null));
}
