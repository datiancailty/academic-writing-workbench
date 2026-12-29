(function (root) {
  "use strict";

  // Fixed limits keep local parsing bounded even when a user selects a malformed
  // or highly-compressed file.  The module never truncates parsed content: it
  // reports an error when a limit would be exceeded.
  const MAX_INPUT_BYTES = 32 * 1024 * 1024;
  const MAX_TEXT_CHARS = 4 * 1024 * 1024;
  const MAX_DOCX_XML_BYTES = 8 * 1024 * 1024;
  const MAX_DOCX_XML_CHARS = 8 * 1024 * 1024;
  const MAX_PDF_STREAM_BYTES = 4 * 1024 * 1024;
  const MAX_PDF_OUTPUT_CHARS = 4 * 1024 * 1024;
  const MAX_PDF_STREAMS = 4096;
  const MAX_CSV_ROWS = 100000;
  const MAX_CSV_COLUMNS = 512;
  const MAX_CSV_CELL_CHARS = 200000;
  const MAX_ZIP_ENTRIES = 2048;

  const NUMERIC_RE = /^[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?$/;

  function isEnglish(lang) {
    return String(lang || "zh").toLowerCase().startsWith("en");
  }

  function message(zh, en, lang) {
    return isEnglish(lang) ? en : zh;
  }

  function fail(zh, en, lang) {
    const error = new Error(message(zh, en, lang));
    error.paperImportFriendly = true;
    throw error;
  }

  function ensureOutput(text, lang, kind) {
    if (typeof text !== "string") {
      fail("解析结果不是文本。", "The parsed result is not text.", lang);
    }
    if (text.length > MAX_TEXT_CHARS) {
      fail(
        `${kind || "文件"}文本超过本地安全上限，未截断。`,
        `The ${kind || "file"} text exceeds the local safety limit; nothing was truncated.`,
        lang
      );
    }
    return text;
  }

  function getKind(file, lang) {
    if (!file || (typeof file !== "object" && typeof file !== "function")) {
      fail("请选择一个本地文件。", "Please choose one local file.", lang);
    }

    let name = "";
    let type = "";
    try {
      name = typeof file.name === "string" ? file.name.toLowerCase() : "";
      type = typeof file.type === "string" ? file.type.toLowerCase() : "";
    } catch (error) {
      fail("无法读取文件类型。", "Unable to read the file type.", lang);
    }

    if (name.endsWith(".txt") || type === "text/plain") return "txt";
    if (name.endsWith(".md") || name.endsWith(".markdown") || type === "text/markdown") return "md";
    if (name.endsWith(".csv") || type === "text/csv") return "csv";
    if (name.endsWith(".docx") || type === "application/vnd.openxmlformats-officedocument.wordprocessingml.document") {
      return "docx";
    }
    if (name.endsWith(".pdf") || type === "application/pdf") return "pdf";

    fail(
      "不支持的文件类型；仅支持 TXT、MD、CSV、DOCX 或 PDF。",
      "Unsupported file type; only TXT, MD, CSV, DOCX, and PDF are supported.",
      lang
    );
  }

  async function readBytes(file, lang) {
    if (!file || typeof file.arrayBuffer !== "function") {
      fail("无法读取文件内容。", "Unable to read the file contents.", lang);
    }

    let declaredSize;
    try {
      declaredSize = file.size;
    } catch (error) {
      fail("无法读取文件大小。", "Unable to read the file size.", lang);
    }
    if (typeof declaredSize !== "number" || !Number.isFinite(declaredSize) || declaredSize < 0) {
      fail("无法确认文件大小。", "Unable to determine the file size.", lang);
    }
    if (declaredSize > MAX_INPUT_BYTES) {
      fail(
        "文件超过 32 MB 本地解析上限，未读取。",
        "The file exceeds the 32 MB local parsing limit and was not read.",
        lang
      );
    }

    let buffer;
    try {
      buffer = await file.arrayBuffer();
    } catch (error) {
      fail("读取文件失败。", "Unable to read the file.", lang);
    }

    let bytes;
    if (buffer instanceof ArrayBuffer) {
      bytes = new Uint8Array(buffer);
    } else if (ArrayBuffer.isView(buffer)) {
      bytes = new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
    } else {
      fail("文件内容格式无法识别。", "The file contents have an unrecognized format.", lang);
    }
    if (bytes.byteLength > MAX_INPUT_BYTES) {
      fail(
        "文件超过 32 MB 本地解析上限，未截断。",
        "The file exceeds the 32 MB local parsing limit and was not truncated.",
        lang
      );
    }
    return bytes;
  }

  function decodeTextBytes(bytes, lang, maxChars) {
    if (typeof root.TextDecoder !== "function") {
      fail("当前浏览器缺少文本解码器。", "This browser has no text decoder.", lang);
    }

    const limit = Number.isFinite(maxChars) ? maxChars : MAX_TEXT_CHARS;
    let start = 0;
    let decoder;
    let input = bytes;
    try {
      if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
        start = 3;
        decoder = new root.TextDecoder("utf-8", { fatal: true });
      } else if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
        start = 2;
        decoder = new root.TextDecoder("utf-16le", { fatal: true });
      } else if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
        start = 2;
        if (bytes.length % 2 !== 0) {
          fail("UTF-16 文本长度不完整。", "The UTF-16 text has an incomplete code unit.", lang);
        }
        input = new Uint8Array(bytes.length - start);
        for (let i = 0; i < input.length; i += 2) {
          input[i] = bytes[start + i + 1];
          input[i + 1] = bytes[start + i];
        }
        decoder = new root.TextDecoder("utf-16le", { fatal: true });
        start = 0;
      } else {
        decoder = new root.TextDecoder("utf-8", { fatal: true });
      }
    } catch (error) {
      fail("当前文本编码不受支持。", "This text encoding is not supported.", lang);
    }

    let text;
    try {
      text = decoder.decode(input.subarray(start));
    } catch (error) {
      fail("文本不是可识别的 UTF-8/UTF-16 编码。", "The text is not valid UTF-8 or UTF-16.", lang);
    }
    if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    if (text.length > limit) {
      fail(
        "文本超过本地安全上限，未截断。",
        "The text exceeds the local safety limit and was not truncated.",
        lang
      );
    }
    return text;
  }

  function appendCsvChar(state, ch, lang) {
    state.field += ch;
    if (state.field.length > MAX_CSV_CELL_CHARS) {
      fail("CSV 单元格超过本地大小上限。", "A CSV cell exceeds the local size limit.", lang);
    }
  }

  function finishCsvRow(state, rows, lang) {
    if (state.row.length >= MAX_CSV_COLUMNS) {
      fail("CSV 列数超过本地上限。", "The CSV column count exceeds the local limit.", lang);
    }
    state.row.push(state.field);
    if (rows.length >= MAX_CSV_ROWS) {
      fail("CSV 行数超过本地上限。", "The CSV row count exceeds the local limit.", lang);
    }
    rows.push(state.row);
    state.row = [];
    state.field = "";
    state.afterQuote = false;
    state.rowStarted = false;
  }

  function parseCsvRows(text, lang) {
    const rows = [];
    const state = { row: [], field: "", afterQuote: false, rowStarted: false };
    let inQuotes = false;

    for (let i = 0; i < text.length; i++) {
      const ch = text[i];

      if (inQuotes) {
        if (ch === '"') {
          if (text[i + 1] === '"') {
            appendCsvChar(state, '"', lang);
            i++;
          } else {
            inQuotes = false;
            state.afterQuote = true;
          }
        } else {
          appendCsvChar(state, ch, lang);
        }
        continue;
      }

      if (state.afterQuote) {
        if (ch === ",") {
          if (state.row.length >= MAX_CSV_COLUMNS) {
            fail("CSV 列数超过本地上限。", "The CSV column count exceeds the local limit.", lang);
          }
          state.row.push(state.field);
          state.field = "";
          state.afterQuote = false;
          state.rowStarted = true;
        } else if (ch === "\n") {
          finishCsvRow(state, rows, lang);
        } else if (ch === "\r") {
          if (text[i + 1] === "\n") i++;
          finishCsvRow(state, rows, lang);
        } else if (/\s/.test(ch)) {
          appendCsvChar(state, ch, lang);
        } else {
          fail(
            "CSV 引号后出现无效内容，未猜测其含义。",
            "Invalid content follows a CSV quote; its meaning was not guessed.",
            lang
          );
        }
        continue;
      }

      if (ch === '"' && state.field.trim() === "") {
        state.field = "";
        inQuotes = true;
        state.rowStarted = true;
      } else if (ch === ",") {
        if (state.row.length >= MAX_CSV_COLUMNS) {
          fail("CSV 列数超过本地上限。", "The CSV column count exceeds the local limit.", lang);
        }
        state.row.push(state.field);
        state.field = "";
        state.rowStarted = true;
      } else if (ch === "\n") {
        finishCsvRow(state, rows, lang);
      } else if (ch === "\r") {
        if (text[i + 1] === "\n") i++;
        finishCsvRow(state, rows, lang);
      } else {
        appendCsvChar(state, ch, lang);
        state.rowStarted = true;
      }
    }

    if (inQuotes) {
      fail("CSV 引号未闭合，无法安全解析。", "An unclosed CSV quote prevents safe parsing.", lang);
    }
    if (state.afterQuote || state.field.length > 0 || state.row.length > 0 || state.rowStarted) {
      finishCsvRow(state, rows, lang);
    }
    return rows;
  }

  function strictNumber(raw) {
    const value = String(raw == null ? "" : raw).trim();
    if (!value || !NUMERIC_RE.test(value)) return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function escapeMarkdownCell(value) {
    return String(value == null ? "" : value)
      .replace(/\r?\n|\r/g, "↵")
      .replace(/\|/g, "\\|");
  }

  function formatStat(value) {
    if (!Number.isFinite(value)) return "—";
    if (Object.is(value, -0)) return "0";
    const abs = Math.abs(value);
    if (abs !== 0 && (abs < 0.001 || abs >= 1000000000)) return value.toPrecision(6);
    return value.toFixed(3);
  }

  function summarizeCsv(text, lang) {
    const rows = parseCsvRows(text, lang);
    if (!rows.length) {
      return [
        "CSV 统计摘要 / CSV statistical summary",
        "没有可统计的行。 / There are no rows to summarize."
      ].join("\n");
    }

    const headers = rows[0];
    if (!headers.length) {
      return [
        "CSV 统计摘要 / CSV statistical summary",
        "没有可统计的列。 / There are no columns to summarize."
      ].join("\n");
    }
    if (headers.length > MAX_CSV_COLUMNS) {
      fail("CSV 列数超过本地上限。", "The CSV column count exceeds the local limit.", lang);
    }

    const stats = headers.map(() => ({ n: 0, missing: 0, nonNumeric: 0, mean: 0, m2: 0, min: Infinity, max: -Infinity }));
    const dataRows = rows.length - 1;
    for (let r = 1; r < rows.length; r++) {
      const row = rows[r];
      if (row.length > headers.length) {
        fail(
          "CSV 数据行比表头多出列，未静默丢弃多余数据。",
          "A CSV data row has more columns than its header; extra data was not silently discarded.",
          lang
        );
      }
      for (let c = 0; c < headers.length; c++) {
        const cell = c < row.length ? row[c] : "";
        const stat = stats[c];
        if (String(cell).trim() === "") {
          stat.missing++;
          continue;
        }
        const value = strictNumber(cell);
        if (value === null) {
          stat.nonNumeric++;
          continue;
        }
        stat.n++;
        const delta = value - stat.mean;
        stat.mean += delta / stat.n;
        stat.m2 += delta * (value - stat.mean);
        if (value < stat.min) stat.min = value;
        if (value > stat.max) stat.max = value;
      }
    }

    const lines = [
      "CSV 统计摘要 / CSV statistical summary",
      `数据行 N=${dataRows}；列数=${headers.length} / Data rows N=${dataRows}; columns=${headers.length}`,
      "第一行按列名处理；有效值只接受严格十进制或科学计数法，缺失和非数值未填补。 / The first row is treated as headers; only strict decimal or scientific notation counts as numeric, and missing/non-numeric values are not imputed.",
      "",
      "| 列 Column | 有效 n Valid | 缺失 Missing | 非数 Non-numeric | 均值 Mean | 样本标准差 Sample SD (n−1) | 最小 Min | 最大 Max |",
      "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    ];

    for (let c = 0; c < headers.length; c++) {
      const stat = stats[c];
      const header = String(headers[c] || `(未命名列 ${c + 1} / unnamed column ${c + 1})`);
      const sd = stat.n > 1 ? Math.sqrt(stat.m2 / (stat.n - 1)) : NaN;
      lines.push([
        escapeMarkdownCell(header),
        stat.n,
        stat.missing,
        stat.nonNumeric,
        stat.n ? formatStat(stat.mean) : "—",
        stat.n > 1 ? formatStat(sd) : "—",
        stat.n ? formatStat(stat.min) : "—",
        stat.n ? formatStat(stat.max) : "—"
      ].join(" | ").replace(/^/, "| ").concat(" |"));
    }
    return ensureOutput(lines.join("\n"), lang, "CSV");
  }

  async function decompressBytes(bytes, format, limit, lang) {
    if (typeof root.DecompressionStream !== "function" || typeof root.Blob !== "function") {
      fail(
        "当前浏览器不支持离线解压；无法读取该压缩内容。",
        "This browser lacks offline decompression support; the compressed content cannot be read.",
        lang
      );
    }

    let stream;
    try {
      stream = new root.Blob([bytes]).stream().pipeThrough(new root.DecompressionStream(format));
    } catch (error) {
      fail("离线解压初始化失败。", "Offline decompression could not be initialized.", lang);
    }

    const reader = stream.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const item = await reader.read();
        if (item.done) break;
        const chunk = item.value instanceof Uint8Array
          ? item.value
          : new Uint8Array(item.value);
        total += chunk.byteLength;
        if (total > limit) {
          try { await reader.cancel(); } catch (error) { /* best effort */ }
          fail(
            "解压后的内容超过本地安全上限，未截断。",
            "The decompressed content exceeds the local safety limit and was not truncated.",
            lang
          );
        }
        chunks.push(chunk);
      }
    } catch (error) {
      if (error && error.paperImportFriendly) throw error;
      fail("离线解压失败或内容已损坏。", "Offline decompression failed or the content is damaged.", lang);
    }

    const output = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      output.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return output;
  }

  function decodeXmlEntities(value) {
    return String(value).replace(/&(#x[0-9a-f]+|#\d+|lt|gt|quot|apos|amp);/gi, (whole, entity) => {
      const lower = entity.toLowerCase();
      if (lower === "lt") return "<";
      if (lower === "gt") return ">";
      if (lower === "quot") return '"';
      if (lower === "apos") return "'";
      if (lower === "amp") return "&";
      const code = lower.startsWith("#x")
        ? parseInt(lower.slice(2), 16)
        : parseInt(lower.slice(1), 10);
      if (!Number.isFinite(code) || code < 0 || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) {
        return whole;
      }
      try { return String.fromCodePoint(code); } catch (error) { return whole; }
    });
  }

  function extractDocxBody(xml, lang) {
    const pieces = [];
    let totalChars = 0;
    const appendPiece = (piece) => {
      totalChars += piece.length;
      if (totalChars > MAX_TEXT_CHARS) {
        fail("DOCX 正文超过本地安全上限，未截断。", "The DOCX body exceeds the local safety limit and was not truncated.", lang);
      }
      pieces.push(piece);
    };
    const tokenRe = /<w:t\b[^>]*>([\s\S]*?)<\/w:t\s*>|<w:tab\b[^>]*\/?\s*>|<w:(?:br|cr)\b[^>]*\/?\s*>|<\/w:tc\s*>|<\/w:p\s*>/gi;
    let match;
    while ((match = tokenRe.exec(xml)) !== null) {
      if (match[1] !== undefined) appendPiece(decodeXmlEntities(match[1]));
      else if (/^<w:tab/i.test(match[0])) appendPiece("\t");
      else if (/^<w:(?:br|cr)/i.test(match[0])) appendPiece("\n");
      else if (/^<\/w:tc/i.test(match[0])) appendPiece("\t");
      else appendPiece("\n");
    }
    const text = pieces.join("")
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((line) => line.replace(/\t+$/g, ""))
      .join("\n")
      .trim();
    if (!text) {
      fail("DOCX 中没有可读取的正文。", "No readable body text was found in the DOCX.", lang);
    }
    return ensureOutput(text, lang, "DOCX");
  }

  async function extractDocx(bytes, lang) {
    if (bytes.length < 22) {
      fail("DOCX 不是有效的 ZIP 文件。", "The DOCX is not a valid ZIP file.", lang);
    }
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let eocd = -1;
    const start = Math.max(0, bytes.length - 22 - 65535);
    for (let i = bytes.length - 22; i >= start; i--) {
      if (view.getUint32(i, true) !== 0x06054b50) continue;
      const commentLength = view.getUint16(i + 20, true);
      if (i + 22 + commentLength <= bytes.length) {
        eocd = i;
        break;
      }
    }
    if (eocd < 0) {
      fail("无法识别 DOCX 的 ZIP 目录。", "The DOCX ZIP directory could not be recognized.", lang);
    }

    const disk = view.getUint16(eocd + 4, true);
    const directoryDisk = view.getUint16(eocd + 6, true);
    const entriesOnDisk = view.getUint16(eocd + 8, true);
    const entryCount = view.getUint16(eocd + 10, true);
    const directorySize = view.getUint32(eocd + 12, true);
    const directoryOffset = view.getUint32(eocd + 16, true);
    if (disk !== 0 || directoryDisk !== 0 || entriesOnDisk !== entryCount) {
      fail("不支持多磁盘 DOCX 压缩包。", "Multi-disk DOCX archives are not supported.", lang);
    }
    if (entryCount === 0xffff || directorySize === 0xffffffff || directoryOffset === 0xffffffff) {
      fail("不支持 ZIP64 DOCX 压缩包。", "ZIP64 DOCX archives are not supported.", lang);
    }
    if (entryCount > MAX_ZIP_ENTRIES || directoryOffset + directorySize > bytes.length) {
      fail("DOCX ZIP 目录超出本地安全范围。", "The DOCX ZIP directory exceeds the local safety bounds.", lang);
    }

    const nameDecoder = new root.TextDecoder("utf-8", { fatal: false });
    let pointer = directoryOffset;
    const directoryEnd = directoryOffset + directorySize;
    for (let entry = 0; entry < entryCount && pointer < directoryEnd; entry++) {
      if (pointer + 46 > directoryEnd || view.getUint32(pointer, true) !== 0x02014b50) {
        fail("DOCX ZIP 目录条目损坏。", "A DOCX ZIP directory entry is damaged.", lang);
      }
      const flags = view.getUint16(pointer + 8, true);
      const method = view.getUint16(pointer + 10, true);
      const compressedSize = view.getUint32(pointer + 20, true);
      const uncompressedSize = view.getUint32(pointer + 24, true);
      const nameLength = view.getUint16(pointer + 28, true);
      const extraLength = view.getUint16(pointer + 30, true);
      const commentLength = view.getUint16(pointer + 32, true);
      const localOffset = view.getUint32(pointer + 42, true);
      const nameStart = pointer + 46;
      const nameEnd = nameStart + nameLength;
      if (nameEnd + extraLength + commentLength > directoryEnd) {
        fail("DOCX ZIP 目录条目越界。", "A DOCX ZIP directory entry is out of bounds.", lang);
      }
      const name = nameDecoder.decode(bytes.subarray(nameStart, nameEnd));
      if (name === "word/document.xml") {
        if (flags & 1) {
          fail("加密 DOCX 无法在本地离线读取。", "Encrypted DOCX files cannot be read offline.", lang);
        }
        if (uncompressedSize > MAX_DOCX_XML_BYTES || compressedSize > bytes.length) {
          fail("DOCX 正文压缩条目超过本地安全上限。", "The DOCX body entry exceeds the local safety limit.", lang);
        }
        if (localOffset + 30 > bytes.length || view.getUint32(localOffset, true) !== 0x04034b50) {
          fail("DOCX 正文 ZIP 条目损坏。", "The DOCX body ZIP entry is damaged.", lang);
        }
        const localNameLength = view.getUint16(localOffset + 26, true);
        const localExtraLength = view.getUint16(localOffset + 28, true);
        const dataStart = localOffset + 30 + localNameLength + localExtraLength;
        if (dataStart > bytes.length || dataStart + compressedSize > bytes.length) {
          fail("DOCX 正文 ZIP 数据越界。", "The DOCX body ZIP data is out of bounds.", lang);
        }
        const compressed = bytes.subarray(dataStart, dataStart + compressedSize);
        let xmlBytes;
        if (method === 0) xmlBytes = compressed;
        else if (method === 8) xmlBytes = await decompressBytes(compressed, "deflate-raw", MAX_DOCX_XML_BYTES, lang);
        else {
          fail(
            "DOCX 正文使用不支持的 ZIP 压缩方式。",
            "The DOCX body uses an unsupported ZIP compression method.",
            lang
          );
        }
        if (xmlBytes.length > MAX_DOCX_XML_BYTES) {
          fail("DOCX 正文超过本地安全上限。", "The DOCX body exceeds the local safety limit.", lang);
        }
        const xml = decodeTextBytes(xmlBytes, lang, MAX_DOCX_XML_CHARS);
        return extractDocxBody(xml, lang);
      }
      pointer = nameEnd + extraLength + commentLength;
    }
    fail("DOCX 中没有 word/document.xml 正文。", "The DOCX has no word/document.xml body.", lang);
  }

  function indexOfAscii(bytes, needle, from) {
    const start = Math.max(0, from || 0);
    for (let i = start; i <= bytes.length - needle.length; i++) {
      let matched = true;
      for (let j = 0; j < needle.length; j++) {
        if (bytes[i + j] !== needle.charCodeAt(j)) {
          matched = false;
          break;
        }
      }
      if (matched) return i;
    }
    return -1;
  }

  function decodePdfBytes(raw) {
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i) & 0xff;
    if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff && bytes.length % 2 === 0) {
      const little = new Uint8Array(bytes.length - 2);
      for (let i = 0; i < little.length; i += 2) {
        little[i] = bytes[i + 3];
        little[i + 1] = bytes[i + 2];
      }
      try { return new root.TextDecoder("utf-16le", { fatal: true }).decode(little); } catch (error) { return ""; }
    }
    // A BOM-less UTF-16BE string is accepted only when its zero-byte pattern
    // is unambiguous; other custom font encodings remain explicitly warned.
    if (bytes.length >= 4 && bytes.length % 2 === 0) {
      let oddZeros = 0;
      let evenZeros = 0;
      for (let i = 0; i < bytes.length; i += 2) {
        if (bytes[i] === 0) evenZeros++;
        if (bytes[i + 1] === 0) oddZeros++;
      }
      if (evenZeros > bytes.length / 4 && evenZeros >= oddZeros * 2) {
        const little = new Uint8Array(bytes.length);
        for (let i = 0; i < bytes.length; i += 2) {
          little[i] = bytes[i + 1];
          little[i + 1] = bytes[i];
        }
        try { return new root.TextDecoder("utf-16le", { fatal: true }).decode(little); } catch (error) { return ""; }
      }
      if (oddZeros > bytes.length / 4 && oddZeros >= evenZeros * 2) {
        try { return new root.TextDecoder("utf-16le", { fatal: true }).decode(bytes); } catch (error) { return ""; }
      }
    }
    try { return new root.TextDecoder("windows-1252").decode(bytes); } catch (error) { return ""; }
  }

  function skipPdfWhitespace(text, index) {
    let i = index;
    while (i < text.length) {
      const ch = text[i];
      if (/\s/.test(ch)) {
        i++;
      } else if (ch === "%") {
        while (i < text.length && text[i] !== "\n" && text[i] !== "\r") i++;
      } else {
        break;
      }
    }
    return i;
  }

  function pdfDelimiter(ch) {
    return !ch || /[\s\[\]()<>\/{\}%]/.test(ch);
  }

  function readPdfLiteral(text, start) {
    let i = start + 1;
    let depth = 1;
    let raw = "";
    while (i < text.length) {
      const ch = text[i++];
      if (ch === "\\") {
        if (i >= text.length) return { type: "string", value: decodePdfBytes(raw), next: i, closed: false };
        const next = text[i++];
        if (next === "n") raw += "\n";
        else if (next === "r") raw += "\r";
        else if (next === "t") raw += "\t";
        else if (next === "b") raw += "\b";
        else if (next === "f") raw += "\f";
        else if (next === "\r") { if (text[i] === "\n") i++; }
        else if (next === "\n") { /* line continuation */ }
        else if (next >= "0" && next <= "7") {
          let octal = next;
          for (let count = 0; count < 2 && text[i] >= "0" && text[i] <= "7"; count++) octal += text[i++];
          raw += String.fromCharCode(parseInt(octal, 8));
        } else raw += next;
      } else if (ch === "(") {
        depth++;
        raw += ch;
      } else if (ch === ")") {
        depth--;
        if (depth === 0) return { type: "string", value: decodePdfBytes(raw), next: i, closed: true };
        raw += ch;
      } else {
        raw += ch;
      }
    }
    return { type: "string", value: decodePdfBytes(raw), next: i, closed: false };
  }

  function readPdfValue(text, start) {
    const i = skipPdfWhitespace(text, start);
    if (i >= text.length) return null;
    const ch = text[i];
    if (ch === "(") return readPdfLiteral(text, i);
    if (ch === "<" && text[i + 1] !== "<") {
      let end = i + 1;
      while (end < text.length && text[end] !== ">") end++;
      if (end >= text.length) return { type: "word", value: "", next: text.length, closed: false };
      const hex = text.slice(i + 1, end).replace(/\s+/g, "");
      const padded = hex.length % 2 ? `${hex}0` : hex;
      let raw = "";
      for (let p = 0; p < padded.length; p += 2) {
        if (!/^[0-9a-f]{2}$/i.test(padded.slice(p, p + 2))) return { type: "word", value: "", next: end + 1, closed: false };
        raw += String.fromCharCode(parseInt(padded.slice(p, p + 2), 16));
      }
      return { type: "string", value: decodePdfBytes(raw), next: end + 1, closed: true };
    }
    if (ch === "[") {
      const items = [];
      let cursor = i + 1;
      while (cursor < text.length) {
        cursor = skipPdfWhitespace(text, cursor);
        if (text[cursor] === "]") return { type: "array", items, next: cursor + 1, closed: true };
        const item = readPdfValue(text, cursor);
        if (!item) break;
        items.push(item);
        cursor = item.next;
      }
      return { type: "array", items, next: cursor, closed: false };
    }
    if (ch === "]") return { type: "word", value: "]", next: i + 1, closed: true };
    let end = i;
    while (end < text.length && !pdfDelimiter(text[end])) end++;
    if (end === i) end++;
    return { type: "word", value: text.slice(i, end), next: end, closed: true };
  }

  function pdfValueStrings(value) {
    if (!value) return [];
    if (value.type === "string") return [value.value];
    if (value.type === "array") {
      const values = [];
      for (const item of value.items) values.push(...pdfValueStrings(item));
      return values;
    }
    return [];
  }

  function extractPdfTextFromContent(content) {
    const blocks = [];
    let cursor = 0;
    while (cursor < content.length) {
      const bt = /\bBT\b/g;
      bt.lastIndex = cursor;
      const startMatch = bt.exec(content);
      if (!startMatch) break;
      let i = startMatch.index + startMatch[0].length;
      const pieces = [];
      let pieceLength = 0;
      const appendPiece = (piece) => {
        pieces.push(piece);
        pieceLength += piece.length;
      };
      const appendLineBreak = () => {
        if (!pieceLength) return;
        const last = pieces[pieces.length - 1] || "";
        if (!last.endsWith("\n")) appendPiece("\n");
      };
      const pending = [];
      let ended = false;
      while (i < content.length) {
        const value = readPdfValue(content, i);
        if (!value) break;
        i = value.next;
        if (value.type !== "word") {
          pending.push(value);
          if (pending.length > 64) pending.shift();
          continue;
        }
        const op = value.value;
        if (op === "ET") {
          ended = true;
          break;
        }
        if (op === "Tj") {
          const last = pending[pending.length - 1];
          for (const part of pdfValueStrings(last)) appendPiece(part);
        } else if (op === "TJ") {
          const last = pending[pending.length - 1];
          for (const part of pdfValueStrings(last)) appendPiece(part);
        } else if (op === "'" || op === '"') {
          const last = pending[pending.length - 1];
          appendLineBreak();
          for (const part of pdfValueStrings(last)) appendPiece(part);
        } else if (op === "T*" || op === "Td" || op === "TD") {
          appendLineBreak();
        }
        pending.length = 0;
      }
      const block = pieces.join("")
        .replace(/\r\n?/g, "\n")
        .replace(/[ \t]+/g, " ")
        .replace(/[ \t]*\n[ \t]*/g, "\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim();
      if (block) blocks.push(block);
      cursor = ended ? i : Math.max(i, startMatch.index + 2);
    }
    return blocks.join("\n").trim();
  }

  function appendWarning(warnings, zh, en, lang) {
    const value = message(zh, en, lang);
    if (!warnings.includes(value)) warnings.push(value);
  }

  async function extractPdf(bytes, lang) {
    if (indexOfAscii(bytes, "%PDF-", 0) < 0 || indexOfAscii(bytes, "%PDF-", 0) > 1024) {
      fail("PDF 文件头无法识别。", "The PDF header could not be recognized.", lang);
    }

    const warnings = [];
    let cursor = 0;
    let streamCount = 0;
    let decodedTotal = 0;
    const chunks = [];
    let outputLength = 0;
    while (cursor < bytes.length && streamCount < MAX_PDF_STREAMS) {
      const streamPos = indexOfAscii(bytes, "stream", cursor);
      if (streamPos < 0) break;
      streamCount++;
      let dataStart = streamPos + 6;
      if (bytes[dataStart] === 0x0d && bytes[dataStart + 1] === 0x0a) dataStart += 2;
      else if (bytes[dataStart] === 0x0a || bytes[dataStart] === 0x0d) dataStart += 1;
      else {
        cursor = streamPos + 6;
        continue;
      }
      const endPos = indexOfAscii(bytes, "endstream", dataStart);
      if (endPos < 0) break;
      let dataEnd = endPos;
      if (dataEnd > dataStart && bytes[dataEnd - 1] === 0x0a) dataEnd--;
      if (dataEnd > dataStart && bytes[dataEnd - 1] === 0x0d) dataEnd--;

      const windowStart = Math.max(0, streamPos - 4096);
      const dictionaryWindow = new root.TextDecoder("windows-1252").decode(bytes.subarray(windowStart, streamPos));
      // Start at the current object's marker when available.  Looking only at
      // the last << would miss /Filter when /DecodeParms has its own dictionary.
      const objectMarker = dictionaryWindow.lastIndexOf(" obj");
      const dictionary = objectMarker >= 0 ? dictionaryWindow.slice(objectMarker) : dictionaryWindow;
      const hasFlate = /\/FlateDecode\b/.test(dictionary);
      const hasUnsupportedFilter = /\/(?:ASCII85Decode|ASCIIHexDecode|LZWDecode|RunLengthDecode|DCTDecode|JPXDecode|CCITTFaxDecode)\b/.test(dictionary);
      const compressed = bytes.subarray(dataStart, dataEnd);
      let decoded;

      if (hasUnsupportedFilter && !hasFlate) {
        appendWarning(warnings, "PDF 含有未支持的流编码，相关文本可能缺失。", "The PDF has an unsupported stream filter; related text may be missing.", lang);
        cursor = endPos + 9;
        continue;
      }
      if (compressed.length > MAX_PDF_STREAM_BYTES) {
        appendWarning(warnings, "PDF 的单个内容流超过本地上限，已跳过该流。", "A PDF content stream exceeds the local limit and was skipped.", lang);
        cursor = endPos + 9;
        continue;
      }

      if (hasFlate) {
        try {
          decoded = await decompressBytes(compressed, "deflate", MAX_PDF_STREAM_BYTES, lang);
        } catch (error) {
          try {
            decoded = await decompressBytes(compressed, "deflate-raw", MAX_PDF_STREAM_BYTES, lang);
          } catch (error2) {
            appendWarning(warnings, "PDF 的压缩内容无法离线解码，相关文本可能缺失。", "A compressed PDF stream could not be decoded offline; related text may be missing.", lang);
            cursor = endPos + 9;
            continue;
          }
        }
      } else {
        decoded = compressed;
      }

      decodedTotal += decoded.length;
      if (decodedTotal > MAX_PDF_OUTPUT_CHARS * 2) {
        fail("PDF 解压后的内容超过本地安全上限，未截断。", "The decompressed PDF content exceeds the local safety limit and was not truncated.", lang);
      }
      const streamText = new root.TextDecoder("windows-1252").decode(decoded);
      if (/\bBT\b/.test(streamText) && /\bET\b/.test(streamText)) {
        const extracted = extractPdfTextFromContent(streamText);
        if (extracted) {
          outputLength += extracted.length;
          if (outputLength > MAX_PDF_OUTPUT_CHARS) {
            fail("PDF 正文超过本地安全上限，未截断。", "The PDF text exceeds the local safety limit and was not truncated.", lang);
          }
          chunks.push(extracted);
        }
      }
      cursor = endPos + 9;
    }

    if (streamCount >= MAX_PDF_STREAMS) {
      appendWarning(warnings, "PDF 内容流数量超过本地上限，后续流未读取。", "The PDF has more content streams than the local limit; later streams were not read.", lang);
    }
    if (!chunks.length) {
      const extra = warnings.length ? ` ${warnings.join(" ")}` : "";
      fail(
        `无法提取 PDF 的可选中文本；可能是扫描件、加密文件或不支持的编码。${extra}`,
        `Unable to extract selectable PDF text; it may be scanned, encrypted, or use an unsupported encoding.${extra}`,
        lang
      );
    }

    appendWarning(
      warnings,
      "离线提取无法核实页码。复杂字体、布局或扫描图像可能缺失。",
      "Offline extraction cannot verify page numbers. Complex fonts, layouts and scans may be incomplete.",
      lang
    );
    return { text: ensureOutput(chunks.join("\n\n"), lang, "PDF"), warning: warnings.join(" ") };
  }

  async function ingest(file, lang = "zh") {
    const preferredLanguage = lang;
    try {
      const kind = getKind(file, preferredLanguage);
      const bytes = await readBytes(file, preferredLanguage);

      if (kind === "txt" || kind === "md") {
        return { text: ensureOutput(decodeTextBytes(bytes, preferredLanguage), preferredLanguage, kind.toUpperCase()), kind, warning: "" };
      }
      if (kind === "csv") {
        return { text: summarizeCsv(decodeTextBytes(bytes, preferredLanguage), preferredLanguage), kind, warning: "" };
      }
      if (kind === "docx") {
        return { text: await extractDocx(bytes, preferredLanguage), kind, warning: message("仅导入文档正文，公式、批注和图像请对原件核对。", "Body text only. Check equations, comments and images against the document.", lang) };
      }
      if (kind === "pdf") {
        const result = await extractPdf(bytes, preferredLanguage);
        return { text: result.text, kind, warning: result.warning || "" };
      }
      fail("不支持的文件类型。", "Unsupported file type.", preferredLanguage);
    } catch (error) {
      if (error && error.paperImportFriendly) throw error;
      throw new Error(message("本地文件解析失败。", "Local file parsing failed.", preferredLanguage));
    }
  }

  root.PaperImport = { ingest };
})(globalThis);
