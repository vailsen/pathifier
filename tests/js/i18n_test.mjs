// The English catalogue of the browser modules: every tr("…"), tr`…` and template text has an
// entry, placeholders fit. Run: node --import ./tests/js/register.mjs tests/js/i18n_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";

const DIR = new URL("../../app/static/js/", import.meta.url);
globalThis.PF_LANG = "en";
const { tr, tpl, mapTemplate, LANG, DEC } = await import("/static/js/pathifier_i18n.js");
const { default: EN } = await import("/static/js/pathifier_lang_en.js");

assert.equal(LANG, "en");
assert.equal(DEC, ".");

// the key of a tagged template whose text starts at `at` (after the backtick)
function taggedKey(src, at) {
  let key = "", n = 0;
  for (let i = at; src[i] !== "`"; i++) {
    if (src[i] === "$" && src[i + 1] === "{") {
      let depth = 1;
      for (i += 2; depth; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
      i--;
      key += `{${n++}}`;
    } else key += src[i];
  }
  return key;
}

const missing = [];
for (const file of fs.readdirSync(DIR).filter((f) => f.endsWith(".js") && !/_lang_|_i18n/.test(f))) {
  const src = fs.readFileSync(new URL(file, DIR), "utf8");
  const keys = [...src.matchAll(/(?<![\w.])tr\(("(?:[^"\\]|\\.)*")/g)].map((m) => JSON.parse(m[1]));
  for (const m of src.matchAll(/(?<![\w.])tr`/g)) keys.push(taggedKey(src, m.index + 3));
  for (const key of keys) if (!Object.hasOwn(EN, key)) missing.push(`${file}: ${key}`);
  assert.ok(!/\b(const|let|var) tr\b/.test(src), `${file}: a local variable hides tr()`);
  // German left over in the templates (umlauts and everyday words give it away)
  for (const m of src.matchAll(/tpl\((?:\/\*.*?\*\/\s*)?`((?:[^`\\]|\\.|`(?=[^,)]))*?)`\)/g)) {
    mapTemplate(m[1], (key) => {
      if (!Object.hasOwn(EN, key) && !key.includes("{{") && /[äöüßÄÖÜ]|\b(und|der|die|das|nicht|ohne|mit|von|für|auf|zurück)\b/i.test(key))
        missing.push(`${file} (template): ${key}`);
      return null;
    });
  }
}
assert.deepEqual(missing, []);

for (const [key, text] of Object.entries(EN)) {
  const fields = (s) => new Set(s.match(/\{\d+\}/g) || []);
  for (const f of fields(text)) assert.ok(fields(key).has(f), `${key} -> ${text}`);
}

assert.equal(tr("Ganz unbekannt§x"), "Ganz unbekannt");
assert.equal(tr`${3} Jahre`, "3 years");
assert.equal(tpl(`<b title="Zurücksetzen">{{ n }}</b>`), `<b title="Reset">{{ n }}</b>`);
console.log("ok");
