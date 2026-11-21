#!/usr/bin/env node

// src/cli.ts
import { parseArgs } from "util";
import process3 from "process";

// src/config.ts
import fs from "fs";
import path from "path";
import process from "process";
import { fileURLToPath } from "url";
var SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
var PACKAGE_ROOT = path.resolve(SCRIPT_DIR, "..");
var DEFAULT_ENV_PATH = path.join(PACKAGE_ROOT, ".env");
var DEFAULT_MODELS_PATH = path.join(PACKAGE_ROOT, "models.json");
function readPackageVersion() {
  const raw = JSON.parse(fs.readFileSync(path.join(PACKAGE_ROOT, "package.json"), "utf-8"));
  const version = String(raw.version ?? "").trim();
  if (!version) {
    throw new ConfigError(`package.json \u306E version \u304C\u898B\u3064\u304B\u308A\u307E\u305B\u3093: ${PACKAGE_ROOT}`);
  }
  return version;
}
var ConfigError = class extends Error {
  constructor(message) {
    super(message);
    this.name = "ConfigError";
  }
};
function missingRequiredKeyMessage(key, envPath = DEFAULT_ENV_PATH) {
  const envState = key in process.env ? "\u7A7A\u3067\u8A2D\u5B9A\u3055\u308C\u3066\u3044\u308B" : "\u672A\u8A2D\u5B9A";
  let fileState;
  try {
    const stat = fs.statSync(envPath);
    if (stat.isFile()) {
      fileState = `${envPath} \u306F\u3042\u308A\u307E\u3059\u304C\u3001${key} \u304C\u7121\u3044\u304B\u7A7A\u3067\u3059\u3002`;
    } else {
      fileState = `\u60F3\u5B9A\u3057\u305F .env \u306F ${envPath} \u3067\u3059\u304C\u3001\u30D5\u30A1\u30A4\u30EB\u304C\u3042\u308A\u307E\u305B\u3093\u3002`;
    }
  } catch {
    fileState = `\u60F3\u5B9A\u3057\u305F .env \u306F ${envPath} \u3067\u3059\u304C\u3001\u30D5\u30A1\u30A4\u30EB\u304C\u3042\u308A\u307E\u305B\u3093\u3002`;
  }
  return `${key} \u304C\u89E3\u6C7A\u3067\u304D\u307E\u305B\u3093\u3002
\u74B0\u5883\u5909\u6570 ${key} \u306F${envState}\u3067\u3059\u3002
${fileState}`;
}
function loadDotenv(envPath = DEFAULT_ENV_PATH) {
  let text;
  try {
    text = fs.readFileSync(envPath, "utf-8");
  } catch {
    return;
  }
  for (const raw of text.split(/\r?\n/)) {
    let line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    if (line.startsWith("export ")) {
      line = line.slice(7).trim();
    }
    const eq = line.indexOf("=");
    if (eq === -1) continue;
    const key = line.slice(0, eq).trim();
    let value = line.slice(eq + 1).trim();
    if (value.length >= 2 && value[0] === value[value.length - 1] && (value[0] === '"' || value[0] === "'")) {
      value = value.slice(1, -1);
    }
    if (key && !(key in process.env)) {
      process.env[key] = value;
    }
  }
}
function resolveApiKey(provider, envPath = DEFAULT_ENV_PATH) {
  const normalizedProvider = provider.toLowerCase();
  switch (normalizedProvider) {
    case "openai": {
      const key = process.env.OPENAI_API_KEY;
      if (!key || !key.trim()) {
        throw new ConfigError(missingRequiredKeyMessage("OPENAI_API_KEY", envPath));
      }
      return { apiKey: key.trim(), baseURL: process.env.OPENAI_BASE_URL?.trim() };
    }
    case "anthropic": {
      const key = process.env.ANTHROPIC_API_KEY;
      if (!key || !key.trim()) {
        throw new ConfigError(missingRequiredKeyMessage("ANTHROPIC_API_KEY", envPath));
      }
      return { apiKey: key.trim(), baseURL: process.env.ANTHROPIC_BASE_URL?.trim() };
    }
    case "google": {
      const key = process.env.GEMINI_API_KEY || process.env.GOOGLE_GENERATIVE_AI_API_KEY;
      if (!key || !key.trim()) {
        throw new ConfigError(missingRequiredKeyMessage("GEMINI_API_KEY", envPath));
      }
      return { apiKey: key.trim(), baseURL: process.env.GOOGLE_BASE_URL?.trim() };
    }
    case "openrouter": {
      const key = process.env.OPENROUTER_API_KEY;
      if (!key || !key.trim()) {
        throw new ConfigError(missingRequiredKeyMessage("OPENROUTER_API_KEY", envPath));
      }
      return { apiKey: key.trim(), baseURL: process.env.OPENROUTER_BASE_URL?.trim() };
    }
    case "ollama": {
      const baseURL = process.env.OLLAMA_BASE_URL?.trim() || "http://127.0.0.1:11434/v1";
      return { baseURL };
    }
    default: {
      const envKey = `${normalizedProvider.toUpperCase()}_API_KEY`;
      const key = process.env[envKey];
      return { apiKey: key?.trim() };
    }
  }
}
function validateModelsConfig(raw, sourcePath = DEFAULT_MODELS_PATH) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new ConfigError(`${sourcePath} \u306F\u7A7A\u3067\u306A\u3044\u30AA\u30D6\u30B8\u30A7\u30AF\u30C8\u3067\u3042\u308B\u5FC5\u8981\u304C\u3042\u308A\u307E\u3059`);
  }
  const record = raw;
  const defaultAlias = record.default;
  if (typeof defaultAlias !== "string" || !defaultAlias.trim()) {
    throw new ConfigError(`${sourcePath} \u306E default \u304C\u4E0D\u6B63\u3067\u3059: ${JSON.stringify(defaultAlias)}`);
  }
  const modelsRaw = record.models;
  if (!modelsRaw || typeof modelsRaw !== "object" || Array.isArray(modelsRaw)) {
    throw new ConfigError(
      `${sourcePath} \u306E models \u306F\u7A7A\u3067\u306A\u3044\u30AA\u30D6\u30B8\u30A7\u30AF\u30C8\uFF08\u7565\u8A18 \u2192 \u5B9A\u7FA9\uFF09\u3067\u3042\u308B\u5FC5\u8981\u304C\u3042\u308A\u307E\u3059`
    );
  }
  const modelsRecord = modelsRaw;
  const keys = Object.keys(modelsRecord);
  if (keys.length === 0) {
    throw new ConfigError(`${sourcePath} \u306E models \u306B\u30E2\u30C7\u30EB\u5B9A\u7FA9\u304C 1 \u3064\u3082\u542B\u307E\u308C\u3066\u3044\u307E\u305B\u3093`);
  }
  const models = {};
  for (const [alias, specRaw] of Object.entries(modelsRecord)) {
    if (!alias.trim()) {
      throw new ConfigError(`${sourcePath} \u306E\u7565\u8A18\u304C\u7A7A\u3067\u3059`);
    }
    if (!specRaw || typeof specRaw !== "object" || Array.isArray(specRaw)) {
      throw new ConfigError(
        `${sourcePath} \u306E\u30E2\u30C7\u30EB\u5B9A\u7FA9\u304C\u4E0D\u6B63\u3067\u3059\uFF08\u7565\u8A18 '${alias}'\uFF09: ${JSON.stringify(specRaw)}`
      );
    }
    const spec = specRaw;
    if (typeof spec.enable !== "boolean") {
      throw new ConfigError(
        `${sourcePath} \u306E enable \u304C\u771F\u507D\u5024\u3067\u306F\u3042\u308A\u307E\u305B\u3093\uFF08\u7565\u8A18 '${alias}'\uFF09: ${JSON.stringify(spec.enable)}`
      );
    }
    if (typeof spec.provider !== "string" || !spec.provider.trim()) {
      throw new ConfigError(
        `${sourcePath} \u306E provider \u304C\u7A7A\u3067\u306A\u3044\u6587\u5B57\u5217\u3067\u306F\u3042\u308A\u307E\u305B\u3093\uFF08\u7565\u8A18 '${alias}'\uFF09: ${JSON.stringify(spec.provider)}`
      );
    }
    if (typeof spec.id !== "string" || !spec.id.trim()) {
      throw new ConfigError(
        `${sourcePath} \u306E\u30E2\u30C7\u30EBID\uFF08id\uFF09\u304C\u7A7A\u3067\u306A\u3044\u6587\u5B57\u5217\u3067\u306F\u3042\u308A\u307E\u305B\u3093\uFF08\u7565\u8A18 '${alias}'\uFF09: ${JSON.stringify(spec.id)}`
      );
    }
    if (typeof spec.description !== "string" || !spec.description.trim()) {
      throw new ConfigError(
        `${sourcePath} \u306E description \u304C\u7A7A\u3067\u306A\u3044\u6587\u5B57\u5217\u3067\u306F\u3042\u308A\u307E\u305B\u3093\uFF08\u7565\u8A18 '${alias}'\uFF09: ${JSON.stringify(spec.description)}`
      );
    }
    models[alias] = {
      enable: spec.enable,
      provider: spec.provider.trim().toLowerCase(),
      id: spec.id.trim(),
      description: spec.description.trim()
    };
  }
  if (!(defaultAlias in models)) {
    throw new ConfigError(
      `${sourcePath} \u306E default '${defaultAlias}' \u306F models \u306E\u7565\u8A18\u306B\u542B\u307E\u308C\u3066\u3044\u307E\u305B\u3093`
    );
  }
  if (!models[defaultAlias].enable) {
    throw new ConfigError(
      `${sourcePath} \u306E default '${defaultAlias}' \u306F enable: false \u306B\u8A2D\u5B9A\u3055\u308C\u3066\u3044\u307E\u3059`
    );
  }
  return {
    default: defaultAlias,
    models
  };
}
function loadModels(modelsPath = DEFAULT_MODELS_PATH) {
  if (!fs.existsSync(modelsPath)) {
    throw new ConfigError(`\u30E2\u30C7\u30EB\u5B9A\u7FA9\u30D5\u30A1\u30A4\u30EB\u304C\u898B\u3064\u304B\u308A\u307E\u305B\u3093: ${modelsPath}`);
  }
  let rawText;
  try {
    rawText = fs.readFileSync(modelsPath, "utf-8");
  } catch (err) {
    throw new ConfigError(`\u30E2\u30C7\u30EB\u5B9A\u7FA9\u30D5\u30A1\u30A4\u30EB\u306E\u8AAD\u307F\u8FBC\u307F\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${modelsPath} (${err})`);
  }
  let raw;
  try {
    raw = JSON.parse(rawText);
  } catch (err) {
    throw new ConfigError(`${modelsPath} \u306E JSON \u304C\u4E0D\u6B63\u3067\u3059: ${err}`);
  }
  return validateModelsConfig(raw, modelsPath);
}
function resolveModel(modelsConfig, modelInput) {
  const targetAlias = modelInput?.trim() || modelsConfig.default;
  const spec = modelsConfig.models[targetAlias];
  if (!spec) {
    const available = Object.keys(modelsConfig.models).join(", ");
    throw new ConfigError(
      `\u672A\u77E5\u306E\u30E2\u30C7\u30EB\u7565\u8A18\u3067\u3059: '${targetAlias}'
\u5229\u7528\u53EF\u80FD\u306A\u7565\u8A18: ${available}`
    );
  }
  if (!spec.enable) {
    throw new ConfigError(
      `\u30E2\u30C7\u30EB\u7565\u8A18 '${targetAlias}' (${spec.id}) \u306F\u7121\u52B9\u5316 (enable: false) \u3055\u308C\u3066\u3044\u307E\u3059`
    );
  }
  return {
    alias: targetAlias,
    spec
  };
}

// src/at-path.ts
import fs3 from "fs";
import path3 from "path";
import os from "os";

// src/files.ts
import fs2 from "fs";
import path2 from "path";
var BINARY_SNIFF_SIZE = 8192;
var EXCLUDED_DIRECTORY_NAMES = /* @__PURE__ */ new Set([
  ".git",
  "__pycache__",
  "node_modules",
  ".venv",
  "venv"
]);
function parseFullContentNames(raw) {
  if (raw === void 0 || raw === null) {
    return null;
  }
  const set = /* @__PURE__ */ new Set();
  for (const item of raw.split(",")) {
    const trimmed = item.trim();
    if (trimmed) {
      set.add(trimmed);
    }
  }
  return set;
}
function formatInlineBlock(rawPath, resolvedPath, content, isDir) {
  let isDirectory = isDir;
  if (isDirectory === void 0) {
    try {
      isDirectory = fs2.statSync(resolvedPath).isDirectory();
    } catch {
      isDirectory = false;
    }
  }
  const kind = isDirectory ? "DIR" : "FILE";
  return `--- ${kind}: ${rawPath} ---
${content}`;
}
function readTextOrError(targetPath, fullContentNames) {
  let stat;
  try {
    stat = fs2.statSync(targetPath);
  } catch {
    return { content: null, error: `\u30D1\u30B9\u304C\u5B58\u5728\u3057\u307E\u305B\u3093: ${targetPath}` };
  }
  if (stat.isDirectory()) {
    try {
      const text = formatDirectoryText(targetPath, fullContentNames);
      return { content: text, error: null };
    } catch (exc) {
      return { content: null, error: `\u30C7\u30A3\u30EC\u30AF\u30C8\u30EA\u306E\u8AAD\u307F\u8FBC\u307F\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${exc}` };
    }
  }
  let raw;
  try {
    raw = fs2.readFileSync(targetPath);
  } catch (exc) {
    return {
      content: null,
      error: `\u30D5\u30A1\u30A4\u30EB\u306E\u8AAD\u307F\u8FBC\u307F\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${exc instanceof Error ? exc.message : String(exc)}`
    };
  }
  const sniffLength = Math.min(raw.length, BINARY_SNIFF_SIZE);
  if (raw.subarray(0, sniffLength).includes(0)) {
    return { content: null, error: "\u30D0\u30A4\u30CA\u30EA\u30D5\u30A1\u30A4\u30EB\u306E\u305F\u3081\u5BFE\u8C61\u5916\u3067\u3059\u3002" };
  }
  try {
    const decoder = new TextDecoder("utf-8", { fatal: true });
    const decoded = decoder.decode(raw);
    return { content: decoded, error: null };
  } catch {
    return { content: null, error: "UTF-8\u3068\u3057\u3066\u30C7\u30B3\u30FC\u30C9\u3067\u304D\u307E\u305B\u3093\u3067\u3057\u305F\u3002" };
  }
}
function collectDirectoryEntries(dirPath) {
  const entries = [];
  const files = [];
  function walk(currentDir, relativeParts) {
    let names;
    try {
      names = fs2.readdirSync(currentDir);
    } catch {
      return;
    }
    const dirNames = [];
    const fileNames = [];
    for (const name of names) {
      const fullPath = path2.join(currentDir, name);
      try {
        const stat = fs2.statSync(fullPath);
        if (stat.isDirectory()) {
          if (!EXCLUDED_DIRECTORY_NAMES.has(name)) {
            dirNames.push(name);
          }
        } else {
          fileNames.push(name);
        }
      } catch {
      }
    }
    dirNames.sort();
    fileNames.sort();
    for (const name of dirNames) {
      const subParts = [...relativeParts, name];
      const entry = {
        fullPath: path2.join(currentDir, name),
        relativeParts: subParts,
        isDirectory: true
      };
      entries.push(entry);
      walk(entry.fullPath, subParts);
    }
    for (const name of fileNames) {
      const subParts = [...relativeParts, name];
      const entry = {
        fullPath: path2.join(currentDir, name),
        relativeParts: subParts,
        isDirectory: false
      };
      entries.push(entry);
      files.push(entry);
    }
  }
  walk(dirPath, []);
  return { entries, files };
}
function formatDirectoryText(dirPath, fullContentNames) {
  const { entries, files } = collectDirectoryEntries(dirPath);
  const fileContents = /* @__PURE__ */ new Map();
  const fileErrors = /* @__PURE__ */ new Map();
  const fileFiltered = /* @__PURE__ */ new Set();
  const treeChildren = /* @__PURE__ */ new Map();
  treeChildren.set("", []);
  for (const entry of entries) {
    const parentKey = entry.relativeParts.slice(0, -1).join("/");
    const name = entry.relativeParts[entry.relativeParts.length - 1];
    if (!treeChildren.has(parentKey)) {
      treeChildren.set(parentKey, []);
    }
    treeChildren.get(parentKey).push({
      name,
      isDirectory: entry.isDirectory,
      childParts: entry.relativeParts
    });
    if (entry.isDirectory) {
      const selfKey = entry.relativeParts.join("/");
      if (!treeChildren.has(selfKey)) {
        treeChildren.set(selfKey, []);
      }
    }
  }
  for (const file of files) {
    const relKey = file.relativeParts.join("/");
    const fileName = file.relativeParts[file.relativeParts.length - 1];
    if (fullContentNames !== null && fullContentNames !== void 0 && !fullContentNames.has(fileName)) {
      fileFiltered.add(relKey);
      continue;
    }
    const result = readTextOrError(file.fullPath);
    if (result.content !== null) {
      fileContents.set(relKey, result.content);
    } else {
      fileErrors.set(relKey, result.error || "\u8AAD\u307F\u8FBC\u3081\u307E\u305B\u3093\u3067\u3057\u305F\u3002");
    }
  }
  function renderTree(parentKey, prefix) {
    const children = treeChildren.get(parentKey) || [];
    const sorted = [...children].sort((a, b) => {
      if (a.isDirectory !== b.isDirectory) {
        return a.isDirectory ? -1 : 1;
      }
      return a.name.localeCompare(b.name);
    });
    const lines = [];
    for (let index = 0; index < sorted.length; index++) {
      const item = sorted[index];
      const isLast = index === sorted.length - 1;
      const connector = isLast ? "\u2514\u2500\u2500 " : "\u251C\u2500\u2500 ";
      const childKey = item.childParts.join("/");
      let note = "";
      if (!item.isDirectory && fileErrors.has(childKey)) {
        note = ` [\u8AAD\u307F\u8FBC\u307F\u30B9\u30AD\u30C3\u30D7: ${fileErrors.get(childKey)}]`;
      } else if (!item.isDirectory && fileFiltered.has(childKey)) {
        note = " [\u5185\u5BB9\u7701\u7565\uFF08\u5BFE\u8C61\u5916\u30D5\u30A1\u30A4\u30EB\uFF09]";
      }
      lines.push(`${prefix}${connector}${item.name}${note}`);
      if (item.isDirectory) {
        const childPrefix = prefix + (isLast ? "    " : "\u2502   ");
        lines.push(...renderTree(childKey, childPrefix));
      }
    }
    return lines;
  }
  const sections = ["\u30C7\u30A3\u30EC\u30AF\u30C8\u30EA\u30C4\u30EA\u30FC:", ".", ...renderTree("", "")];
  const sortedFileKeys = Array.from(fileContents.keys()).sort();
  for (const relKey of sortedFileKeys) {
    const content = fileContents.get(relKey);
    sections.push(`
--- FILE: ${relKey} ---`, content);
  }
  return sections.join("\n");
}

// src/at-path.ts
var AtError = class extends Error {
  constructor(message) {
    super(message);
    this.name = "AtError";
  }
};
function resolvePath(rawPath, cwd) {
  let expanded = rawPath;
  if (expanded === "~") {
    expanded = os.homedir();
  } else if (expanded.startsWith("~/") || expanded.startsWith("~\\")) {
    expanded = path3.join(os.homedir(), expanded.slice(2));
  }
  if (path3.isAbsolute(expanded)) {
    return path3.resolve(expanded);
  }
  return path3.resolve(cwd, expanded);
}
function expandAtRefs(text, replacements) {
  let out = text;
  const sorted = [...replacements].sort((a, b) => b.ref.start - a.ref.start);
  for (const { ref, block } of sorted) {
    out = out.slice(0, ref.start) + block + out.slice(ref.end);
  }
  return out;
}
function isDriveOnly(prefix) {
  return prefix.length === 2 && /^[a-zA-Z]:$/.test(prefix);
}
function isDrivePrefix(token) {
  if (token.length < 2 || !/^[a-zA-Z]:/.test(token)) {
    return false;
  }
  return token.length === 2 || token[2] === "/" || token[2] === "\\";
}
function skipPrefix(prefix) {
  if (prefix === "." || prefix === ".." || prefix === "~") {
    return true;
  }
  return isDriveOnly(prefix);
}
function isAscii(ch) {
  const code = ch.charCodeAt(0);
  return code >= 0 && code <= 127;
}
function isAsciiAlphanumeric(ch) {
  const code = ch.charCodeAt(0);
  return code >= 48 && code <= 57 || // 0-9
  code >= 65 && code <= 90 || // A-Z
  code >= 97 && code <= 122;
}
function isValidCut(prefix, token) {
  if (prefix === token) {
    return true;
  }
  const nxt = token[prefix.length];
  if (nxt === "/" || nxt === "\\") {
    return false;
  }
  const isContinuation = isAscii(nxt) && (isAsciiAlphanumeric(nxt) || "._+-".includes(nxt));
  return !isContinuation;
}
function longestExistingPrefix(token, cwd) {
  let best = null;
  for (let i = 1; i <= token.length; i++) {
    const prefix = token.slice(0, i);
    if (skipPrefix(prefix)) {
      continue;
    }
    const target = resolvePath(prefix, cwd);
    if (!fs3.existsSync(target)) {
      continue;
    }
    if (!isValidCut(prefix, token)) {
      continue;
    }
    best = prefix;
  }
  return best;
}
function isExplicitPathToken(token) {
  if (token.includes("/") || token.includes("\\")) {
    return true;
  }
  if (token.startsWith("./") || token.startsWith(".\\") || token.startsWith("../") || token.startsWith("..\\") || token.startsWith("~/") || token.startsWith("~\\")) {
    return true;
  }
  return isDrivePrefix(token);
}
function parseQuoted(text, atIndex, quoteIndex, cwd) {
  const quote = text[quoteIndex];
  let k = quoteIndex + 1;
  while (k < text.length && text[k] !== quote) {
    k++;
  }
  if (k >= text.length) {
    throw new AtError("\u5F15\u7528\u7B26\u304C\u9589\u3058\u3089\u308C\u3066\u3044\u307E\u305B\u3093");
  }
  const rawPath = text.slice(quoteIndex + 1, k);
  if (!rawPath) {
    throw new AtError("\u7A7A\u306E\u30D1\u30B9\u3067\u3059");
  }
  const resolved = resolvePath(rawPath, cwd);
  if (!fs3.existsSync(resolved)) {
    throw new AtError(`\u30D1\u30B9\u304C\u5B58\u5728\u3057\u307E\u305B\u3093: ${rawPath}`);
  }
  return {
    start: atIndex,
    end: k + 1,
    rawPath,
    resolved
  };
}
function parseAt(text, atIndex, cwd) {
  const j = atIndex + 1;
  if (j >= text.length) {
    return [null, 1];
  }
  if (text[j] === '"' || text[j] === "'") {
    const ref = parseQuoted(text, atIndex, j, cwd);
    return [ref, ref.end - atIndex];
  }
  let k = j;
  while (k < text.length && !/\s/.test(text[k])) {
    k++;
  }
  const token = text.slice(j, k);
  if (!token) {
    return [null, 1];
  }
  const matched = longestExistingPrefix(token, cwd);
  if (matched !== null) {
    return [
      {
        start: atIndex,
        end: j + matched.length,
        rawPath: matched,
        resolved: resolvePath(matched, cwd)
      },
      matched.length + 1
    ];
  }
  if (isExplicitPathToken(token)) {
    throw new AtError(`\u30D1\u30B9\u304C\u5B58\u5728\u3057\u307E\u305B\u3093: ${token}`);
  }
  return [null, 1];
}
function findAtRefs(text, cwd) {
  const refs = [];
  let i = 0;
  while (i < text.length) {
    if (text[i] === "@" && (i === 0 || /\s/.test(text[i - 1]))) {
      const [ref, consumed] = parseAt(text, i, cwd);
      if (ref !== null) {
        refs.push(ref);
        i = ref.end;
        continue;
      }
      i += consumed;
      continue;
    }
    i++;
  }
  return refs;
}
function tryExpandPrompt(prompt, cwd, fullContentNames) {
  let refs;
  try {
    refs = findAtRefs(prompt, cwd);
  } catch (err) {
    return {
      expanded: null,
      error: err instanceof Error ? err.message : String(err),
      refs: []
    };
  }
  const replacements = [];
  for (const ref of refs) {
    const { content, error } = readTextOrError(ref.resolved, fullContentNames);
    if (content === null) {
      return {
        expanded: null,
        error: error || `\u30D1\u30B9\u306E\u8AAD\u307F\u8FBC\u307F\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${ref.rawPath}`,
        refs
      };
    }
    replacements.push({
      ref,
      block: formatInlineBlock(ref.rawPath, ref.resolved, content)
    });
  }
  const expanded = replacements.length > 0 ? expandAtRefs(prompt, replacements) : prompt;
  return {
    expanded,
    error: null,
    refs
  };
}

// src/runner.ts
import { generateText, streamText } from "ai";
import process2 from "process";

// src/providers/openai.ts
var OpenAIAdapter = class {
  provider = "openai";
  async createModel(modelId, context) {
    const { createOpenAI } = await import("@ai-sdk/openai");
    const client = createOpenAI({
      apiKey: context?.apiKey,
      baseURL: context?.baseURL
    });
    return client(modelId);
  }
};
var openai_default = new OpenAIAdapter();

// src/providers/anthropic.ts
var AnthropicAdapter = class {
  provider = "anthropic";
  async createModel(modelId, context) {
    const { createAnthropic } = await import("@ai-sdk/anthropic");
    const client = createAnthropic({
      apiKey: context?.apiKey,
      baseURL: context?.baseURL
    });
    return client(modelId);
  }
};
var anthropic_default = new AnthropicAdapter();

// src/providers/google.ts
var GoogleAdapter = class {
  provider = "google";
  async createModel(modelId, context) {
    const { createGoogle } = await import("@ai-sdk/google");
    const client = createGoogle({
      apiKey: context?.apiKey,
      baseURL: context?.baseURL
    });
    return client(modelId);
  }
};
var google_default = new GoogleAdapter();

// src/providers/openrouter.ts
var OpenRouterAdapter = class {
  provider = "openrouter";
  async createModel(modelId, context) {
    const { createOpenRouter } = await import("@openrouter/ai-sdk-provider");
    const client = createOpenRouter({
      apiKey: context?.apiKey,
      baseURL: context?.baseURL
    });
    return client(modelId);
  }
};
var openrouter_default = new OpenRouterAdapter();

// src/providers/ollama.ts
var OllamaAdapter = class {
  provider = "ollama";
  async createModel(modelId, context) {
    const { createOpenAI } = await import("@ai-sdk/openai");
    const client = createOpenAI({
      baseURL: context?.baseURL || "http://127.0.0.1:11434/v1",
      apiKey: context?.apiKey || "ollama"
    });
    return client(modelId);
  }
};
var ollama_default = new OllamaAdapter();

// src/providers/registry.ts
var ProviderRegistry = class {
  loaders = /* @__PURE__ */ new Map();
  adapters = /* @__PURE__ */ new Map();
  constructor() {
    this.registerDefaultProviders();
  }
  registerDefaultProviders() {
    this.register("openai", async () => new OpenAIAdapter());
    this.register("anthropic", async () => new AnthropicAdapter());
    this.register("google", async () => new GoogleAdapter());
    this.register("openrouter", async () => new OpenRouterAdapter());
    this.register("ollama", async () => new OllamaAdapter());
  }
  register(providerName, loader) {
    this.loaders.set(providerName.toLowerCase(), loader);
  }
  has(providerName) {
    return this.loaders.has(providerName.toLowerCase());
  }
  getSupportedProviders() {
    return Array.from(this.loaders.keys());
  }
  async getAdapter(providerName) {
    const key = providerName.toLowerCase();
    if (this.adapters.has(key)) {
      return this.adapters.get(key);
    }
    const loader = this.loaders.get(key);
    if (!loader) {
      const supported = this.getSupportedProviders().join(", ");
      throw new ConfigError(
        `\u672A\u5BFE\u5FDC\u306E\u30D7\u30ED\u30D0\u30A4\u30C0\u3067\u3059: '${providerName}'
\u5BFE\u5FDC\u30D7\u30ED\u30D0\u30A4\u30C0\u4E00\u89A7: ${supported}`
      );
    }
    const adapter = await loader();
    this.adapters.set(key, adapter);
    return adapter;
  }
  /**
   * プロバイダ名、モデルID、および認証コンテキストから LanguageModel を生成・解決する。
   * context が省略されているかキー未指定の場合は、環境変数およびツール直下 .env から解決する。
   */
  async resolveLanguageModel(providerName, modelId, context) {
    const adapter = await this.getAdapter(providerName);
    let authContext = context;
    if (!authContext || !authContext.apiKey && !authContext.baseURL) {
      const resolved = resolveApiKey(providerName, context?.envPath);
      authContext = {
        apiKey: resolved.apiKey,
        baseURL: resolved.baseURL,
        envPath: context?.envPath
      };
    }
    return adapter.createModel(modelId, authContext);
  }
};
var defaultRegistry = new ProviderRegistry();

// src/runner.ts
var RunnerError = class extends Error {
  constructor(message, cause) {
    super(message);
    this.cause = cause;
    this.name = "RunnerError";
  }
  cause;
};
async function runPrompt(provider, modelId, prompt, options = {}) {
  const registry = options.registry || defaultRegistry;
  let model;
  try {
    model = await registry.resolveLanguageModel(provider, modelId, options.context);
  } catch (err) {
    throw new RunnerError(
      `\u30E2\u30C7\u30EB '${provider}:${modelId}' \u306E\u521D\u671F\u5316\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${err instanceof Error ? err.message : String(err)}`,
      err
    );
  }
  return executeModel({
    model,
    prompt,
    stream: options.stream,
    onChunk: options.onChunk
  });
}
async function executeModel(options) {
  const stream = options.stream ?? Boolean(process2.stdout.isTTY);
  try {
    if (stream) {
      const result = streamText({
        model: options.model,
        prompt: options.prompt
      });
      for await (const chunk of result.textStream) {
        if (options.onChunk) {
          options.onChunk(chunk);
        } else {
          process2.stdout.write(chunk);
        }
      }
      const text = await result.text;
      const usageRaw = await result.usage;
      const finishReason = await result.finishReason;
      return {
        text,
        usage: usageRaw ? {
          promptTokens: usageRaw.inputTokens,
          completionTokens: usageRaw.outputTokens,
          totalTokens: usageRaw.totalTokens
        } : void 0,
        finishReason
      };
    } else {
      const result = await generateText({
        model: options.model,
        prompt: options.prompt
      });
      return {
        text: result.text,
        usage: result.usage ? {
          promptTokens: result.usage.inputTokens,
          completionTokens: result.usage.outputTokens,
          totalTokens: result.usage.totalTokens
        } : void 0,
        finishReason: result.finishReason
      };
    }
  } catch (err) {
    throw new RunnerError(
      `AI \u30E2\u30C7\u30EB\u306E\u547C\u3073\u51FA\u3057\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${err instanceof Error ? err.message : String(err)}`,
      err
    );
  }
}

// src/errors.ts
var AimError = class extends Error {
  code;
  provider;
  statusCode;
  originalError;
  constructor(message, options = {}) {
    super(message);
    this.name = "AimError";
    this.code = options.code ?? "UNKNOWN_ERROR";
    this.provider = options.provider;
    this.statusCode = options.statusCode;
    this.originalError = options.cause;
    if (options.cause instanceof Error && !this.cause) {
      this.cause = options.cause;
    }
  }
  /**
   * ユーザー向け表示用のフォーマット文字列
   */
  formatUserMessage() {
    const prov = this.provider ? `[${this.provider}] ` : "";
    return `${prov}${this.message}`;
  }
};
function normalizeError(err, provider) {
  if (err instanceof AimError) {
    if (provider && !err.provider) {
      return new AimError(err.message, {
        code: err.code,
        provider,
        statusCode: err.statusCode,
        cause: err.cause
      });
    }
    return err;
  }
  const targetErr = err && typeof err === "object" && "cause" in err && err.cause instanceof Error ? err.cause : err;
  const rawMessage = targetErr instanceof Error ? targetErr.message : String(targetErr ?? "Unknown error");
  const errObj = targetErr && typeof targetErr === "object" ? targetErr : {};
  let statusCode = void 0;
  if (typeof errObj.statusCode === "number") {
    statusCode = errObj.statusCode;
  } else if (typeof errObj.status === "number") {
    statusCode = errObj.status;
  }
  const codeStr = typeof errObj.code === "string" ? errObj.code : "";
  const nameStr = typeof errObj.name === "string" ? errObj.name : "";
  const lowerMsg = rawMessage.toLowerCase();
  let code = "UNKNOWN_ERROR";
  let userMessage = rawMessage;
  if (statusCode === 401 || statusCode === 403 || lowerMsg.includes("unauthorized") || lowerMsg.includes("api key") || lowerMsg.includes("apikey") || lowerMsg.includes("invalid_api_key") || lowerMsg.includes("authentication") || nameStr === "LoadAPIKeyError") {
    code = "AUTHENTICATION_ERROR";
    userMessage = `\u8A8D\u8A3C\u30A8\u30E9\u30FC: API\u30AD\u30FC\u304C\u7121\u52B9\u3067\u3042\u308B\u304B\u8A2D\u5B9A\u3055\u308C\u3066\u3044\u307E\u305B\u3093 (${rawMessage})`;
  } else if (statusCode === 429 || lowerMsg.includes("rate limit") || lowerMsg.includes("rate_limit") || lowerMsg.includes("too many requests") || lowerMsg.includes("quota") || lowerMsg.includes("exceeded your current quota")) {
    code = "RATE_LIMIT_ERROR";
    userMessage = `\u30EC\u30FC\u30C8\u5236\u9650\u30A8\u30E9\u30FC: \u30EA\u30AF\u30A8\u30B9\u30C8\u4E0A\u9650\u307E\u305F\u306F\u30AF\u30A9\u30FC\u30BF\u3092\u8D85\u904E\u3057\u307E\u3057\u305F (${rawMessage})`;
  } else if (statusCode === 404 || lowerMsg.includes("model not found") || lowerMsg.includes("does not exist") || lowerMsg.includes("not found") || lowerMsg.includes("no such model") || nameStr === "NoSuchModelError") {
    code = "INVALID_MODEL";
    userMessage = `\u30E2\u30C7\u30EB\u30A8\u30E9\u30FC: \u6307\u5B9A\u3055\u308C\u305F\u30E2\u30C7\u30EB\u304C\u5B58\u5728\u3057\u306A\u3044\u304B\u30A2\u30AF\u30BB\u30B9\u6A29\u304C\u3042\u308A\u307E\u305B\u3093 (${rawMessage})`;
  } else if (lowerMsg.includes("context length") || lowerMsg.includes("context_length") || lowerMsg.includes("maximum context length") || lowerMsg.includes("prompt is too long") || lowerMsg.includes("tokens exceeds")) {
    code = "CONTEXT_LENGTH_EXCEEDED";
    userMessage = `\u30B3\u30F3\u30C6\u30AD\u30B9\u30C8\u9577\u8D85\u904E: \u30D7\u30ED\u30F3\u30D7\u30C8\u304C\u30E2\u30C7\u30EB\u306E\u4E0A\u9650\u30C8\u30FC\u30AF\u30F3\u6570\u3092\u8D85\u3048\u3066\u3044\u307E\u3059 (${rawMessage})`;
  } else if (codeStr === "ECONNREFUSED" || codeStr === "ETIMEDOUT" || codeStr === "ENOTFOUND" || nameStr === "AbortError" || lowerMsg.includes("fetch failed") || lowerMsg.includes("network") || lowerMsg.includes("econnrefused") || lowerMsg.includes("timeout")) {
    code = "NETWORK_ERROR";
    userMessage = `\u30CD\u30C3\u30C8\u30EF\u30FC\u30AF\u30A8\u30E9\u30FC: \u30D7\u30ED\u30D0\u30A4\u30C0\u3078\u306E\u901A\u4FE1\u306B\u5931\u6557\u3057\u307E\u3057\u305F (${rawMessage})`;
  } else if (statusCode !== void 0 && statusCode >= 500 || lowerMsg.includes("internal server error") || lowerMsg.includes("service unavailable") || lowerMsg.includes("overloaded")) {
    code = "PROVIDER_ERROR";
    userMessage = `\u30D7\u30ED\u30D0\u30A4\u30C0\u30B5\u30FC\u30D0\u30FC\u30A8\u30E9\u30FC: \u30D7\u30ED\u30D0\u30A4\u30C0\u5074\u3067\u4E00\u6642\u7684\u306A\u969C\u5BB3\u304C\u767A\u751F\u3057\u3066\u3044\u307E\u3059 (${rawMessage})`;
  } else if (lowerMsg.includes("empty response") || lowerMsg.includes("\u5FDC\u7B54\u304C\u7A7A")) {
    code = "EMPTY_RESPONSE";
    userMessage = "\u30E2\u30C7\u30EB\u304B\u3089\u306E\u5FDC\u7B54\u304C\u7A7A\u3067\u3057\u305F\u3002";
  }
  return new AimError(userMessage, {
    code,
    provider,
    statusCode,
    cause: err
  });
}

// src/logger.ts
import fs4 from "fs";
import path4 from "path";
import crypto from "crypto";
var DEFAULT_LOG_DIR = path4.join(PACKAGE_ROOT, "logs");
var UNKNOWN_TRACE_TOOL = "unknown";
var SESSION_ID_TIME_WIDTH = 13;
var SESSION_ID_RANDOM_BYTES = 16;
var MAX_EXPLICIT_SESSION_ID_BYTES = 180;
var lastSessionTimestamp = 0;
function newSessionId(now = Date.now()) {
  const timestamp = Math.max(now, lastSessionTimestamp);
  lastSessionTimestamp = timestamp;
  const timePart = String(timestamp).padStart(SESSION_ID_TIME_WIDTH, "0");
  const randomPart = crypto.randomBytes(SESSION_ID_RANDOM_BYTES).toString("hex");
  return `s${timePart}-${randomPart}`;
}
function isGeneratedSessionId(sessionId) {
  return /^s\d{13}-[0-9a-f]{32}$/.test(sessionId);
}
function encodeSessionIdForFilename(sessionId) {
  const byteLength = Buffer.byteLength(sessionId, "utf8");
  if (byteLength > MAX_EXPLICIT_SESSION_ID_BYTES) {
    throw new Error(
      `session ID \u306F UTF-8 \u3067 ${MAX_EXPLICIT_SESSION_ID_BYTES} bytes \u4EE5\u4E0B\u3067\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044`
    );
  }
  const windowsReserved = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$/i;
  const safe = /^[A-Za-z0-9._-]+$/.test(sessionId) && !sessionId.includes("~") && sessionId !== "." && sessionId !== ".." && !/[. ]$/.test(sessionId) && !windowsReserved.test(sessionId);
  if (safe) {
    return sessionId;
  }
  return `~${Buffer.from(sessionId, "utf8").toString("base64url")}`;
}
function newTraceId() {
  return crypto.randomBytes(16).toString("hex");
}
function resolveTrace(trace) {
  const resolved = { ...trace ?? {} };
  if (!resolved.trace_id) {
    resolved.trace_id = newTraceId();
  }
  return resolved;
}
function sanitizeToolName(toolName) {
  const trimmed = toolName.trim();
  if (!trimmed) {
    return UNKNOWN_TRACE_TOOL;
  }
  const sanitized = trimmed.replace(/[/\\?%*:|"<>]/g, "_").replace(/\.+/g, "_").replace(/^[_\s]+|[_\s]+$/g, "");
  return sanitized || UNKNOWN_TRACE_TOOL;
}
function getLogPath(record, baseDir = DEFAULT_LOG_DIR) {
  const toolRaw = record.trace?.tool;
  const tool = toolRaw ? sanitizeToolName(toolRaw) : UNKNOWN_TRACE_TOOL;
  const date = record.timestamp.slice(0, 10);
  if (record.session_id) {
    return path4.join(baseDir, tool, date, `${encodeSessionIdForFilename(record.session_id)}.jsonl`);
  }
  return path4.join(baseDir, tool, `${date}.jsonl`);
}
function appendLog(record, baseDir = DEFAULT_LOG_DIR) {
  const logPath = getLogPath(record, baseDir);
  const dir = path4.dirname(logPath);
  fs4.mkdirSync(dir, { recursive: true });
  const line = JSON.stringify(record) + "\n";
  fs4.appendFileSync(logPath, line, "utf-8");
  return logPath;
}
function buildLogRecord(options) {
  const timestamp = options.timestamp ?? (/* @__PURE__ */ new Date()).toISOString();
  return {
    timestamp,
    model: options.model,
    provider: options.provider,
    prompt: options.prompt,
    response: options.response ?? null,
    cost: null,
    // MVP では単価計算は未実装（Step 5）
    prompt_tokens: options.usage?.promptTokens ?? null,
    completion_tokens: options.usage?.completionTokens ?? null,
    total_tokens: options.usage?.totalTokens ?? null,
    generation_id: options.generationId ?? null,
    user: options.user ?? null,
    session_id: options.sessionId ?? null,
    batch_id: options.batchId ?? null,
    thread_id: options.threadId ?? null,
    trace: options.trace ?? null
  };
}

// src/thread.ts
import fs5 from "fs";
import path5 from "path";
function resolveSessionId(input) {
  if (input === void 0) {
    return {
      sessionId: newSessionId(),
      generated: true
    };
  }
  const normalized = input.trim();
  if (!normalized) {
    throw new AimError("--session-id \u306F\u7A7A\u3067\u306A\u3044\u6587\u5B57\u5217\u3092\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044", {
      code: "CONFIG_ERROR"
    });
  }
  if (/[\x00-\x1f\x7f]/.test(normalized)) {
    throw new AimError("--session-id \u306B\u5236\u5FA1\u6587\u5B57\u306F\u4F7F\u3048\u307E\u305B\u3093", {
      code: "CONFIG_ERROR"
    });
  }
  if (Buffer.byteLength(normalized, "utf8") > 180) {
    throw new AimError("--session-id \u306F UTF-8 \u3067 180 bytes \u4EE5\u4E0B\u3067\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044", {
      code: "CONFIG_ERROR"
    });
  }
  return {
    sessionId: normalized,
    generated: false
  };
}
function buildThreadMessages(history) {
  const messages = [];
  for (const turn of history) {
    messages.push({ role: "user", content: turn.prompt });
    messages.push({ role: "assistant", content: turn.response });
  }
  return messages;
}
function buildPromptInput(history, prompt) {
  const historyMessages = buildThreadMessages(history);
  if (historyMessages.length === 0) {
    return prompt;
  }
  return [...historyMessages, { role: "user", content: prompt }];
}
function loadSessionHistory(sessionId, baseDir = DEFAULT_LOG_DIR) {
  if (!fs5.existsSync(baseDir)) {
    return [];
  }
  let sequence = 0;
  const matches = [];
  const sessionFileName = `${encodeSessionIdForFilename(sessionId)}.jsonl`;
  for (const filePath of listSessionFiles(baseDir, sessionFileName, sessionId)) {
    const text = readTextFile(filePath);
    if (text === null) {
      continue;
    }
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const parsed = parseSessionCandidate(lines[i], sessionId);
      if (parsed === null) {
        continue;
      }
      matches.push({
        ...parsed,
        filePath,
        lineNumber: i + 1,
        sequence: sequence++
      });
    }
  }
  for (const filePath of listLegacyFlatJsonlFiles(baseDir)) {
    const text = readTextFile(filePath);
    if (text === null) {
      continue;
    }
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const parsed = parseLegacyThreadCandidate(lines[i], sessionId);
      if (parsed === null) {
        continue;
      }
      matches.push({
        ...parsed,
        filePath,
        lineNumber: i + 1,
        sequence: sequence++
      });
    }
  }
  matches.sort(compareThreadCandidates);
  const seen = /* @__PURE__ */ new Set();
  return matches.filter((candidate) => {
    const key = [
      candidate.timestamp,
      candidate.prompt,
      candidate.response,
      candidate.traceId
    ].join("\0");
    if (seen.has(key)) {
      return false;
    }
    seen.add(key);
    return true;
  }).map(({ prompt, response, timestamp }) => ({
    prompt,
    response,
    timestamp
  }));
}
function listSessionFiles(rootDir, fileName, sessionId) {
  const files = [];
  const toolDirs = readDirectories(rootDir);
  const preferredDate = generatedSessionDate(sessionId);
  for (const toolDir of toolDirs) {
    const dateDirs = readDirectories(toolDir);
    dateDirs.sort((a, b) => {
      const aDate = path5.basename(a);
      const bDate = path5.basename(b);
      if (preferredDate && aDate === preferredDate) return -1;
      if (preferredDate && bDate === preferredDate) return 1;
      return aDate.localeCompare(bDate);
    });
    for (const dateDir of dateDirs) {
      const candidate = path5.join(dateDir, fileName);
      try {
        if (fs5.statSync(candidate).isFile()) {
          files.push(candidate);
        }
      } catch {
      }
    }
  }
  return files;
}
function listLegacyFlatJsonlFiles(rootDir) {
  const files = [];
  for (const toolDir of readDirectories(rootDir)) {
    let entries;
    try {
      entries = fs5.readdirSync(toolDir, { withFileTypes: true });
    } catch {
      continue;
    }
    entries.filter((entry) => entry.isFile() && entry.name.endsWith(".jsonl")).sort((a, b) => a.name.localeCompare(b.name)).forEach((entry) => files.push(path5.join(toolDir, entry.name)));
  }
  return files;
}
function readDirectories(dir) {
  try {
    return fs5.readdirSync(dir, { withFileTypes: true }).filter((entry) => entry.isDirectory()).sort((a, b) => a.name.localeCompare(b.name)).map((entry) => path5.join(dir, entry.name));
  } catch {
    return [];
  }
}
function generatedSessionDate(sessionId) {
  if (!isGeneratedSessionId(sessionId)) {
    return null;
  }
  const match = /^s(\d{13})-/.exec(sessionId);
  if (!match) {
    return null;
  }
  return new Date(Number(match[1])).toISOString().slice(0, 10);
}
function readTextFile(filePath) {
  try {
    return fs5.readFileSync(filePath, "utf-8");
  } catch {
    return null;
  }
}
function parseSessionCandidate(line, sessionId) {
  const record = parseLogRecord(line);
  if (record === null || record.session_id !== sessionId) {
    return null;
  }
  return toThreadCandidate(record);
}
function parseLegacyThreadCandidate(line, threadId) {
  const record = parseLogRecord(line);
  if (record === null || record.thread_id !== threadId) {
    return null;
  }
  return toThreadCandidate(record);
}
function parseLogRecord(line) {
  const trimmed = line.trim();
  if (!trimmed) {
    return null;
  }
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return null;
  }
  return parsed;
}
function toThreadCandidate(record) {
  const prompt = typeof record.prompt === "string" ? record.prompt.trim() : "";
  const response = typeof record.response === "string" ? record.response.trim() : "";
  const timestamp = typeof record.timestamp === "string" ? record.timestamp : "";
  if (!prompt || !response || !timestamp) {
    return null;
  }
  const trace = record.trace;
  const traceId = trace && typeof trace === "object" && !Array.isArray(trace) && typeof trace.trace_id === "string" ? trace.trace_id : "";
  return { prompt, response, timestamp, traceId, filePath: "", lineNumber: 0, sequence: 0 };
}
function compareThreadCandidates(a, b) {
  const timestampDiff = a.timestamp.localeCompare(b.timestamp);
  if (timestampDiff !== 0) {
    return timestampDiff;
  }
  const fileDiff = a.filePath.localeCompare(b.filePath);
  if (fileDiff !== 0) {
    return fileDiff;
  }
  const lineDiff = a.lineNumber - b.lineNumber;
  if (lineDiff !== 0) {
    return lineDiff;
  }
  return a.sequence - b.sequence;
}

// src/formatter.ts
function makeEntry(options) {
  return {
    index: options.index ?? 1,
    prompt: options.prompt ?? "",
    path: options.rawPath ?? "",
    resolved_path: options.resolvedPath ?? "",
    success: options.success,
    response: options.response ?? null,
    error: options.error ?? null
  };
}
function getHeading(entry) {
  if (entry.path) {
    return `${entry.index} \xB7 ${entry.path}`;
  }
  return String(entry.index);
}
function formatMarkdown(entries) {
  const blocks = [];
  for (const entry of entries) {
    let body;
    if (entry.success) {
      body = entry.response ?? "";
    } else {
      body = `\u26A0 \u30A8\u30E9\u30FC: ${entry.error ?? "\u4E0D\u660E\u306A\u30A8\u30E9\u30FC"}`;
    }
    blocks.push(`## ${getHeading(entry)}

${body}
`);
  }
  return blocks.join("\n");
}
function formatJson(entries) {
  return JSON.stringify(entries, null, 2);
}
function formatResults(entries, options = {}) {
  const { format, parallel } = options;
  if (format === "json") {
    return formatJson(entries);
  }
  if (parallel) {
    return formatMarkdown(entries);
  }
  if (!format) {
    if (entries.length === 0) {
      return "";
    }
    const first = entries[0];
    if (first.success) {
      return first.response ?? "";
    }
    return `\u30A8\u30E9\u30FC: ${first.error ?? "\u4E0D\u660E\u306A\u30A8\u30E9\u30FC"}`;
  }
  return formatMarkdown(entries);
}

// src/pricing.ts
var TOKENS_PER_MILLION = 1e6;
var FETCH_TIMEOUT_MS = 1e4;
var PricingError = class extends Error {
  constructor(message) {
    super(message);
    this.name = "PricingError";
  }
};
function perMillionTokens(pricePerToken) {
  return pricePerToken * TOKENS_PER_MILLION;
}
function worstCasePricePerToken(pricing, field) {
  const base = Number(pricing[field] ?? 0);
  let max = Number.isNaN(base) ? 0 : base;
  if (Array.isArray(pricing.overrides)) {
    for (const item of pricing.overrides) {
      if (item && field in item) {
        const val = Number(item[field]);
        if (!Number.isNaN(val) && val > max) {
          max = val;
        }
      }
    }
  }
  return max;
}
function splitOpenRouterModelId(modelId) {
  const trimmed = modelId.trim();
  const slashIdx = trimmed.indexOf("/");
  if (slashIdx === -1) {
    throw new PricingError(`OpenRouter \u30E2\u30C7\u30EBID\u306E\u5F62\u5F0F\u304C\u4E0D\u6B63\u3067\u3059\uFF08author/slug \u304C\u5FC5\u8981\u3067\u3059\uFF09: ${trimmed}`);
  }
  const author = trimmed.slice(0, slashIdx).trim();
  const slug = trimmed.slice(slashIdx + 1).trim();
  if (!author || !slug) {
    throw new PricingError(`OpenRouter \u30E2\u30C7\u30EBID\u306E\u5F62\u5F0F\u304C\u4E0D\u6B63\u3067\u3059: ${trimmed}`);
  }
  return { author, slug };
}
async function fetchOpenRouterModelCost(modelId, timeoutMs = FETCH_TIMEOUT_MS) {
  const trimmed = modelId.trim();
  if (trimmed.endsWith(":free")) {
    return {
      modelId: trimmed,
      provider: "openrouter",
      promptPerMillion: 0,
      completionPerMillion: 0
    };
  }
  const { author, slug } = splitOpenRouterModelId(trimmed);
  const url = `https://openrouter.ai/api/v1/model/${encodeURIComponent(author)}/${slug}`;
  let res;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    res = await fetch(url, {
      headers: { Accept: "application/json" },
      signal: controller.signal
    });
  } catch (err) {
    clearTimeout(timer);
    if (err.name === "AbortError") {
      throw new PricingError("OpenRouter Models API \u306E\u53D6\u5F97\u304C\u30BF\u30A4\u30E0\u30A2\u30A6\u30C8\u3057\u307E\u3057\u305F");
    }
    throw new PricingError(`OpenRouter Models API \u306E\u53D6\u5F97\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${err.message || err}`);
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 404 && slug.includes(":")) {
    const baseSlug = slug.slice(0, slug.lastIndexOf(":"));
    return fetchOpenRouterModelCost(`${author}/${baseSlug}`, timeoutMs);
  }
  if (!res.ok) {
    throw new PricingError(`OpenRouter Models API HTTP ${res.status}: ${res.statusText}`);
  }
  const payload = await res.json();
  if (!payload || !payload.data || !payload.data.pricing) {
    throw new PricingError(`OpenRouter Models API \u306E\u5FDC\u7B54\u5F62\u5F0F\u304C\u4E0D\u6B63\u3067\u3059: ${modelId}`);
  }
  const pricing = payload.data.pricing;
  const promptPrice = worstCasePricePerToken(pricing, "prompt");
  const completionPrice = worstCasePricePerToken(pricing, "completion");
  return {
    modelId: trimmed,
    provider: "openrouter",
    promptPerMillion: perMillionTokens(promptPrice),
    completionPerMillion: perMillionTokens(completionPrice)
  };
}
async function getModelCost(provider, modelId) {
  const normProvider = provider.toLowerCase();
  if (normProvider === "ollama") {
    return {
      modelId,
      provider: "ollama",
      promptPerMillion: 0,
      completionPerMillion: 0
    };
  }
  if (normProvider === "openrouter") {
    return fetchOpenRouterModelCost(modelId);
  }
  throw new PricingError(
    `\u30D7\u30ED\u30D0\u30A4\u30C0 '${provider}' \u306E\u52D5\u7684\u5358\u4FA1\u53D6\u5F97\u306F\u73FE\u5728\u30B5\u30DD\u30FC\u30C8\u3055\u308C\u3066\u3044\u307E\u305B\u3093\uFF08OpenRouter, Ollama \u306E\u307F\u5BFE\u5FDC\uFF09`
  );
}
function formatPerMillion(value) {
  if (value === 0) return "0";
  return value.toFixed(8).replace(/\.?0+$/, "");
}
function formatCostText(alias, cost) {
  const width = Math.max("prompt".length, "completion".length);
  return [
    `${alias}  [${cost.provider}] ${cost.modelId}`,
    `${"prompt".padEnd(width)}  ${formatPerMillion(cost.promptPerMillion)} $/M tokens`,
    `${"completion".padEnd(width)}  ${formatPerMillion(cost.completionPerMillion)} $/M tokens`
  ].join("\n");
}
function formatCostJson(alias, cost) {
  return JSON.stringify(
    {
      alias,
      provider: cost.provider,
      id: cost.modelId,
      prompt_per_million: cost.promptPerMillion,
      completion_per_million: cost.completionPerMillion,
      unit: "$/M tokens"
    },
    null,
    2
  );
}

// src/parallel.ts
import crypto2 from "crypto";
var JOBS_MIN = 1;
var JOBS_MAX = 10;
var JOBS_DEFAULT = 4;
async function pMap(items, mapper, concurrency) {
  if (items.length === 0) {
    return [];
  }
  const effectiveConcurrency = Math.max(1, Math.min(concurrency, items.length));
  const results = new Array(items.length);
  let currentIndex = 0;
  const workers = Array.from({ length: effectiveConcurrency }, async () => {
    while (currentIndex < items.length) {
      const index = currentIndex++;
      results[index] = await mapper(items[index], index);
    }
  });
  await Promise.all(workers);
  return results;
}
async function askOnce(options) {
  let lastError = "";
  const runner = options.runPromptFn ?? runPrompt;
  const traceTool = options.traceTool || "aim2-cli";
  const promptInput = buildPromptInput(options.history ?? [], options.prompt);
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const trace = resolveTrace({
        tool: traceTool,
        prompt_index: String(options.entry.index),
        ...options.entry.path ? { file_path: options.entry.path } : {}
      });
      const result = await runner(options.provider, options.modelId, promptInput, {
        stream: false
      });
      const trimmed = result.text.trim();
      if (!trimmed) {
        throw new AimError("\u30E2\u30C7\u30EB\u304B\u3089\u306E\u5FDC\u7B54\u304C\u7A7A\u3067\u3057\u305F\u3002", {
          code: "EMPTY_RESPONSE",
          provider: options.provider
        });
      }
      try {
        appendLog(
          buildLogRecord({
            model: options.modelAlias,
            provider: options.provider,
            prompt: options.prompt,
            response: trimmed,
            usage: result.usage,
            trace,
            sessionId: options.sessionId,
            batchId: options.batchId,
            threadId: options.threadId
          }),
          options.logBaseDir ?? DEFAULT_LOG_DIR
        );
      } catch (logErr) {
        console.error(`\u8B66\u544A: \u30ED\u30B0\u306E\u8FFD\u8A18\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${logErr}`);
      }
      return { success: true, response: trimmed };
    } catch (err) {
      const normalized = normalizeError(err, options.provider);
      lastError = normalized.formatUserMessage();
    }
  }
  return { success: false, error: lastError };
}
async function runParallel(options) {
  const {
    provider,
    modelId,
    modelAlias,
    jobs = JOBS_DEFAULT,
    entries,
    targets,
    traceTool,
    batchId = options.batchId ?? options.sessionId ?? crypto2.randomUUID(),
    logBaseDir,
    runPromptFn
  } = options;
  if (targets.length === 0) {
    return entries;
  }
  const concurrency = Math.max(JOBS_MIN, Math.min(JOBS_MAX, jobs));
  await pMap(
    targets,
    async (target) => {
      const entry = entries[target.index];
      const res = await askOnce({
        provider,
        modelId,
        modelAlias,
        prompt: target.expandedPrompt,
        entry,
        traceTool,
        sessionId: target.sessionId ?? target.threadId ?? newSessionId(),
        batchId,
        history: [],
        logBaseDir,
        runPromptFn
      });
      entry.success = res.success;
      if (res.success) {
        entry.response = res.response ?? "";
        entry.error = null;
      } else {
        entry.response = null;
        entry.error = res.error ?? "\u4E0D\u660E\u306A\u30A8\u30E9\u30FC";
      }
    },
    concurrency
  );
  return entries;
}

// src/cli.ts
function preprocessArgv(argv) {
  const cleaned = [];
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--prompt" || arg === "-p") {
      cleaned.push(arg);
      if (i + 1 < argv.length) {
        cleaned.push(argv[++i]);
      }
      while (i + 1 < argv.length && !argv[i + 1].startsWith("-")) {
        cleaned.push("--prompt", argv[++i]);
      }
    } else {
      cleaned.push(arg);
    }
  }
  return { cleanedArgv: cleaned };
}
function parseCliArgs(argv = process3.argv.slice(2)) {
  const { cleanedArgv } = preprocessArgv(argv);
  const options = {
    help: { type: "boolean", short: "h" },
    version: { type: "boolean", short: "v" },
    "list-models": { type: "boolean" },
    "ai-help": { type: "boolean" },
    cost: { type: "boolean" },
    model: { type: "string", short: "m" },
    prompt: { type: "string", short: "p", multiple: true },
    parallel: { type: "boolean" },
    jobs: { type: "string" },
    format: { type: "string" },
    "trace-tool": { type: "string" },
    "session-id": { type: "string" },
    "thread-id": { type: "string" },
    "full-content-names": { type: "string" }
  };
  const parsed = parseArgs({
    args: cleanedArgv,
    options,
    allowPositionals: true,
    strict: false
  });
  let jobs = void 0;
  if (parsed.values.jobs !== void 0) {
    const parsedJobs = Number(parsed.values.jobs);
    if (!Number.isInteger(parsedJobs) || parsedJobs < JOBS_MIN || parsedJobs > JOBS_MAX) {
      throw new AimError(
        `--jobs \u306F ${JOBS_MIN}\u301C${JOBS_MAX} \u306E\u7BC4\u56F2\u3067\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044: ${parsed.values.jobs}`,
        { code: "CONFIG_ERROR" }
      );
    }
    jobs = parsedJobs;
  }
  if (jobs !== void 0 && !parsed.values.parallel) {
    throw new AimError("--jobs \u306F --parallel \u3068\u4E00\u7DD2\u306B\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044", {
      code: "CONFIG_ERROR"
    });
  }
  if (parsed.values["session-id"] !== void 0 && parsed.values["thread-id"] !== void 0) {
    throw new AimError("--session-id \u3068 --thread-id \u306F\u540C\u6642\u306B\u6307\u5B9A\u3067\u304D\u307E\u305B\u3093", {
      code: "CONFIG_ERROR"
    });
  }
  if (parsed.values.parallel && (typeof parsed.values["session-id"] === "string" || typeof parsed.values["thread-id"] === "string")) {
    throw new AimError(
      "--session-id/--thread-id \u306F --parallel \u3068\u4E00\u7DD2\u306B\u6307\u5B9A\u3067\u304D\u307E\u305B\u3093\u3002\u4E26\u5217\u30B8\u30E7\u30D6\u3054\u3068\u306B\u5225\u306E session ID \u304C\u81EA\u52D5\u767A\u884C\u3055\u308C\u307E\u3059",
      { code: "CONFIG_ERROR" }
    );
  }
  let format = void 0;
  if (parsed.values.format !== void 0) {
    if (parsed.values.format !== "markdown" && parsed.values.format !== "json") {
      throw new AimError(
        `--format \u306F 'markdown' \u307E\u305F\u306F 'json' \u3092\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044: ${parsed.values.format}`,
        { code: "CONFIG_ERROR" }
      );
    }
    format = parsed.values.format;
  }
  return {
    help: Boolean(parsed.values.help),
    version: Boolean(parsed.values.version),
    "list-models": Boolean(parsed.values["list-models"]),
    "ai-help": Boolean(parsed.values["ai-help"]),
    cost: Boolean(parsed.values.cost),
    model: typeof parsed.values.model === "string" ? parsed.values.model : void 0,
    prompt: Array.isArray(parsed.values.prompt) ? parsed.values.prompt : void 0,
    parallel: Boolean(parsed.values.parallel),
    jobs,
    format,
    "trace-tool": typeof parsed.values["trace-tool"] === "string" ? parsed.values["trace-tool"] : void 0,
    "session-id": typeof parsed.values["session-id"] === "string" ? parsed.values["session-id"] : void 0,
    "thread-id": typeof parsed.values["thread-id"] === "string" ? parsed.values["thread-id"] : void 0,
    "full-content-names": typeof parsed.values["full-content-names"] === "string" ? parsed.values["full-content-names"] : void 0,
    positionals: parsed.positionals
  };
}
function printHelp() {
  console.log(`aim2 - \u8907\u6570\u30D7\u30ED\u30D0\u30A4\u30C0\u5BFE\u5FDC AI \u30E2\u30C7\u30EB\u547C\u3073\u51FA\u3057 CLI

\u4F7F\u3044\u65B9:
  aim2 [\u30AA\u30D7\u30B7\u30E7\u30F3] [\u30D7\u30ED\u30F3\u30D7\u30C8...]
  aim2 --prompt "\u30D7\u30ED\u30F3\u30D7\u30C8"
  aim2 --prompt "@src/foo.ts \u3092\u8981\u7D04\u3057\u3066"
  aim2 --parallel --prompt "@a.py \u8981\u7D04\u3057\u3066" "@b.py \u8981\u7D04\u3057\u3066"
  echo "\u30D7\u30ED\u30F3\u30D7\u30C8" | aim2

\u30AA\u30D7\u30B7\u30E7\u30F3:
  -p, --prompt <text>            \u30D7\u30ED\u30F3\u30D7\u30C8\u3092\u6307\u5B9A\uFF08\u8907\u6570\u6307\u5B9A\u306F --parallel \u304C\u5FC5\u8981\uFF09
  -m, --model <alias>            \u4F7F\u7528\u3059\u308B\u30E2\u30C7\u30EB\u7565\u8A18\uFF08\u7701\u7565\u6642: models.json \u306E default\uFF09
  --parallel                     \u8907\u6570\u306E\u30D7\u30ED\u30F3\u30D7\u30C8\u3092\u4E26\u5217\u306B\u5B9F\u884C\u3059\u308B
  --jobs <number>                \u4E26\u5217\u5B9F\u884C\u6570\uFF08${JOBS_MIN}\u301C${JOBS_MAX}\u3001\u7701\u7565\u6642: ${JOBS_DEFAULT}\u3002--parallel \u5C02\u7528\uFF09
  --format <markdown|json>       \u51FA\u529B\u5F62\u5F0F\uFF08\u672A\u6307\u5B9A\u304B\u3064\u5358\u767A\u6642\u306F\u672C\u6587\u306E\u307F\u3001--parallel \u6642\u306F markdown\uFF09
  --trace-tool <name>            \u30C8\u30EC\u30FC\u30B9\u30ED\u30B0\u306E\u5206\u985E\u30D5\u30A9\u30EB\u30C0\u540D\uFF08\u30C7\u30D5\u30A9\u30EB\u30C8: aim2-cli\uFF09
  --session-id <id>              \u30ED\u30FC\u30AB\u30EB\u306A\u4F1A\u8A71\u7D99\u7D9A\u7528 session ID\uFF08--parallel \u3068\u306F\u4F75\u7528\u4E0D\u53EF\uFF09
  --thread-id <id>               --session-id \u306E\u4E92\u63DB\u30A8\u30A4\u30EA\u30A2\u30B9
  --cost                         \u6307\u5B9A\u30E2\u30C7\u30EB\u306E\u5165\u51FA\u529B\u5358\u4FA1\uFF08$/M tokens\uFF09\u3092\u8868\u793A\u3057\u3066\u7D42\u4E86
  --list-models                  \u5229\u7528\u53EF\u80FD\u306A\u30E2\u30C7\u30EB\u7565\u8A18\u3068\u30D7\u30ED\u30D0\u30A4\u30C0\u4E00\u89A7\u3092\u8868\u793A
  --ai-help                      \u30A8\u30FC\u30B8\u30A7\u30F3\u30C8\u5411\u3051\u306B\u4F7F\u3044\u65B9\u30FB\u30E2\u30C7\u30EB\u4E00\u89A7\u30FB\u8AAC\u660E\u3092\u8868\u793A
  --full-content-names <names>   \u30C7\u30A3\u30EC\u30AF\u30C8\u30EA @path \u3067\u5168\u5185\u5BB9\u3092\u542B\u3081\u308B\u30D5\u30A1\u30A4\u30EB\u540D\u306E\u30AB\u30F3\u30DE\u533A\u5207\u308A
  -v, --version                  \u30D0\u30FC\u30B8\u30E7\u30F3\u60C5\u5831\u3092\u8868\u793A
  -h, --help                     \u3053\u306E\u30D8\u30EB\u30D7\u3092\u8868\u793A

\u4F8B:
  aim2 --prompt "\u30D5\u30E9\u30F3\u30B9\u306E\u9996\u90FD\u306F\uFF1F"
  aim2 --cost
  aim2 --cost --model glm-5.3-flash
  aim2 -m gpt-4o --prompt "@src/index.ts \u3092\u30EC\u30D3\u30E5\u30FC\u3057\u3066"
  aim2 --session-id project-a --prompt "\u524D\u56DE\u306E\u7D9A\u304D\u3067\u76F4\u3057\u3066"
  aim2 --parallel --prompt "\u8CEA\u554FA" "\u8CEA\u554FB"
  aim2 --parallel --format json --prompt "@a.py \u8981\u7D04" "@b.py \u8981\u7D04"
  echo "\u30B3\u30FC\u30C9\u3092\u30EA\u30D5\u30A1\u30AF\u30BF\u30EA\u30F3\u30B0\u3057\u3066" | aim2 -m claude-sonnet
`);
}
function printSessionId(sessionId, label = "session_id") {
  console.error(`${label}: ${sessionId}`);
}
function printThreadId(sessionId, label = "session_id") {
  printSessionId(sessionId, label);
}
function printAiHelp(defaultAlias, models) {
  printHelp();
  console.log(`\u30C7\u30D5\u30A9\u30EB\u30C8\u30E2\u30C7\u30EB: ${defaultAlias}
`);
  console.log("\u5229\u7528\u53EF\u80FD\u306A\u30E2\u30C7\u30EB:");
  const entries = Object.entries(models).filter(([, spec]) => spec.enable);
  const maxAliasLen = Math.max(...entries.map(([alias]) => alias.length), 5);
  const maxProviderLen = Math.max(...entries.map(([, spec]) => spec.provider.length), 8);
  for (const [alias, spec] of entries) {
    const isDefault = alias === defaultAlias ? "  [default]" : "";
    console.log(
      `${alias.padEnd(maxAliasLen)}  ${spec.provider.padEnd(maxProviderLen)}  ${spec.id}${isDefault}`
    );
    console.log(`  ${spec.description}`);
  }
}
function printModelList(defaultAlias, models) {
  const entries = Object.entries(models).filter(([, spec]) => spec.enable);
  const maxAliasLen = Math.max(...entries.map(([alias]) => alias.length), 5);
  const maxProviderLen = Math.max(...entries.map(([, spec]) => spec.provider.length), 8);
  console.log(
    `${"ALIAS".padEnd(maxAliasLen)}  ${"PROVIDER".padEnd(maxProviderLen)}  ${"MODEL ID"}`
  );
  console.log("-".repeat(maxAliasLen + maxProviderLen + 35));
  for (const [alias, spec] of entries) {
    const isDefault = alias === defaultAlias ? "  (default)" : "";
    console.log(
      `${alias.padEnd(maxAliasLen)}  ${spec.provider.padEnd(maxProviderLen)}  ${spec.id}${isDefault}`
    );
  }
}
async function readAllStdin() {
  if (process3.stdin.isTTY) {
    return "";
  }
  return new Promise((resolve, reject) => {
    let data = "";
    process3.stdin.setEncoding("utf-8");
    process3.stdin.on("data", (chunk) => {
      data += chunk;
    });
    process3.stdin.on("end", () => {
      resolve(data);
    });
    process3.stdin.on("error", (err) => {
      reject(err);
    });
  });
}
async function main() {
  const options = parseCliArgs();
  if (options.help) {
    printHelp();
    return;
  }
  if (options.version) {
    console.log(`aim2 ${readPackageVersion()}`);
    return;
  }
  loadDotenv();
  const modelsConfig = loadModels();
  if (options["list-models"]) {
    printModelList(modelsConfig.default, modelsConfig.models);
    return;
  }
  if (options["ai-help"]) {
    printAiHelp(modelsConfig.default, modelsConfig.models);
    return;
  }
  const resolved = resolveModel(modelsConfig, options.model);
  if (options.cost) {
    try {
      const cost = await getModelCost(resolved.spec.provider, resolved.spec.id);
      if (options.format === "json") {
        console.log(formatCostJson(resolved.alias, cost));
      } else {
        console.log(formatCostText(resolved.alias, cost));
      }
      return;
    } catch (err) {
      console.error(`\u30A8\u30E9\u30FC: ${err instanceof PricingError ? err.message : String(err)}`);
      process3.exit(1);
    }
  }
  const rawPrompts = [];
  if (options.prompt && options.prompt.length > 0) {
    rawPrompts.push(...options.prompt);
  }
  if (rawPrompts.length === 0 && options.positionals.length > 0) {
    rawPrompts.push(options.positionals.join(" "));
  }
  if (rawPrompts.length === 0) {
    if (process3.stdin.isTTY) {
      console.error(
        "\u30A8\u30E9\u30FC: \u30D7\u30ED\u30F3\u30D7\u30C8\u304C\u6307\u5B9A\u3055\u308C\u3066\u3044\u307E\u305B\u3093\u3002\n--prompt \u3092\u6307\u5B9A\u3059\u308B\u304B\u3001\u6A19\u6E96\u5165\u529B\u304B\u3089\u6E21\u3057\u3066\u304F\u3060\u3055\u3044\u3002"
      );
      process3.exit(1);
    }
    const stdinContent = (await readAllStdin()).trim();
    if (!stdinContent) {
      console.error("\u30A8\u30E9\u30FC: \u6A19\u6E96\u5165\u529B\u304B\u3089\u8AAD\u307F\u8FBC\u3093\u3060\u30D7\u30ED\u30F3\u30D7\u30C8\u304C\u7A7A\u3067\u3059\u3002");
      process3.exit(1);
    }
    rawPrompts.push(stdinContent);
  }
  if (rawPrompts.some((p) => p.trim() === "")) {
    console.error("\u30A8\u30E9\u30FC: \u30D7\u30ED\u30F3\u30D7\u30C8\u304C\u7A7A\u3067\u3059\u3002");
    process3.exit(1);
  }
  if (rawPrompts.length > 1 && !options.parallel) {
    console.error("\u30A8\u30E9\u30FC: \u8907\u6570\u306E\u30D7\u30ED\u30F3\u30D7\u30C8\u3092\u6E21\u3059\u5834\u5408\u306F --parallel \u3092\u6307\u5B9A\u3057\u3066\u304F\u3060\u3055\u3044");
    process3.exit(1);
  }
  const cwd = process3.cwd();
  const fullContentNames = parseFullContentNames(options["full-content-names"]);
  const traceTool = options["trace-tool"] || "aim2-cli";
  if (options.parallel) {
    const entries = [];
    const targets = [];
    for (let i = 0; i < rawPrompts.length; i++) {
      const original = rawPrompts[i];
      const expandedResult = tryExpandPrompt(original, cwd, fullContentNames);
      if (rawPrompts.length === 1 && expandedResult.refs.length >= 2) {
        console.error(
          '\u6CE8\u610F: --parallel \u3067\u30D7\u30ED\u30F3\u30D7\u30C8\u304C1\u4EF6\u3067\u3059\u3002\u8907\u6570\u30B8\u30E7\u30D6\u306B\u3059\u308B\u306B\u306F --prompt \u3092\u8907\u6570\u6E21\u3057\u3066\u304F\u3060\u3055\u3044\u3002 \u4F8B: aim2 --parallel --prompt "@a.py \u8981\u7D04\u3057\u3066" "@b.py \u8981\u7D04\u3057\u3066"'
        );
      }
      const firstRef = expandedResult.refs[0];
      entries.push(
        makeEntry({
          index: i + 1,
          prompt: original,
          rawPath: firstRef ? firstRef.rawPath : "",
          resolvedPath: firstRef ? firstRef.resolved : "",
          success: false,
          error: expandedResult.error
        })
      );
      if (expandedResult.error === null && expandedResult.expanded !== null) {
        targets.push({
          index: i,
          expandedPrompt: expandedResult.expanded
        });
      }
    }
    for (const target of targets) {
      const resolvedSession = resolveSessionId();
      target.sessionId = resolvedSession.sessionId;
      printSessionId(resolvedSession.sessionId, `session_id[${target.index + 1}]`);
    }
    await runParallel({
      provider: resolved.spec.provider,
      modelId: resolved.spec.id,
      modelAlias: resolved.alias,
      jobs: options.jobs ?? JOBS_DEFAULT,
      entries,
      targets,
      traceTool
    });
    const output = formatResults(entries, {
      format: options.format,
      parallel: true
    });
    console.log(output);
  } else {
    const original = rawPrompts[0];
    const expandedResult = tryExpandPrompt(original, cwd, fullContentNames);
    if (expandedResult.error !== null || expandedResult.expanded === null) {
      console.error(`\u30A8\u30E9\u30FC: ${expandedResult.error || "\u30D7\u30ED\u30F3\u30D7\u30C8\u306E\u5C55\u958B\u306B\u5931\u6557\u3057\u307E\u3057\u305F"}`);
      process3.exit(1);
    }
    const isTTY = Boolean(process3.stdout.isTTY);
    const shouldStream = isTTY && !options.format;
    const resolvedSession = resolveSessionId(options["session-id"] ?? options["thread-id"]);
    const history = loadSessionHistory(resolvedSession.sessionId);
    const promptInput = buildPromptInput(history, expandedResult.expanded);
    printSessionId(resolvedSession.sessionId);
    try {
      const trace = resolveTrace({
        tool: traceTool,
        prompt_index: "1",
        ...expandedResult.refs[0] ? { file_path: expandedResult.refs[0].rawPath } : {}
      });
      const result = await runPrompt(
        resolved.spec.provider,
        resolved.spec.id,
        promptInput,
        {
          stream: shouldStream
        }
      );
      const trimmed = result.text.trim();
      if (!trimmed) {
        throw new AimError("\u30E2\u30C7\u30EB\u304B\u3089\u306E\u5FDC\u7B54\u304C\u7A7A\u3067\u3057\u305F\u3002", {
          code: "EMPTY_RESPONSE",
          provider: resolved.spec.provider
        });
      }
      try {
        appendLog(
          buildLogRecord({
            model: resolved.alias,
            provider: resolved.spec.provider,
            prompt: expandedResult.expanded,
            response: trimmed,
            usage: result.usage,
            sessionId: resolvedSession.sessionId,
            trace
          })
        );
      } catch (logErr) {
        console.error(`\u8B66\u544A: \u30ED\u30B0\u306E\u8FFD\u8A18\u306B\u5931\u6557\u3057\u307E\u3057\u305F: ${logErr}`);
      }
      const firstRef = expandedResult.refs[0];
      const entry = makeEntry({
        index: 1,
        prompt: original,
        rawPath: firstRef ? firstRef.rawPath : "",
        resolvedPath: firstRef ? firstRef.resolved : "",
        success: true,
        response: trimmed
      });
      if (!options.format) {
        if (!shouldStream) {
          console.log(trimmed);
        } else if (!trimmed.endsWith("\n")) {
          console.log();
        }
      } else {
        const output = formatResults([entry], {
          format: options.format,
          parallel: false
        });
        console.log(output);
      }
    } catch (err) {
      const normalized = normalizeError(err, resolved.spec.provider);
      console.error(`\u30A8\u30E9\u30FC: ${normalized.formatUserMessage()}`);
      process3.exit(1);
    }
  }
}
if (process3.argv[1] && (process3.argv[1].endsWith("cli.ts") || process3.argv[1].endsWith("cli.js"))) {
  main().catch((err) => {
    if (err instanceof ConfigError || err instanceof AtError || err instanceof RunnerError || err instanceof AimError || err instanceof PricingError) {
      console.error(err.message);
    } else {
      console.error(err instanceof Error ? err.message : String(err));
    }
    process3.exit(1);
  });
}
export {
  main,
  parseCliArgs,
  preprocessArgv,
  printAiHelp,
  printHelp,
  printModelList,
  printSessionId,
  printThreadId
};
//# sourceMappingURL=cli.js.map