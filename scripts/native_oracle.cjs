'use strict';

const vm = require('node:vm');

function takeDeclaration(html, name) {
  const marker = `const ${name} =`;
  const start = html.indexOf(marker);
  if (start < 0) throw new Error(`Native declaration not found: ${name}`);

  let quote = '';
  let escaped = false;
  let lineComment = false;
  let blockComment = false;
  for (let i = start; i < html.length; i += 1) {
    const ch = html[i];
    const next = html[i + 1];

    if (lineComment) {
      if (ch === '\n' || ch === '\r') lineComment = false;
      continue;
    }
    if (blockComment) {
      if (ch === '*' && next === '/') {
        blockComment = false;
        i += 1;
      }
      continue;
    }
    if (quote) {
      if (escaped) {
        escaped = false;
      } else if (ch === '\\') {
        escaped = true;
      } else if (ch === quote) {
        quote = '';
      }
      continue;
    }
    if (ch === '/' && next === '/') {
      lineComment = true;
      i += 1;
      continue;
    }
    if (ch === '/' && next === '*') {
      blockComment = true;
      i += 1;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === '`') {
      quote = ch;
      continue;
    }
    if (ch === ';') return html.slice(start, i + 1);
  }
  throw new Error(`Native declaration is unterminated: ${name}`);
}

function takeFunction(html, name, nextName) {
  const startMarker = `function ${name}`;
  const endMarker = `\n    function ${nextName}`;
  const start = html.indexOf(startMarker);
  const end = start < 0 ? -1 : html.indexOf(endMarker, start + startMarker.length);
  if (start < 0 || end < 0) {
    throw new Error(`Native function fragment not found: ${name}`);
  }
  return html.slice(start, end).trim();
}

function makeNativeContext(html) {
  if (typeof html !== 'string' || html.length === 0) {
    throw new TypeError('native oracle requires the upstream builder HTML string');
  }

  const previewNodes = Object.create(null);
  const context = {
    state: null,
    el(id) {
      if (!previewNodes[id]) {
        previewNodes[id] = { value: '', hidden: false, textContent: '' };
      }
      return previewNodes[id];
    },
    renderProof() {},
  };
  const vmContext = vm.createContext(context, { name: 'native-builder-oracle' });
  const source = [
    takeDeclaration(html, 'PROMPT_DATA'),
    takeDeclaration(html, 'ANTI_DEFENSIVE_TASKS'),
    takeDeclaration(html, 'ANTI_DEFENSIVE_DEFAULT'),
    takeDeclaration(html, 'PAPER_PRESETS'),
    takeDeclaration(html, 'UI_TEXT'),
    takeFunction(html, 'currentDataset', 'currentTask'),
    takeFunction(html, 'currentTask', 'syncUrl'),
    takeFunction(html, 'extractPlaceholders', 'renderChrome'),
    takeFunction(html, 'updatePreview', 'loadSample'),
  ].join('\n\n');
  vm.runInContext(source, vmContext, { timeout: 10000 });

  const catalog = vm.runInContext(`({
    zh: {
      tasks: PROMPT_DATA.zh.tasks.map((task) => task.id),
      presets: PAPER_PRESETS.zh.map((preset) => preset.id),
    },
    en: {
      tasks: PROMPT_DATA.en.tasks.map((task) => task.id),
      presets: PAPER_PRESETS.en.map((preset) => preset.id),
    },
  })`, vmContext);

  return { context, previewNodes, catalog };
}

function assertLanguage(catalog, lang) {
  if ((lang !== 'zh' && lang !== 'en') || !catalog[lang]) {
    throw new RangeError(`Unsupported language: ${String(lang)}`);
  }
}

function assertSelection(catalog, lang, selectedId, preset) {
  assertLanguage(catalog, lang);
  if (!catalog[lang].tasks.includes(selectedId)) {
    throw new RangeError(`Unknown native task: ${String(selectedId)}`);
  }
  if (!catalog[lang].presets.includes(preset)) {
    throw new RangeError(`Unknown native preset: ${String(preset)}`);
  }
}

function nativeFields(native, lang, selectedId) {
  assertSelection(native.catalog, lang, selectedId, 'general');
  native.context.state = {
    lang,
    selectedId,
    preset: 'general',
    includeExtra: false,
    rawPasteMode: false,
    rawPasteText: '',
    fieldValues: {},
    rawPreviewMode: false,
    lastFinalPrompt: '',
  };
  const result = vm.runInContext(`({
    taskId: currentTask().id,
    fields: extractPlaceholders(currentTask().template),
  })`, native.context);
  if (result.taskId !== selectedId) {
    throw new Error(`Native task fallback detected for ${lang}/${selectedId}`);
  }
  return Array.from(result.fields, (field) => ({
    key: field.key,
    ["token"]: field.token,
    label: field.label,
    hint: field.hint,
    multiline: field.multiline,
  }));
}

function makeStructuralValues(fields, lang, selectedId) {
  const out = {};
  fields.forEach((field, index) => {
    out[field.key] = [
      `  ${lang}/${selectedId}/${field.key} · synthetic row ${index + 1}  `,
      '第二行\tUnicode 中文 Ω🙂',
      '{{synthetic_placeholder}} --- synthetic delimiter ---',
      "$& / $1 / $` / $'",
    ].join('\n');
  });
  return out;
}

const RAW_COMPLEX = [
  '  raw paste first line · Unicode 中文 Ω🙂 · $& / $1 / $` / $\'  ',
  'second line\twith spaces and a literal {{raw_placeholder}}',
  '--- synthetic delimiter ---',
  'final line  ',
].join('\n');

function makeOracle(html) {
  const native = makeNativeContext(html);
  const languages = ['zh', 'en'];
  for (const lang of languages) {
    if (native.catalog[lang].tasks.length !== 43) {
      throw new Error(`Expected 43 native tasks for ${lang}, got ${native.catalog[lang].tasks.length}`);
    }
    if (native.catalog[lang].presets.length !== 4) {
      throw new Error(`Expected 4 native presets for ${lang}, got ${native.catalog[lang].presets.length}`);
    }
    if (new Set(native.catalog[lang].tasks).size !== 43) {
      throw new Error(`Duplicate native task id in ${lang}`);
    }
    if (new Set(native.catalog[lang].presets).size !== 4) {
      throw new Error(`Duplicate native preset id in ${lang}`);
    }
  }

  const fieldCache = new Map();
  const getFields = (lang, selectedId) => {
    const cacheKey = `${lang}|${selectedId}`;
    if (!fieldCache.has(cacheKey)) {
      fieldCache.set(cacheKey, nativeFields(native, lang, selectedId));
    }
    return fieldCache.get(cacheKey);
  };

  const cases = [];
  for (const lang of languages) {
    for (const selectedId of native.catalog[lang].tasks) {
      const fields = getFields(lang, selectedId);
      const emptyFields = {};
      fields.forEach((field) => { emptyFields[field.key] = ''; });
      const complexFields = makeStructuralValues(fields, lang, selectedId);
      for (const preset of native.catalog[lang].presets) {
        for (const includeExtra of [false, true]) {
          cases.push({
            lang,
            selectedId,
            preset,
            includeExtra,
            rawPasteMode: false,
            rawPasteText: '',
            fieldValues: { ...emptyFields },
          });
          cases.push({
            lang,
            selectedId,
            preset,
            includeExtra,
            rawPasteMode: false,
            rawPasteText: '',
            fieldValues: { ...complexFields },
          });
          cases.push({
            lang,
            selectedId,
            preset,
            includeExtra,
            rawPasteMode: true,
            rawPasteText: '',
            fieldValues: {},
          });
          cases.push({
            lang,
            selectedId,
            preset,
            includeExtra,
            rawPasteMode: true,
            rawPasteText: RAW_COMPLEX,
            fieldValues: {},
          });
        }
      }
    }
  }

  function fields(lang, selectedId) {
    return getFields(lang, selectedId).map((field) => ({ ...field }));
  }

  function render(input) {
    if (!input || typeof input !== 'object' || Array.isArray(input)) {
      throw new TypeError('render(state) requires a state object');
    }
    const required = [
      'lang', 'selectedId', 'preset', 'includeExtra',
      'rawPasteMode', 'rawPasteText', 'fieldValues',
    ];
    for (const key of required) {
      if (!(key in input)) throw new TypeError(`render(state) missing ${key}`);
    }
    assertSelection(native.catalog, input.lang, input.selectedId, input.preset);
    if (typeof input.includeExtra !== 'boolean') throw new TypeError('includeExtra must be boolean');
    if (typeof input.rawPasteMode !== 'boolean') throw new TypeError('rawPasteMode must be boolean');
    if (typeof input.rawPasteText !== 'string') throw new TypeError('rawPasteText must be a string');
    if (!input.fieldValues || typeof input.fieldValues !== 'object' || Array.isArray(input.fieldValues)) {
      throw new TypeError('fieldValues must be an object');
    }

    const fieldValues = {};
    for (const [key, value] of Object.entries(input.fieldValues)) {
      if (typeof value !== 'string') throw new TypeError(`fieldValues.${key} must be a string`);
      fieldValues[key] = value;
    }
    native.context.state = {
      lang: input.lang,
      selectedId: input.selectedId,
      preset: input.preset,
      includeExtra: input.includeExtra,
      rawPasteMode: input.rawPasteMode,
      rawPasteText: input.rawPasteText,
      fieldValues,
      rawPreviewMode: false,
      lastFinalPrompt: '',
    };
    for (const key of Object.keys(native.previewNodes)) delete native.previewNodes[key];
    const result = vm.runInContext(`(() => {
      updatePreview();
      return { taskId: currentTask().id, output: el('previewOutput').value };
    })()`, native.context);
    if (result.taskId !== input.selectedId) {
      throw new Error(`Native task fallback detected for ${input.lang}/${input.selectedId}`);
    }
    if (typeof result.output !== 'string') throw new Error('Native updatePreview did not return a string');
    return result.output;
  }

  return { cases, render, fields };
}

module.exports = makeOracle;
