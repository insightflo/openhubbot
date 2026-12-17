// Deterministic builder for dashboard.html.
//
// Concatenates the modular sources under web/dashboard/ (via the
// `<!-- @include <relpath> -->` directives in index.template.html) into the
// single distributable dashboard.html, byte-for-byte.
//
// Pure ESM using only node:fs / node:path / node:crypto / node:url, so it runs
// identically under Bun and Node:
//
//   bun  scripts/build_dashboard.mjs          # write dashboard.html
//   node scripts/build_dashboard.mjs --check  # verify it is up to date
//
// Every include directive must live on its own line. Each directive line
// (including its trailing newline) is replaced verbatim with the exact UTF-8
// contents of web/dashboard/<relpath>, so the concatenation of the template
// and all included files reproduces dashboard.html byte-for-byte.

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(scriptDir, '..');
const dashboardDir = path.join(repoRoot, 'web', 'dashboard');
const templatePath = path.join(dashboardDir, 'index.template.html');
const outputPath = path.join(repoRoot, 'dashboard.html');

// A well-formed directive is a whole line: `<!-- @include relpath -->` + \n.
const INCLUDE_RE = /^<!-- @include ([^\r\n]+?) -->\n/gm;

class BuildError extends Error {}

function fail(message) {
  throw new BuildError(message);
}

function reason(err) {
  return err && (err.code || err.message) ? String(err.code || err.message) : String(err);
}

function readInclude(relPath) {
  if (typeof relPath !== 'string' || relPath.trim().length === 0) {
    fail(`invalid include directive: empty or whitespace-only path`);
  }
  if (path.isAbsolute(relPath) || /^[a-zA-Z]:[\\/]/.test(relPath)) {
    fail(`include path must be relative to web/dashboard/: ${relPath}`);
  }
  const resolved = path.resolve(dashboardDir, relPath);
  const rootWithSep = dashboardDir.endsWith(path.sep) ? dashboardDir : dashboardDir + path.sep;
  if (resolved !== dashboardDir && !resolved.startsWith(rootWithSep)) {
    fail(`include path escapes web/dashboard/: ${relPath}`);
  }
  let contents;
  try {
    contents = readFileSync(resolved, 'utf8');
  } catch (err) {
    fail(`missing or unreadable include file: ${relPath} (${reason(err)})`);
  }
  if (contents.length === 0) {
    fail(`include file is empty: ${relPath}`);
  }
  if (!contents.endsWith('\n')) {
    fail(`include file must end with a newline: ${relPath}`);
  }
  return contents;
}

function build() {
  let template;
  try {
    template = readFileSync(templatePath, 'utf8');
  } catch (err) {
    fail(`cannot read template web/dashboard/index.template.html (${reason(err)})`);
  }

  const out = template.replace(INCLUDE_RE, (_match, relPath) => readInclude(relPath));

  // Any surviving `@include` text means a malformed directive the strict
  // regex refused to consume (missing ` -->`, stray trailing text, missing
  // trailing newline, ...). Refuse instead of silently shipping it.
  for (const line of out.split('\n')) {
    if (line.includes('@include')) {
      fail(`malformed or unresolved include directive: ${line.trim()}`);
    }
  }
  return Buffer.from(out, 'utf8');
}

function sha256(buffer) {
  return createHash('sha256').update(buffer).digest('hex');
}

function runCheck(built) {
  let current;
  try {
    current = readFileSync(outputPath);
  } catch (err) {
    console.error(`build_dashboard: dashboard.html is missing or unreadable (${reason(err)})`);
    console.error('Run: bun scripts/build_dashboard.mjs');
    process.exitCode = 1;
    return;
  }
  if (!current.equals(built)) {
    console.error(
      `build_dashboard: dashboard.html is out of date ` +
        `(on-disk sha256=${sha256(current)}, expected sha256=${sha256(built)})`,
    );
    console.error('Run: bun scripts/build_dashboard.mjs');
    process.exitCode = 1;
    return;
  }
  console.log(`OK: dashboard.html is up to date (sha256=${sha256(built)})`);
}

function main() {
  const check = process.argv.slice(2).includes('--check');
  try {
    const built = build();
    if (check) {
      runCheck(built);
    } else {
      writeFileSync(outputPath, built);
      console.log(`Built dashboard.html (${built.length} bytes, sha256=${sha256(built)})`);
    }
  } catch (err) {
    if (err instanceof BuildError) {
      console.error(`build_dashboard: ${err.message}`);
      process.exitCode = 1;
      return;
    }
    throw err;
  }
}

main();
