#!/usr/bin/env node
'use strict';
const fs = require('fs');
const path = require('path');

const repoRoot = path.resolve(__dirname, '..');
const expectedSkillName = path.basename(repoRoot);

let violations = 0;
const log = (tag, msg) => console.log(`[${tag}] ${msg}`);
const fail = (msg) => { console.error(`[FAIL] ${msg}`); violations++; };

console.log(`[*] Standalone Skill Verification Gate — ${expectedSkillName}`);
console.log(`[*] Repo: ${repoRoot}\n`);

// 1. Root SKILL.md & YAML frontmatter check (10..300 char description, no body cap)
const skillMdPath = path.join(repoRoot, 'SKILL.md');
if (!fs.existsSync(skillMdPath)) {
  console.error(`[ERROR] Root SKILL.md not found: ${skillMdPath}`);
  process.exit(1);
}

const skillContent = fs.readFileSync(skillMdPath, 'utf8');
const fmMatch = skillContent.match(/^---\r?\n([\s\S]*?)\r?\n---/);
if (!fmMatch) {
  fail('Missing YAML frontmatter in root SKILL.md');
} else {
  const fm = fmMatch[1];
  const nameMatch = fm.match(/^name:\s*["']?([a-z0-9-]+)["']?\s*$/m);
  if (!nameMatch || nameMatch[1] !== expectedSkillName) {
    fail(`Frontmatter name mismatch (expected '${expectedSkillName}', got '${nameMatch ? nameMatch[1] : 'missing'}')`);
  }
  const descMatch = fm.match(/^description:\s*["']?([^\r\n]+)["']?\s*$/m);
  if (!descMatch) {
    fail('Missing single-line description in SKILL.md');
  } else {
    const desc = descMatch[1].replace(/^["']|["']$/g, '').trim();
    if (desc.length < 10 || desc.length > 300) {
      fail(`Description length out of bounds (10..300): ${desc.length} chars`);
    } else {
      log('PASS', `Frontmatter hygiene verified ('${expectedSkillName}', desc ${desc.length}/300 chars)`);
    }
  }
}

// 2. Reference & bundled script integrity (zero dangling links, zero orphans, CWD-safe scripts)
if (skillContent.length > 18000) {
  log('WARN', `Root SKILL.md is ${skillContent.length} chars (>18,000 compaction-safety budget)`);
}
let refErrors = 0;
const skillNoFence = skillContent.replace(/```[\s\S]*?```/g, '');
const refMatches = [...skillNoFence.matchAll(/(?:^|[^/a-zA-Z0-9_-])references\/([a-zA-Z0-9_.-]+\.(?:md|mqh|json))/g)];
const referencedFiles = new Set();
for (const m of refMatches) {
  referencedFiles.add(m[1]);
  const refFile = path.join(repoRoot, 'references', m[1]);
  if (!fs.existsSync(refFile)) {
    fail(`Dangling reference in SKILL.md -> 'references/${m[1]}'`);
    refErrors++;
  }
}
const scriptMatches = [...skillNoFence.matchAll(/(?:^|[^/a-zA-Z0-9_-])scripts\/([a-zA-Z0-9_.-]+\.(?:py|js|cjs|sh|ps1))/g)];
for (const m of scriptMatches) {
  const scriptFile = path.join(repoRoot, 'scripts', m[1]);
  if (!fs.existsSync(scriptFile)) {
    fail(`Dangling script in SKILL.md -> 'scripts/${m[1]}'`);
    refErrors++;
  }
}
if (/(?:python3?|node|bash|pwsh|uv\s+run)\s+scripts\/[a-zA-Z0-9_.-]+/.test(skillNoFence)) {
  fail('Bare CWD script invocation in SKILL.md (qualify with <skill_dir>/scripts/...)');
  refErrors++;
}
const refsDir = path.join(repoRoot, 'references');
if (fs.existsSync(refsDir)) {
  const refEntries = fs.readdirSync(refsDir, { withFileTypes: true }).filter((e) => e.isFile()).map((e) => e.name);
  const adj = new Map();
  for (const rn of refEntries) {
    if (!rn.endsWith('.md')) continue;
    const refContent = fs.readFileSync(path.join(refsDir, rn), 'utf8');
    const strippedRef = refContent.replace(/```[\s\S]*?```/g, '').replace(/(\[`[^`\r\n]+`\]\([^)]+\))|`[^`]+`/g, '$1');
    const mdLinks = [...strippedRef.matchAll(/\[[^\]]+\]\(([^)]+)\)/g)];
    for (const lm of mdLinks) {
      const rawTarget = lm[1].trim();
      if (/^(?:https?:|mailto:|file:|#)/i.test(rawTarget)) continue;
      const cleanTarget = rawTarget.split('#')[0];
      if (!cleanTarget) continue;
      const resolved = path.resolve(refsDir, cleanTarget);
      if (!fs.existsSync(resolved)) {
        fail(`Broken relative link in 'references/${rn}' -> '${rawTarget}'`);
        refErrors++;
      } else if (path.dirname(resolved) === refsDir) {
        if (!adj.has(rn)) adj.set(rn, []);
        adj.get(rn).push(path.basename(resolved));
      }
    }
  }
  const queue = [...referencedFiles];
  while (queue.length > 0) {
    const cur = queue.shift();
    for (const nxt of (adj.get(cur) || [])) {
      if (!referencedFiles.has(nxt)) {
        referencedFiles.add(nxt);
        queue.push(nxt);
      }
    }
  }
  for (const rn of refEntries) {
    if (!referencedFiles.has(rn)) {
      fail(`Orphan reference file in 'references/${rn}' (not reachable from SKILL.md)`);
      refErrors++;
    }
  }
}
if (refErrors === 0) {
  log('PASS', `Reference & bundled script integrity: 0 dangling, 0 broken relative links, 0 orphans (${refMatches.length} refs, ${scriptMatches.length} scripts checked)`);
}

// 3. JSON validity
function walkFiles(dir, onFile) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (['.git', 'node_modules', '.venv', '__pycache__', '.tmp', 'out', 'dist'].includes(entry.name)) continue;
    const full = path.join(dir, entry.name);
    const st = fs.statSync(full);
    if (st.isDirectory()) walkFiles(full, onFile);
    else if (st.isFile()) onFile(full);
  }
}

let jsonCount = 0;
let jsonErrors = 0;
walkFiles(repoRoot, (full) => {
  if (!full.endsWith('.json')) return;
  jsonCount++;
  try {
    const buf = fs.readFileSync(full);
    if (buf.length >= 3 && buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF) {
      fail(`UTF-8 BOM detected in JSON: ${path.relative(repoRoot, full)}`);
      jsonErrors++;
      return;
    }
    JSON.parse(buf.toString('utf8'));
  } catch (err) {
    fail(`Invalid JSON: ${path.relative(repoRoot, full)} — ${err.message}`);
    jsonErrors++;
  }
});
if (jsonErrors === 0) log('PASS', `JSON validity: ${jsonCount} files valid`);

// 4. Required standalone repository structure
const requiredFiles = [
  'SKILL.md',
  'README.md',
  'LICENSE',
  'package.json',
  'plugin.json',
  '.claude-plugin/plugin.json',
  'scripts/verify.cjs'
];
let reqMissing = 0;
for (const rf of requiredFiles) {
  if (!fs.existsSync(path.join(repoRoot, rf))) {
    fail(`Required file missing: ${rf}`);
    reqMissing++;
  }
}
if (reqMissing === 0) log('PASS', `Required repository structure: ${requiredFiles.length}/${requiredFiles.length} present`);

// 5. Anti-Personal-Leak Gate
const leakPatterns = [
  { name: 'Windows user path', re: /C:\\\\?Users\\\\/i },
  { name: 'macOS user path', re: /\/Users\/(?!<)[a-z0-9_-]+/i },
  { name: 'Personal handle', re: /\bhotme\b/i },
  { name: 'Private EA identifier', re: /EA_METHA|\bMeAnti\b|MeAnti_|\bmeahub\b|\bMeEA\b/i },
  { name: 'Private survey domain', re: /metha-survey|\bmesurv\b/i },
  { name: 'Student ID', re: /6610554196/ },
  { name: 'Machine hostname', re: /NITROAN/i },
  { name: 'Local workspace drive path', re: /D:\\\\?METHA|D:\/METHA/i }
];

let leakCount = 0;
walkFiles(repoRoot, (full) => {
  const rel = path.relative(repoRoot, full).replace(/\\/g, '/');
  if (rel === 'scripts/verify.cjs' || rel.startsWith('scripts/vendor/')) return;
  if (!/\.(md|js|cjs|mjs|ts|py|ps1|sh|json|yaml|yml|txt|mq5|mqh)$/i.test(rel)) return;
  const content = fs.readFileSync(full, 'utf8');
  for (const pat of leakPatterns) {
    if (pat.re.test(content)) {
      fail(`Personal/coupled leak (${pat.name}) in ${rel}`);
      leakCount++;
    }
  }
});
if (leakCount === 0) log('PASS', 'Anti-personal-leak gate: 0 leaks detected');

console.log('');
if (violations > 0) {
  console.error(`[BLOCKED] ${violations} invariant failure(s).`);
  process.exit(1);
}
console.log(`[OK] Standalone skill '${expectedSkillName}' verified cleanly.`);
